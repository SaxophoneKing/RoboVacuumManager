"""Read-only comparison of saved Home Assistant geometry and a V1 map snapshot."""
from base64 import b64encode

from shapely import intersection, normalize
from shapely.errors import GEOSException
from shapely.strtree import STRtree

from .room_coverage import _GRID, _join, _polygon_cut, _polygons
from .room_layout import MAX_REGIONS, MAX_VERTICES, shape_of, shape_rings, validate_layout


def _intersection(a, b):
    return _join(list(_polygons(intersection(a, b, grid_size=_GRID))))


def _points(shape):
    return sum(len(r.coords) - 1 for p in _polygons(shape) for r in (p.exterior, *p.interiors))


def _mask(shape):
    return {'px2': round(shape.area, 3), 'polygons': shape_rings(shape) if not shape.is_empty else []}


def _label(shape):
    part = max(_polygons(shape), key=lambda item: item.area)
    point = part.representative_point()
    return {'x': point.x, 'y': point.y}


_MAX_REPAIR_GAPS = 128
_MAX_REPAIR_CONTACTS = 1024


def _repair_preview(clipped, gaps, outside, shared, *, fresh, unresolved):
    """Build a disposable partition on the same floor/frame as the saved view.

    Each gap is a disjoint floor patch. Only positive-length shared edges
    count as adjacency; point contacts and proximity never pick an owner.
    Existing multiple ownership is preserved for review, not guessed away.
    """
    if not fresh:
        return {'state': 'needs_fresh_map'}
    if unresolved:
        return {'state': 'unclassified_floor'}
    if gaps.is_empty and outside.is_empty and shared.is_empty:
        return {'state': 'no_changes'}
    try:
        parts = list(_polygons(gaps))
        if len(parts) > _MAX_REPAIR_GAPS or sum(_points(s) for s in [*clipped, gaps]) > MAX_VERTICES:
            return {'state': 'too_complex'}
        # Stable ordering within a snapshot; room indices match the original
        # list, including rooms with no floor left after clipping.
        parts = sorted((normalize(p) for p in parts), key=lambda p: (p.bounds, p.wkb))
        tree = STRtree(clipped)
        edges = [shape.boundary for shape in clipped]
        records, contacts = [], 0
        for part in parts:
            possible = tree.query(part, predicate='intersects')
            contacts += len(possible)
            if contacts > _MAX_REPAIR_CONTACTS:
                return {'state': 'too_complex'}
            boundary = part.boundary
            candidates = [i for i in sorted(map(int, possible))
                          if intersection(boundary, edges[i], grid_size=_GRID).length > 0]
            # Retain actual patch area so several sub-rounding gaps still
            # contribute to the browser's remaining coverage total.
            records.append({'polygons': shape_rings(part), 'px2': part.area,
                            'label': _label(part), 'rooms': candidates})
        return {'state': 'ready', 'rooms': [
            {'polygons': shape_rings(shape), 'label': _label(shape)} if not shape.is_empty
            else {'polygons': [], 'label': None}
            for shape in clipped], 'gaps': records}
    except (ValueError, GEOSException):
        return {'state': 'unavailable'}


def _assignments(saved, regions, areas):
    # A pending Area is only a saved intent. Do not create one or reinterpret
    # it as a current registry link, even if an Area now has the same name.
    raw = saved.get('new_rooms', [])
    plans = {}
    if isinstance(raw, list) and len(raw) <= MAX_REGIONS:
        for plan in raw:
            if not isinstance(plan, dict):
                continue
            key, name = plan.get('id'), plan.get('name')
            if (isinstance(key, str) and isinstance(name, str) and 1 <= len(name.strip()) <= 64
                    and all(ord(c) >= 32 for c in name)):
                plans[key] = name.strip()
    for region in regions:
        key = region['area_id']
        if key in plans:
            yield ('pending', plans[key])
        elif key in areas:
            yield ('area', areas[key].name)
        else:
            yield ('unassigned', None) if key is None else ('missing', key)


def _reference(saved, fp, areas, *, frame_verified, footprint, repair=False, fresh=False):
    meta = {'revision': saved.get('revision'), 'footprint': footprint}
    if not saved:
        return {**meta, 'state': 'not_saved'}
    if not frame_verified:
        return {**meta, 'state': 'frame_not_verified'}
    if not saved.get('regions'):
        return {**meta, 'state': 'no_outlines'}
    try:
        regions, _ = validate_layout(list(fp.size), saved['regions'], [], {}, {}, allow_missing=True)
        shapes = [shape_of(region, fp.size)[0] for region in regions]
        # Count geometry owners, not Area links. Even two regions for the
        # same Area overlap if they cover the same square of current floor.
        covered, shared = _join([]), _join([])
        clipped_rooms = [_intersection(fp.shape, shape) for shape in shapes]
        for clipped in clipped_rooms:
            shared = _join([shared, _intersection(covered, clipped)])
            covered = _join([covered, clipped])
        saved_union = _join(shapes)
        gaps = _polygon_cut(fp.shape, covered)
        outside = _polygon_cut(saved_union, fp.shape)
        if sum(_points(s) for s in [*shapes, shared, gaps, outside]) > MAX_VERTICES:
            return {**meta, 'state': 'too_complex'}
        result = {**meta, 'state': 'ready', 'rooms': [
            {'polygons': shape_rings(shape), 'label': _label(shape), 'assignment': state, 'name': name}
            for shape, (state, name) in zip(shapes, _assignments(saved, regions, areas), strict=True)],
            'gaps': _mask(gaps), 'overlaps': _mask(shared), 'outside': _mask(outside)}
        if repair:
            result['repair'] = _repair_preview(clipped_rooms, gaps, outside, shared,
                                               fresh=fresh, unresolved=fp.unresolved)
        return result
    except (ValueError, GEOSException):
        return {**meta, 'state': 'unavailable'}


def _native_intersections(native, targets, *, highlight_crossings):
    """Compare current outlines against Areas, without inferring native owners."""
    used, rows, outlines = 0, [], {}
    outline_points = 0
    for segment, shape in sorted(native.items()):
        segment_rows = []
        major = None
        for area_name, target in targets:
            common = _intersection(shape, target)
            if common.is_empty:
                continue
            used += _points(common)
            if used > MAX_VERTICES or len(rows) + len(segment_rows) >= 256:
                return {'state': 'too_complex', 'choices': []}
            record = {'segment': segment, 'area_name': area_name, **_mask(common)}
            segment_rows.append(record)
            if highlight_crossings and common.area > shape.area / 2:
                # Strict majority, and skip the hint if inconsistent saved
                # outlines give more than one Area a majority.
                major = record if major is None else False
        if not segment_rows:
            continue
        for record in segment_rows:
            if major and record is not major:
                record['larger_overlap_area'] = major['area_name']
        rows.extend(segment_rows)
        points = _points(shape)
        if outline_points + points <= MAX_VERTICES:
            outlines[str(segment)] = shape_rings(shape)
            outline_points += points
    rows.sort(key=lambda row: ('larger_overlap_area' not in row, row['segment'], -row['px2']))
    return {'state': 'ready' if rows else 'no_intersections', 'choices': rows, 'outlines': outlines}


def recovery_preview(fp, saved, published, checks, areas, native, targets, *, fresh):
    published_frame = (published.get('schema') in (2, 3) and checks['published_frame'] == 'match'
                       and checks['published_size'] == list(fp.size)
                       and checks['published_binding_calibration'] == 'match')
    # Drafts don't record dimensions/calibration separately. Their signature
    # includes the configured device, image, active flag and full grid frame.
    references = {
        'published': _reference(published, fp, areas, frame_verified=published_frame,
                                footprint=checks['published_footprint'], repair=True, fresh=fresh),
        'draft': _reference(saved, fp, areas, frame_verified=checks['draft_frame'] == 'match',
                            footprint=checks['draft_footprint']),
    }
    ready = any(ref['state'] == 'ready' for ref in references.values())
    ownership = {'state': 'unavailable', 'choices': []}
    if references['published']['state'] == 'ready' and targets:
        try:
            ownership = _native_intersections(native, targets, highlight_crossings=(
                not fp.unresolved and not references['published']['overlaps']['polygons']))
        except (ValueError, GEOSException):
            pass
    return {'references': references, 'image': b64encode(fp.png).decode('ascii') if ready else None,
            'unresolved_cells': fp.unresolved, 'native_intersections': ownership}

"""Read-only comparison of saved Home Assistant geometry and a V1 map snapshot."""
from base64 import b64encode

from shapely import intersection
from shapely.errors import GEOSException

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


def _reference(saved, fp, areas, *, frame_verified, footprint):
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
        for shape in shapes:
            clipped = _intersection(fp.shape, shape)
            shared = _join([shared, _intersection(covered, clipped)])
            covered = _join([covered, clipped])
        saved_union = _join(shapes)
        gaps = _polygon_cut(fp.shape, covered)
        outside = _polygon_cut(saved_union, fp.shape)
        if sum(_points(s) for s in [*shapes, shared, gaps, outside]) > MAX_VERTICES:
            return {**meta, 'state': 'too_complex'}
        return {**meta, 'state': 'ready', 'rooms': [
            {'polygons': shape_rings(shape), 'label': _label(shape), 'assignment': state, 'name': name}
            for shape, (state, name) in zip(shapes, _assignments(saved, regions, areas), strict=True)],
            'gaps': _mask(gaps), 'overlaps': _mask(shared), 'outside': _mask(outside)}
    except (ValueError, GEOSException):
        return {**meta, 'state': 'unavailable'}


def _native_intersections(native, targets):
    """Highlight intersections on request in the UI; never infer owners."""
    used, rows = 0, []
    for segment, shape in sorted(native.items()):
        for area_name, target in targets:
            common = _intersection(shape, target)
            if common.is_empty:
                continue
            used += _points(common)
            if used > MAX_VERTICES or len(rows) >= 256:
                return {'state': 'too_complex', 'choices': []}
            rows.append({'segment': segment, 'area_name': area_name, **_mask(common)})
    return {'state': 'ready' if rows else 'no_intersections', 'choices': rows}


def recovery_preview(fp, saved, published, checks, areas, native, targets):
    published_frame = (published.get('schema') in (2, 3) and checks['published_frame'] == 'match'
                       and checks['published_size'] == list(fp.size)
                       and checks['published_binding_calibration'] == 'match')
    # Drafts don't record dimensions/calibration separately. Their signature
    # includes the configured device, image, active flag and full grid frame.
    references = {
        'published': _reference(published, fp, areas, frame_verified=published_frame,
                                footprint=checks['published_footprint']),
        'draft': _reference(saved, fp, areas, frame_verified=checks['draft_frame'] == 'match',
                            footprint=checks['draft_footprint']),
    }
    ready = any(ref['state'] == 'ready' for ref in references.values())
    ownership = {'state': 'unavailable', 'choices': []}
    if references['published']['state'] == 'ready' and targets:
        try:
            ownership = _native_intersections(native, targets)
        except (ValueError, GEOSException):
            pass
    return {'references': references, 'image': b64encode(fp.png).decode('ascii') if ready else None,
            'unresolved_cells': fp.unresolved, 'native_intersections': ownership}

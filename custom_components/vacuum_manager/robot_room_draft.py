"""Exact-coverage geometry and local Area assignments for the native-seeded draft."""
from math import dist, hypot

from shapely import intersection
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import split

from .native_area_links import _native
from .room_coverage import Region, _GRID, _join, _polygon_cut, _polygons, analyze
from .room_layout import MAX_REGIONS, _identifier, shape_of, shape_rings, validate_layout
from .room_operations import serialize_region
from .room_surface import _lines


def _same(a, b):
    return not (_polygon_cut(a, b).area or _polygon_cut(b, a).area)


def verified(fp, raw):
    if fp.unresolved:
        raise ValueError('The cached map contains unclassified cells. Refresh it before editing a robot-map draft.')
    if not isinstance(raw, list) or any(not isinstance(r, dict) or r.get('area_id') is not None or
                                       set(r) - {'id', 'area_id', 'polygons'} for r in raw):
        raise ValueError('A robot-map draft contains only geometry, not Area assignments.')
    clean, _ = validate_layout(list(fp.size), raw, [], {}, {})
    # Give each shape a distinct internal owner for the coverage check; never
    # persist or return these as Home Assistant Area IDs.
    regions = [Region(r['id'], r['id'], shape_of(r, fp.size)[0]) for r in clean]
    coverage = analyze(fp.shape, regions)
    effective = {r.id: r.shape for r in coverage.regions}
    if (not coverage.can_publish or len(effective) != len(regions) or
            any(not _same(r.shape, effective[r.id]) for r in regions)):
        raise ValueError('The draft must cover all traversable floor exactly once, and contain no floor outside the map footprint.')
    return {r.id: effective[r.id] for r in regions}


def prepare_save(fp, raw):
    return [serialize_region(Region(key, None, shape)) for key, shape in verified(fp, raw).items()]



def prepare_assigned(fp, raw, new_rooms, areas, floors, *, publishing=False):
    """Validate the partition independently of the Areas that name its rooms."""
    geometry = [{**r, 'area_id': None} if isinstance(r, dict) else r for r in raw] if isinstance(raw, list) else raw
    shapes = verified(fp, geometry)
    clean, used = validate_layout(list(fp.size), raw, new_rooms, areas, floors)
    if publishing and any(r['area_id'] is None for r in clean):
        raise ValueError('Assign a Home Assistant Area to every room before publishing.')
    regions = [serialize_region(Region(r['id'], r['area_id'], shapes[r['id']])) for r in clean]
    return regions, used


def seed(snapshot):
    fp = snapshot['footprint']
    native = _native(snapshot)
    if not native:
        raise ValueError('The current cached map has no verified Roborock segments to start from.')
    parts = [Region(f'robot-{key}', None, shape) for key, shape in sorted(native.items())]
    remainder = _polygon_cut(fp.shape, _join(list(native.values())))
    if remainder.area:
        parts.append(Region('robot-unlabeled', None, remainder))
    regions = [serialize_region(r) for r in parts]
    verified(fp, regions)
    return regions


def _axis(fp, points):
    if (not isinstance(points, list) or len(points) != 2 or any(
            not isinstance(p, list) or len(p) != 2 or any(
                type(v) not in (int, float) or not 0 <= v <= bound for v, bound in zip(p, fp.size)) for p in points)):
        raise ValueError('Mark two points on the map.')
    if dist(*points) < max(_GRID * 10, fp.frame[-1] * .25):
        raise ValueError('Place the two ends of the dividing line farther apart.')
    return LineString(points)


def _xy(p):
    return {'x': p[0], 'y': p[1]}


def _cut(fp, shape, line):
    a, b = line.coords
    dx, dy = ((b[0]-a[0])/line.length, (b[1]-a[1])/line.length)
    reach = 3 * hypot(*fp.size)
    start = (a[0]-reach*dx, a[1]-reach*dy)
    end = (a[0]+reach*dx, a[1]+reach*dy)
    across = LineString([start, end])
    cell = fp.frame[-1]

    def xy(t):
        return (a[0]+dx*t, a[1]+dy*t)

    def project(p):
        return (p[0]-a[0])*dx+(p[1]-a[1])*dy

    cutter = LineString([xy(-cell), xy(line.length+cell)])
    mask = Polygon([start, end, (end[0]-dy*reach, end[1]+dx*reach), (start[0]-dy*reach, start[1]+dx*reach)])
    near = cutter.buffer(cell*.02, cap_style='flat')
    near_left = near.intersection(mask)
    groups = [[], []]
    visible = [0, line.length]
    changed = False
    for component in _polygons(shape):
        spans = list(_lines(across.intersection(component).difference(component.boundary)))
        projections = ([project(p) for p in span.coords] for span in spans)
        extents = [(min(t), max(t)) for t in projections]
        covered = [(lo, hi) for lo, hi in extents if lo >= -cell-_GRID and hi <= line.length+cell+_GRID]
        if extents and len(covered) == len(extents):
            left = _join(list(_polygons(intersection(component, mask, grid_size=_GRID))))
            right = _polygon_cut(component, left)
            if left.area and right.area:
                groups[0].append(left)
                groups[1].append(right)
                visible.extend(t for extent in covered for t in extent)
                changed = True
                continue
        elif covered:
            # A line through one arm of a U-shaped zone must not silently
            # extend into another arm. Only node the finite drawn stroke.
            pieces = list(split(component, cutter).geoms)
            if len(pieces) > 1:
                for piece in pieces:
                    near_area = piece.intersection(near).area
                    on_left = piece.intersection(near_left).area
                    if not near_area or abs(on_left*2-near_area) < _GRID:
                        raise ValueError('This line is ambiguous where the floor reconnects. Adjust an endpoint and review again.')
                    groups[0 if on_left*2 > near_area else 1].append(piece)
                visible.extend(t for extent in covered for t in extent)
                changed = True
                continue
        # An untouched island belongs entirely to one side, even if the
        # infinite extension would intersect it. The preview shows the owner.
        groups[0 if component.intersection(mask).area*2 >= component.area else 1].append(component)
    if not changed:
        # A line entirely through an obstacle gap can still separate two
        # components. Require it to cross the zone's overall convex outline.
        hull = shape.convex_hull
        chord = list(_lines(across.intersection(hull).difference(hull.boundary)))
        projections = [project(p) for segment in chord for p in segment.coords]
        gap = not cutter.intersection(shape).difference(shape.boundary).length
        if not (gap and projections and min(projections) >= -cell and max(projections) <= line.length+cell):
            raise ValueError('Draw from edge to edge across the selected zone. The line can pass through obstacles.')
        visible.extend(projections)
    left, right = (_join(group) for group in groups)
    if not left.area or not right.area:
        raise ValueError('Draw a line with some traversable floor on each side.')
    if intersection(left, right, grid_size=_GRID).area or not _same(_join([left, right]), shape):
        raise ValueError('This cut could not preserve the selected zone at map precision. Try adjusting either endpoint.')
    return [left, right], [_xy(xy(t)) for t in (min(visible), max(visible))]


def _nearby_native(fp, shape, drawn, parts, native):
    """Compare an exact original boundary only if it is a local alternative."""
    cell = fp.frame[-1]
    band = drawn.buffer(cell*2)
    nearby = []
    for key, area in native.items():
        side = _join(list(_polygons(intersection(shape, area, grid_size=_GRID))))
        if not side.area or _same(side, shape):
            continue
        rest = _polygon_cut(shape, side)
        shared = side.boundary.intersection(rest.boundary, grid_size=_GRID)
        if not shared.length or shared.difference(band).length:
            continue
        changed, side, rest = min(
            ((side.symmetric_difference(parts[0], grid_size=_GRID), side, rest),
             (rest.symmetric_difference(parts[0], grid_size=_GRID), rest, side)), key=lambda row: row[0].area)
        if not changed.area or _polygon_cut(changed, band).area:
            continue
        lines = [[_xy(p) for p in line.coords] for line in _lines(shared)]
        nearby.append((changed.area, key, [side, rest], lines))
    return min(nearby, key=lambda row: row[:2])[2:] if nearby else None


def preview(fp, raw, action, first, other=None, points=None, new_id=None, *, native=None):
    by_id = verified(fp, raw)
    if first not in by_id:
        raise ValueError('Select a zone first.')
    shape = by_id[first]

    def option(key, shapes, line=()):
        ids = (first, new_id) if action == 'divide' else (first,)
        change = [serialize_region(Region(i, None, s)) for i, s in zip(ids, shapes, strict=True)]
        untouched = [r for r in raw if r['id'] != first and (action != 'merge' or r['id'] != other)]
        verified(fp, untouched + change)
        return {'id': key, 'changes': change, 'lines': line}

    if action == 'merge':
        if first == other or other not in by_id:
            raise ValueError('Select a different zone to merge.')
        joined = _join([shape, by_id[other]])
        return {'choices': [option('merge', [joined])],
                'separate_pieces': joined.geom_type == 'MultiPolygon'}
    if action != 'divide':
        raise ValueError('Unknown robot-map draft operation.')
    if len(by_id) >= MAX_REGIONS:
        raise ValueError('This draft already has 48 zones.')
    if not _identifier(new_id) or new_id in by_id:
        raise ValueError('Choose a new ID for the second zone.')
    drawn = _axis(fp, points)
    parts, line = _cut(fp, shape, drawn)
    choices = [option('drawn', parts, [line])]
    if native:
        try:
            original = _nearby_native(fp, shape, LineString([(p['x'], p['y']) for p in line]), parts, native)
            if original:
                shapes, lines = original
                choices.append(option('robot', shapes, lines))
        except (ValueError, GEOSException):
            pass
    return {'choices': choices}


def preview_detached_transfer(snapshot, raw, target, coordinate):
    """Assign an entire detached native component in the local draft only."""
    fp = snapshot['footprint']
    by_id = verified(fp, raw)
    if target not in by_id:
        raise ValueError('Select the destination zone first.')
    if (not isinstance(coordinate, list) or len(coordinate) != 2 or any(
            type(v) not in (int, float) or not 0 <= v <= bound
            for v, bound in zip(coordinate, fp.size, strict=True))):
        raise ValueError('Select a point inside the detached piece on the map.')
    point = Point(coordinate)
    native = _native(snapshot)
    hits = [(key, shape) for key, shape in native.items() if shape.covers(point)]
    if len(hits) != 1:
        raise ValueError('Select inside one verified native floor piece, away from its edge.')
    segment, shape = hits[0]
    parts = list(_polygons(shape))
    matches = [part for part in parts if part.contains(point)]
    if len(matches) != 1:
        raise ValueError('Select inside one verified native floor piece, away from its edge.')
    piece = matches[0]
    if not any(other.area > piece.area for other in parts):
        raise ValueError('Choose a smaller detached piece, not a main component of the native segment.')
    if not _polygon_cut(piece, by_id[target]).area:
        raise ValueError('The destination zone already owns the entire piece.')

    changes = {}
    for key, area in by_id.items():
        if key == target:
            updated = _join([area, piece])
        elif intersection(area, piece, grid_size=_GRID).area:
            updated = _polygon_cut(area, piece)
            if not updated.area:
                raise ValueError('This would empty a draft zone. Review a Merge instead.')
        else:
            continue
        changes[key] = serialize_region(Region(key, None, updated))
    checked = verified(fp, [changes.get(r['id'], r) for r in raw])
    if _polygon_cut(piece, checked[target]).area or any(
            not _same(_polygon_cut(area, piece), _polygon_cut(checked[key], piece))
            for key, area in by_id.items() if key in changes):
        raise ValueError('The whole piece could not be transferred without changing other floor.')
    return {'segment': segment, 'piece': shape_rings(piece),
            'choices': [{'id': 'detached', 'lines': [], 'changes': list(changes.values())}]}

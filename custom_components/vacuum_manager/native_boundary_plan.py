"""Simulate native room splits and merges from a published HA floor; never dispatch."""
from itertools import combinations
from math import hypot

from shapely import difference, intersection, union_all
from shapely.geometry import LineString
from shapely.ops import linemerge, split
from shapely.strtree import STRtree

from .space_plan import GRID, to_robot

MAX_STEPS = 48
MAX_TRIALS = 192
MAX_LINE_POINTS = 2400


def _same(a, b):
    return (difference(a, b, grid_size=GRID).area == 0
            and difference(b, a, grid_size=GRID).area == 0)


def _lines(geom):
    if geom.is_empty:
        return
    if geom.geom_type == 'LineString':
        yield geom
    elif hasattr(geom, 'geoms'):
        for item in geom.geoms:
            yield from _lines(item)


def _preview_lines(geom):
    lines = []
    remaining = MAX_LINE_POINTS
    for line in _lines(geom):
        if len(line.coords) > remaining:
            return []
        lines.append([{'x': x, 'y': y} for x, y in line.coords])
        remaining -= len(line.coords)
    return lines


def _transition_axes(owners):
    """Derive supporting straight lines only from edges between distinct HA Areas."""
    candidates = {}
    for a, b in combinations(owners.values(), 2):
        shared = intersection(a.boundary, b.boundary, grid_size=GRID)
        for line in _lines(shared):
            length = line.length
            a_xy, b_xy = line.coords[0], line.coords[-1]
            dx, dy = b_xy[0]-a_xy[0], b_xy[1]-a_xy[1]
            norm = hypot(dx, dy)
            if not norm or not line.equals(LineString([a_xy, b_xy])):
                continue  # don't approximate curved or bent edges with a chord
            dx, dy = dx/norm, dy/norm
            if dx < 0 or (dx == 0 and dy < 0):
                dx, dy = -dx, -dy
            key = (round(dx, 9), round(dy, 9), round(dx*a_xy[1]-dy*a_xy[0], 6))
            if key not in candidates or candidates[key][0] < length:
                candidates[key] = (length, a_xy, dx, dy)
    return sorted(candidates.values(), key=lambda c: (-c[0], c[1], c[2], c[3]))


def _split_on_transition(shape, owners, axis, frame):
    _, (x, y), dx, dy = axis
    lo_x, lo_y, hi_x, hi_y = shape.bounds
    reach = hypot(hi_x-lo_x, hi_y-lo_y) + 1
    line = LineString([(x-reach*dx, y-reach*dy), (x+reach*dx, y+reach*dy)])
    pieces = list(split(shape, line).geoms)
    if len(pieces) != 2 or any(p.area <= 0 for p in pieces):
        return None
    sides = [[], []]
    for name, owner in owners.items():
        # A cut may separate groups of Areas, but it must never split any Area's part in this segment.
        hits = [i for i, piece in enumerate(pieces) if intersection(owner, piece, grid_size=GRID).area > 0]
        if len(hits) != 1:
            return None
        sides[hits[0]].append(name)
    if not all(sides):
        return None
    seam = intersection(pieces[0].boundary, pieces[1].boundary, grid_size=GRID)
    spans = list(_lines(seam))
    if not spans:
        return None
    shared = spans[0] if len(spans) == 1 else linemerge(spans)
    if shared.geom_type != 'LineString' or not shared.equals(LineString([shared.coords[0], shared.coords[-1]])):
        return None  # only a single straight transition across traversable floor
    # Check the cut after conversion to integer robot coordinates; retain the HA boundary exactly.
    endpoints = [[round(v) for v in point] for point in to_robot(shared, frame).coords]
    endpoints = [endpoints[0], endpoints[-1]]
    if endpoints[0] == endpoints[1] or any(not 0 <= v <= 65535 for point in endpoints for v in point):
        return None
    left, top, _, height, scale = frame
    (x0, y0), (x1, y1) = [((a/50-left)*scale, (height-1+top-b/50)*scale) for a, b in endpoints]
    norm = hypot(x1-x0, y1-y0)
    dx, dy = (x1-x0)/norm, (y1-y0)/norm
    actual = list(split(shape, LineString([(x0-reach*dx, y0-reach*dy), (x1+reach*dx, y1+reach*dy)])).geoms)
    if len(actual) != 2 or not any(_same(actual[i], pieces[0]) and _same(actual[1-i], pieces[1]) for i in range(2)):
        return None
    return pieces, sides, shared


def plan_boundaries(target, native, fp, names):
    """Predict one-to-one geometry. Temporary labels must never be used as robot IDs."""
    keys = sorted(target)
    tree = STRtree([target[key] for key in keys])

    def owners(shape):
        parts = {}
        for idx in sorted(tree.query(shape, predicate='intersects')):
            key = keys[idx]
            part = intersection(shape, target[key], grid_size=GRID)
            if part.area > 0:
                parts[key] = part
        return parts

    working = {str(key): (shape, owners(shape)) for key, shape in sorted(native.items())}
    original_count = len(working)
    unsegmented = difference(fp.shape, union_all(list(native.values()), grid_size=GRID), grid_size=GRID).area > 0
    steps = []
    tried = set()
    budget = MAX_TRIALS

    def show(areas):
        return [names.get(a, a) for a in areas]

    while len(steps) < MAX_STEPS:
        n = len(steps) + 1
        proposal = None
        if budget:
            for ref, (shape, by_area) in working.items():
                if ref in tried or shape.geom_type != 'Polygon' or len(by_area) < 2:
                    continue
                tried.add(ref)
                for axis in _transition_axes(by_area):
                    if not budget:
                        break
                    budget -= 1
                    candidate = _split_on_transition(shape, by_area, axis, fp.frame)
                    if candidate is not None:
                        proposal = ref, candidate
                        break
                if proposal is not None or not budget:
                    break
        if proposal is not None:
            ref, (pieces, sides, seam) = proposal
            refs = [f'P{n}a', f'P{n}b']
            del working[ref]
            working.update({r: (p, owners(p)) for r, p in zip(refs, pieces)})
            steps.append({'kind': 'split', 'inputs': [ref], 'outputs': refs,
                          'groups': [show(side) for side in sides], 'lines': _preview_lines(seam)})
            continue
        # Merge only adjacent pieces already exclusively inside the same intended Area.
        merge = None
        for (a, (sa, oa)), (b, (sb, ob)) in combinations(working.items(), 2):
            if len(oa) != 1 or oa.keys() != ob.keys():
                continue
            seam = intersection(sa.boundary, sb.boundary, grid_size=GRID)
            if seam.length <= 0:
                continue
            combined = union_all([sa, sb], grid_size=GRID)
            if combined.geom_type == 'Polygon':
                merge = a, b, combined, next(iter(oa)), seam
                break
        if not merge:
            break
        a, b, combined, key, seam = merge
        del working[a], working[b]
        ref = f'P{n}'
        working[ref] = (combined, owners(combined))
        steps.append({'kind': 'merge', 'inputs': [a, b], 'outputs': [ref],
                      'groups': [show([key])], 'lines': _preview_lines(seam)})

    by_area = {key: [] for key in keys}
    for shape, parts in working.values():
        for key in parts:
            by_area[key].append(shape)
    remaining = [key for key, shapes in by_area.items()
                 if len(shapes) != 1 or not _same(shapes[0], target[key])]
    complete = not remaining and not unsegmented and len(working) == len(keys)
    return {'status': ('matches' if not steps else 'planned') if complete else ('partial' if steps else 'blocked'),
            'robot_count': original_count, 'target_count': len(keys), 'projected_count': len(working),
            'steps': steps, 'unplanned': show(remaining), 'unsegmented': unsegmented,
            'limited': budget == 0 or len(steps) == MAX_STEPS}

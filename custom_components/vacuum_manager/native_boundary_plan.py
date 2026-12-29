"""Read-only room planning: preserve published transitions and simulate native edits."""
from collections import Counter
from itertools import combinations
from math import ceil, floor, hypot

import numpy as np  # installed with Shapely
from shapely import area, box, contains_xy, difference, intersection, symmetric_difference, union_all
from shapely.geometry import LineString
from shapely.ops import linemerge, split
from shapely.strtree import STRtree

from .room_coverage import _join, _polygons
from .room_layout import shape_rings
from .space_plan import GRID, to_robot

MAX_STEPS = 48
MAX_TRIALS = 192
MAX_MERGE_TRIALS = 48
MAX_GRID_CHECKS = 3_000_000
MAX_GRID_PER_CUT = 250_000
MAX_LINE_POINTS = 2400


def _same(a, b):
    return symmetric_difference(a, b, grid_size=GRID).area == 0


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


def _axis(line):
    start, end = line.coords[0], line.coords[-1]
    norm = hypot(end[0]-start[0], end[1]-start[1])
    if not norm:
        return None
    dx, dy = (end[0]-start[0])/norm, (end[1]-start[1])/norm
    # A slanted straight line clipped to the precision grid can acquire micron-scale kinks.
    if any(abs(dx*(y-start[1])-dy*(x-start[0])) > 2*GRID for x, y in line.coords):
        return None
    if dx < 0 or (dx == 0 and dy < 0):
        dx, dy = -dx, -dy
    return start, dx, dy


def _transition_axes(owners):
    candidates = {}
    for a, b in combinations(owners.values(), 2):
        lines = list(_lines(intersection(a.boundary, b.boundary, grid_size=GRID)))
        # Join consecutive line segments before checking straightness, so a real bend isn't flattened.
        shared = linemerge(lines) if len(lines) > 1 else (lines[0] if lines else LineString())
        for line in _lines(shared):
            axis = _axis(line)
            if axis is None:
                continue
            (x, y), dx, dy = axis
            key = (round(dx, 9), round(dy, 9), round(dx*y-dy*x, 6))
            proposal = (line.length, axis)
            if key not in candidates or candidates[key] < proposal:
                candidates[key] = proposal
    return [axis for _, axis in sorted(candidates.values(), key=lambda c: (-c[0], c[1]))]


def _grid_verify(shape, ideal_parts, actual_parts, ideal_axis, actual_axis, frame, budget):
    """Compare cell-centre side labels on the registered V1 floor grid, not PNG pixels."""
    _, _, width, height, pitch = frame
    min_x, min_y, max_x, max_y = shape.bounds
    c0, c1 = max(0, floor(min_x/pitch)), min(width, ceil(max_x/pitch))
    r0, r1 = max(0, floor(min_y/pitch)), min(height, ceil(max_y/pitch))
    size = (c1-c0)*(r1-r0)
    if size <= 0 or size > min(MAX_GRID_PER_CUT, budget['grid']):
        budget['limited'] = True
        return 'grid_limit', None
    budget['grid'] -= size
    xx, yy = np.meshgrid((np.arange(c0, c1)+.5)*pitch, (np.arange(r0, r1)+.5)*pitch)
    active = contains_xy(shape, xx, yy)
    (x, y), dx, dy = ideal_axis
    before = dx*(yy-y)-dy*(xx-x)
    (x, y), ex, ey = actual_axis
    after = ex*(yy-y)-ey*(xx-x)
    if dx*ex+dy*ey < 0:
        after = -after

    def cell(mask):
        row, col = np.argwhere(mask)[0]
        return {'row': int(row)+r0+1, 'column': int(col)+c0+1}

    ambiguous = active & ((np.abs(before) <= 3*GRID) | (np.abs(after) <= 3*GRID))
    if np.any(ambiguous):
        return 'grid_tie', cell(ambiguous)
    moved = active & ((before > 0) != (after > 0))
    if np.any(moved):
        return 'grid_changed', cell(moved)
    if not np.any(active & (before > 0)) or not np.any(active & (before < 0)):
        return 'no_floor_cell', None

    # Permanently blocked or clipped portions can leave a partial cell whose centre is outside floor.
    # Do not silently validate an actual cut that moves inside such a partial cell.
    changed = symmetric_difference(ideal_parts[0], actual_parts[0], grid_size=GRID)
    if changed.area:
        x0, y0, x1, y1 = changed.bounds
        candidates = (~active & (xx+pitch/2 > x0) & (xx-pitch/2 < x1)
                      & (yy+pitch/2 > y0) & (yy-pitch/2 < y1))
        if np.any(candidates):
            x, y = xx[candidates], yy[candidates]
            affected = area(intersection(box(x-pitch/2, y-pitch/2, x+pitch/2, y+pitch/2), changed, grid_size=GRID)) > 0
            if np.any(affected):
                mask = np.zeros_like(active)
                mask[candidates] = affected
                return 'partial_cell', cell(mask)
    return None, None


def _cut_line(axis, reach):
    (x, y), dx, dy = axis
    return LineString([(x-reach*dx, y-reach*dy), (x+reach*dx, y+reach*dy)])


def _cut_sides(shape, axis, reach):
    """Split exactly one connected component; carry other islands only in the model."""
    line = _cut_line(axis, reach)
    sides = [[], []]
    cuts = 0
    (x, y), dx, dy = axis
    for component in _polygons(shape):
        parts = list(split(component, line).geoms) if component.intersects(line) else [component]
        if len(parts) > 2:
            return None
        cuts += len(parts) - 1
        if cuts > 1:
            return None
        for part in parts:
            sample = part.representative_point()
            cross = dx*(sample.y-y)-dy*(sample.x-x)
            if abs(cross) <= GRID:
                return None
            sides[1 if cross > 0 else 0].append(part)
    if cuts != 1 or not all(sides):
        return None
    # The exact, continuous seam is checked again on the intended owners below.
    return [union_all(parts) for parts in sides]


def _split_on_transition(shape, owners, axis, frame, budget):
    lo_x, lo_y, hi_x, hi_y = shape.bounds
    reach = hypot(hi_x-lo_x, hi_y-lo_y) + 1
    trial = _cut_sides(shape, axis, reach)
    if trial is None:
        return None, 'multi_span_cut' if shape.geom_type == 'MultiPolygon' else 'not_two_pieces', None
    sides = [[], []]
    for name, owner in owners.items():
        # Permit numerical dust from precision-grid clipping, not a geometrically different cut.
        near_zero = 2*GRID*owner.length + GRID**2
        hits = [i for i, piece in enumerate(trial) if intersection(owner, piece, grid_size=GRID).area > near_zero]
        if len(hits) != 1:
            return None, 'crosses_area', None
        sides[hits[0]].append(name)
    if not all(sides):
        return None, 'crosses_area', None
    # Use the original published edges for the simulation, not the reconstructed floating-point cut.
    pieces = [union_all([owners[key] for key in side], grid_size=GRID) for side in sides]
    if not _same(union_all(pieces, grid_size=GRID), shape):
        return None, 'disconnected_cut', None
    spans = list(_lines(intersection(pieces[0].boundary, pieces[1].boundary, grid_size=GRID)))
    shared = linemerge(spans) if len(spans) > 1 else (spans[0] if spans else None)
    ideal = _axis(shared) if shared is not None and shared.geom_type == 'LineString' else None
    if ideal is None:
        return None, 'disconnected_cut', None
    endpoints = [[round(v) for v in point] for point in to_robot(LineString([shared.coords[0], shared.coords[-1]]), frame).coords]
    if endpoints[0] == endpoints[1] or any(not 0 <= v <= 65535 for point in endpoints for v in point):
        return None, 'invalid_coordinates', None
    left, top, _, height, scale = frame
    start, end = [((a/50-left)*scale, (height-1+top-b/50)*scale) for a, b in endpoints]
    rounded = _axis(LineString([start, end]))
    actual = _cut_sides(shape, rounded, reach)
    if actual is None:
        return None, 'rounding_changes_cut', None
    if intersection(pieces[0], actual[0], grid_size=GRID).area < intersection(pieces[0], actual[1], grid_size=GRID).area:
        actual.reverse()
    reason, cell = _grid_verify(shape, pieces, actual, ideal, rounded, frame, budget)
    if reason:
        return None, reason, cell
    islands = shape.geom_type == 'MultiPolygon' or any(p.geom_type == 'MultiPolygon' for p in pieces)
    return (pieces, sides, shared, not _same(pieces[0], actual[0]), islands), None, None


def plan_boundaries(target, native, fp, names):
    """Simulate one-to-one boundaries without calling Home Assistant or the robot."""
    keys = sorted(target)
    tree = STRtree([target[key] for key in keys])
    budget = {'cuts': MAX_TRIALS, 'grid': MAX_GRID_CHECKS, 'merges': MAX_MERGE_TRIALS, 'limited': False}

    def owners(shape):
        parts = {}
        for idx in sorted(tree.query(shape, predicate='intersects')):
            key = keys[idx]
            part = intersection(shape, target[key], grid_size=GRID)
            if part.area > 0:
                parts[key] = (_join(list(_polygons(part))) if part.geom_type == 'GeometryCollection' else part)
        return parts

    def show(areas):
        return [names.get(key, key) for key in areas]

    def matched(shape, parts):
        return len(parts) == 1 and _same(shape, target[next(iter(parts))])

    def split_options(shape, parts, codes, examples):
        axes = _transition_axes(parts)
        if not axes:
            codes['no_straight_transition'] += 1
        for axis in axes:
            if not budget['cuts']:
                budget['limited'] = True
                codes['search_limit'] += 1
                break
            budget['cuts'] -= 1
            candidate, reason, cell = _split_on_transition(shape, parts, axis, fp.frame, budget)
            if candidate is not None:
                yield candidate
            else:
                codes[reason] += 1
                if cell is not None:
                    examples.setdefault(reason, cell)

    def search_split(shape, parts):
        codes, examples = Counter(), {}
        candidate = next(split_options(shape, parts, codes, examples), None)
        return candidate, [{'reason': key, 'count': n, 'cell': examples.get(key)} for key, n in codes.most_common()]

    working = {str(key): (shape, owners(shape)) for key, shape in sorted(native.items())}
    original = working.copy()
    unsegmented = _join(list(_polygons(difference(fp.shape, union_all(list(native.values()), grid_size=GRID), grid_size=GRID))))
    steps = []
    rejected = {}

    def split_step(parts_map, into, ref, candidate):
        pieces, sides, seam, rounded, islands = candidate
        n = len(into) + 1
        refs = [f'P{n}a', f'P{n}b']
        del parts_map[ref]
        parts_map.update({r: (p, owners(p)) for r, p in zip(refs, pieces)})
        into.append({'kind': 'split', 'inputs': [ref], 'outputs': refs,
                     'groups': [show(side) for side in sides], 'lines': _preview_lines(seam),
                     'grid_equivalent': rounded, 'island_assumption': islands})

    def merge_step(parts_map, into, a, b, combined, seam, temporary):
        inputs = (parts_map[a][0], parts_map[b][0])
        del parts_map[a], parts_map[b]
        ref = f'P{len(into)+1}'
        parts = owners(combined)
        parts_map[ref] = (combined, parts)
        into.append({'kind': 'merge', 'inputs': [a, b], 'outputs': [ref],
                     'groups': [show(parts)], 'lines': _preview_lines(seam), 'temporary': temporary,
                     'island_assumption': any(s.geom_type == 'MultiPolygon' for s in (combined, *inputs))})
        return ref

    def adjacent(a, b):
        seam = intersection(a.boundary, b.boundary, grid_size=GRID)
        if seam.length <= 0:
            return None
        combined = union_all([a, b], grid_size=GRID)
        # A positive-length shared edge is always required; never bridge walls or corner contacts.
        return combined, seam

    def finish_temporary(tentative, records):
        unmatched = next((ref for ref, (s, p) in tentative.items() if not matched(s, p)), None)
        if unmatched is None:
            return tentative, records
        if len(records) >= MAX_STEPS:
            budget['limited'] = True
            return None
        for candidate in split_options(*tentative[unmatched], Counter(), {}):
            trial, edits = tentative.copy(), records.copy()
            split_step(trial, edits, unmatched, candidate)
            if resolved := finish_temporary(trial, edits):
                return resolved
        return None

    def temporary_sequence():
        open_refs = [key for key, (shape, parts) in working.items() if parts and not matched(shape, parts)]
        for size in (2, 3):
            for refs in combinations(open_refs, size):
                if not budget['merges'] or not budget['cuts']:
                    budget['limited'] = True
                    return None
                budget['merges'] -= 1
                involved = sorted(set().union(*(working[key][1] for key in refs)))
                if len(involved) < 2 or len(steps)+size+len(involved)-2 > MAX_STEPS:
                    continue
                group = union_all([working[key][0] for key in refs], grid_size=GRID)
                # The group must cover every affected Area without drawing in unrelated floor.
                if group.geom_type != 'Polygon' or not _same(group, union_all([target[key] for key in involved], grid_size=GRID)):
                    continue
                tentative, records = {ref: working[ref] for ref in refs}, steps.copy()
                while len(tentative) > 1:
                    pair = next(((a, b, *merged) for a, b in combinations(tentative, 2)
                                 if (merged := adjacent(tentative[a][0], tentative[b][0]))), None)
                    if pair is None:
                        break
                    merge_step(tentative, records, *pair, True)
                if len(tentative) != 1:
                    continue
                resolved = finish_temporary(tentative, records)
                if resolved and len(resolved[0]) == len(involved):
                    return refs, *resolved
        return None

    while len(steps) < MAX_STEPS:
        found = False
        for ref, (shape, parts) in list(working.items()):
            if ref in rejected or len(parts) < 2:
                continue
            candidate, reasons = search_split(shape, parts)
            if candidate:
                split_step(working, steps, ref, candidate)
                found = True
                break
            rejected[ref] = reasons
        if found:
            continue
        for (a, (sa, oa)), (b, (sb, ob)) in combinations(working.items(), 2):
            if (len(oa) == 1 and oa.keys() == ob.keys() and not matched(sa, oa) and not matched(sb, ob)
                    and (merged := adjacent(sa, sb))
                    and (merged[0].geom_type == 'Polygon' or _same(merged[0], target[next(iter(oa))]))):
                merge_step(working, steps, a, b, *merged, False)
                found = True
                break
        if found:
            continue
        sequence = temporary_sequence()
        if sequence is None:
            break
        refs, tentative, steps = sequence
        for ref in refs:
            del working[ref]
        working.update(tentative)

    by_area = {key: [] for key in keys}
    for shape, parts in working.values():
        for key in parts:
            by_area[key].append(shape)
    remaining = [key for key, shapes in by_area.items() if len(shapes) != 1 or not _same(shapes[0], target[key])]
    complete = not remaining and unsegmented.is_empty and len(working) == len(keys)
    marks = [{'segment': ref, 'areas': show(parts), 'protected': matched(s, parts),
              'components': sum(1 for _ in _polygons(s))} for ref, (s, parts) in original.items()]
    blockers = []
    map_budget = MAX_LINE_POINTS * 4

    def add_blocker(ref, shape, parts, checks):
        nonlocal map_budget
        polygons = [rings for p in _polygons(shape) for rings in shape_rings(p)]
        count = sum(len(ring) for polygon in polygons for ring in polygon)
        blockers.append({'segment': ref, 'areas': show(parts), 'polygons': polygons if count <= map_budget else [],
                         'checks': checks})
        if count <= map_budget:
            map_budget -= count

    if not unsegmented.is_empty:
        add_blocker(None, unsegmented, owners(unsegmented), [{'reason': 'unsegmented', 'count': 1, 'cell': None}])
    for ref, (shape, parts) in working.items():
        if not matched(shape, parts):
            add_blocker(ref, shape, parts, rejected.get(ref) or [{'reason': 'no_verified_rejoin', 'count': 1, 'cell': None}])
    return {'status': ('matches' if not steps else 'planned') if complete else ('partial' if steps else 'blocked'),
            'robot_count': len(original), 'target_count': len(keys), 'projected_count': len(working),
            'steps': steps, 'unplanned': show(remaining), 'unsegmented': not unsegmented.is_empty,
            'inventory': marks, 'blockers': blockers,
            'island_assumptions': any(step['island_assumption'] for step in steps),
            'limited': budget['limited'] or len(steps) == MAX_STEPS}

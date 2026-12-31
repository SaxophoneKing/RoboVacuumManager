"""Test finite strokes from published native-map transitions; no device operations."""
from itertools import combinations, product
from math import ceil, floor, hypot

import numpy as np
from shapely import contains_xy, get_coordinates, intersection, intersects_xy, set_precision, union_all
from shapely.errors import ShapelyError
from shapely.geometry import LineString, MultiLineString
from shapely.ops import linemerge, split

from .native_boundary_plan import MAX_GRID_PER_CUT, MAX_TRIALS, _axis, _lines, _preview_lines, _same
from .native_cut_diagnostics import compare_rounding, ownership_difference
from .space_plan import GRID, to_robot


# Only for proposing a stroke from nearly collinear clipped spans. No
# tolerance here is used to verify floor coverage or to accept a boundary.
_JOIN_DISCOVERY_TOL = 0.025
_MAX_JOINED_COMPONENTS = 16


def finite_strokes(owners, *, bridges_only=False):
    """Join aligned spans of the same published divider, not unrelated walls."""
    singles, bridges = set(), set()

    def order(pair):
        return -hypot(pair[0][0]-pair[1][0], pair[0][1]-pair[1][1]), pair

    for a, b in combinations(owners.values(), 2):
        spans = list(_lines(intersection(a.boundary, b.boundary, grid_size=GRID)))
        if not spans:
            continue
        shared = linemerge(spans) if len(spans) > 1 else spans[0]
        straight = {tuple(sorted([line.coords[0], line.coords[-1]])) for line in _lines(shared) if _axis(line)}
        singles.update(straight)
        pending = sorted(straight, key=order)[:MAX_TRIALS]
        # Use the longest available span as the directional reference. Do not
        # derive a slope from rounded or clipped one-cell spans individually.
        while len(pending) > 1:
            (x, y), (ex, ey) = pending[0]
            length = hypot(ex-x, ey-y)
            dx, dy = (ex-x)/length, (ey-y)/length
            aligned, other = [], []
            for span in pending:
                group = aligned if all(abs(dx*(py-y)-dy*(px-x)) <= _JOIN_DISCOVERY_TOL
                                       for px, py in span) else other
                group.append(span)
            if len(aligned) > 1:
                coords = sorted((p for pair in aligned for p in pair), key=lambda p: (p[0]-x)*dx+(p[1]-y)*dy)
                bridges.add(tuple(sorted((coords[0], coords[-1]))))
            pending = other
    # A bridge is a separate trial, never a replacement of the published shape.
    if not bridges_only:
        for ends in sorted(singles, key=order):
            yield LineString(ends), False
    for ends in sorted(bridges-singles, key=order):
        yield LineString(ends), True


def _same_floor(a, b):
    """Prove equality on the existing geometry grid, without pairwise clipping."""
    try:
        if a.equals(b):
            return True
    except ShapelyError:
        pass
    try:
        return _same(a, b)
    except ShapelyError:
        # Independent precision reduction, followed by exact topology. If
        # neither method is able to verify, the caller leaves the trial blocked.
        return set_precision(a, GRID).equals(set_precision(b, GRID))


def _union(parts):
    if len(parts) == 1:
        return parts[0]
    try:
        return union_all(parts, grid_size=GRID)
    except ShapelyError:
        return union_all([set_precision(p, GRID) for p in parts], grid_size=0)


def _published_groups(pieces, owners):
    """Seed groups with interior points. The caller proves full side equality."""
    groups = [[], []]
    for key, owner in owners.items():
        point = owner.representative_point()
        hits = [i for i, piece in enumerate(pieces) if piece.contains(point)]
        if len(hits) != 1:
            return None
        groups[hits[0]].append(key)
    return groups if all(groups) else None


def _group_cut_pieces(pieces, stroke, *, require_sides=False):
    """Group whole pieces into two outputs; the finite stroke already did the cut."""
    if len(pieces) < 2:
        return None
    if len(pieces) == 2 and not require_sides:
        # A short valid cut can leave a connected piece that wraps around the
        # line's extension. The two actual outputs already define the groups.
        return pieces, [1, 1]
    (x, y), (a, b) = stroke.coords
    length = hypot(a-x, b-y)
    dx, dy = (a-x)/length, (b-y)/length
    bands = None
    groups = [[], []]
    for piece in pieces:
        coords = get_coordinates(piece)
        side = dx*(coords[:,1]-y) - dy*(coords[:,0]-x)
        positive, negative = bool(np.any(side > 4*GRID)), bool(np.any(side < -4*GRID))
        if positive and negative:
            # If the piece wraps around a finite endpoint, look only at its
            # side along the tested stroke. Exclude a narrow numerical fringe.
            if bands is None:
                bands = [stroke.buffer(sign*32*GRID, single_sided=True).difference(
                         stroke.buffer(sign*8*GRID, single_sided=True)) for sign in (1, -1)]
            positive, negative = (intersection(piece, band, grid_size=GRID).area > 0 for band in bands)
        if positive == negative:
            return None
        groups[0 if positive else 1].append(piece)
    if not all(groups):
        return None
    return [_union(group) for group in groups], list(map(len, groups))


def _nudge(stroke):
    """Numerical tolerance at the endpoints only, not extension across the floor."""
    (x, y), (a, b) = stroke.coords
    dx, dy = a - x, b - y
    eps = GRID * 2 / max(abs(dx), abs(dy), GRID)
    return LineString([(x - dx * eps, y - dy * eps), (a + dx * eps, b + dy * eps)])


def _robot_endpoints_mm(stroke, frame):
    """Encode the two finite endpoints using the verified V1 transform."""
    coords = list(to_robot(stroke, frame).coords)
    if len(coords) != 2:
        return None
    ends = [tuple(round(v) for v in p) for p in coords]
    if ends[0] == ends[1] or any(not 0 <= v <= 65535 for p in ends for v in p):
        return None
    return ends


def _stroke_from_robot_mm(ends, frame):
    left, top, _, height, pitch = frame
    return LineString([((u/50-left)*pitch, (height-1+top-v/50)*pitch) for u,v in ends])


def _rounded_stroke(stroke, frame):
    ends = _robot_endpoints_mm(stroke, frame)
    return None if ends is None else _stroke_from_robot_mm(ends, frame)


def nearby_endpoint_pairs(core, stroke, frame):
    """Order nearby encodings; no candidate can move an encoded coordinate by >1 mm."""
    base = _robot_endpoints_mm(stroke, frame)
    if base is None:
        return []
    (ax, ay), (bx, by) = tuple(to_robot(stroke, frame).coords)
    dx, dy = bx-ax, by-ay

    def rank(ends):
        # Prefer endpoints on/outside the connected floor, then strokes that
        # stay close to the original axis. These are ordering rules, not checks.
        line = _stroke_from_robot_mm(ends, frame)
        inside = sum(bool(contains_xy(core, x, y)) for x, y in line.coords)
        drift = max(abs(dx*(y-ay) - dy*(x-ax)) for x,y in ends)
        movement = sum((a-b)**2 for p,q in zip(ends, base, strict=True) for a,b in zip(p,q, strict=True))
        return inside, round(drift, 9), movement, ends

    variants = []
    for a,b,c,d in product((0,-1,1), repeat=4):
        if not (a or b or c or d):
            continue
        ends = ((base[0][0]+a, base[0][1]+b), (base[1][0]+c, base[1][1]+d))
        if ends[0] != ends[1] and all(0 <= v <= 65535 for end in ends for v in end):
            variants.append(ends)
    return sorted(variants, key=rank)


def _grid_check(core, parts, strokes, frame, budget):
    """Check actual output polygons and finite strokes, not infinite half-planes."""
    _, _, width, height, pitch = frame
    x0, y0, x1, y1 = core.bounds
    c0, c1 = max(0, floor(x0/pitch)), min(width, ceil(x1/pitch))
    r0, r1 = max(0, floor(y0/pitch)), min(height, ceil(y1/pitch))
    size = (c1-c0)*(r1-r0)
    if size <= 0 or size > min(MAX_GRID_PER_CUT, budget['grid']):
        budget['limited'] = True
        return 'grid_limit', None
    budget['grid'] -= size
    x, y = np.meshgrid((np.arange(c0,c1)+.5)*pitch, (np.arange(r0,r1)+.5)*pitch)
    active = contains_xy(core, x, y)
    for stroke in strokes:
        ambiguous = active & intersects_xy(stroke.buffer(3*GRID, cap_style='square'), x, y)
        if np.any(ambiguous):
            row, col = np.argwhere(ambiguous)[0]
            return 'grid_tie', {'row':int(row)+r0+1, 'column':int(col)+c0+1}
    if not all(np.any(contains_xy(piece, x, y)) for piece in parts):
        return 'no_floor_cell', None
    return None, None


def start_stroke_trace(stroke):
    """Capture the input before calling any split, clip, or ownership operation."""
    return {'endpoints': [{'x': x, 'y': y} for x, y in stroke.coords],
            'crossings': [], 'span_count': None, 'piece_count': None, 'stage': 'published',
            'reason': None, 'cell': None}


def _crossed_floor(core, stroke):
    if core.is_empty:
        return MultiLineString()
    lines = list(_lines(stroke.intersection(core)))
    return MultiLineString(lines).difference(core.boundary) if lines else MultiLineString()


def _clip_crossings(core, stroke, trace):
    # Rendering is independent of the verdict. A failed clip must not hide the
    # endpoints, invalidate a verified cut, or be reported as zero crossings.
    trace.update(crossings=[], span_count=None, crossings_unavailable=False)
    try:
        crossed = _crossed_floor(core, stroke)
        trace['crossings'] = _preview_lines(crossed)[:16]
        trace['span_count'] = sum(1 for _ in _lines(crossed))
    except ShapelyError:
        trace.update(crossings=[], span_count=None, crossings_unavailable=True)


def _covers_core_once(core, sides):
    left, right = (set_precision(piece, GRID) for piece in sides)
    return left.relate_pattern(right, 'F********') and _same_floor(core, _union(sides))


def _reference_sides(owners, groups):
    return [_union([owners[k] for k in group]) for group in groups]


def _grid_reference(core, desired, owners, groups, stroke, frame, budget):
    """Recover a published label order only when all scoped floor cells agree."""
    choices = [groups] if groups is not None else []
    if len(owners) == 2:
        first, second = sorted(owners)
        for pair in ([[first], [second]], [[second], [first]]):
            if pair not in choices:
                choices.append(pair)
    best = None
    for choice in choices:
        reference = _reference_sides(owners, choice)
        if not _covers_core_once(core, reference):
            continue
        check = compare_rounding(core, reference, desired, (stroke,), frame, budget, fixed_order=True)
        if check['status'] == 'equivalent':
            return choice, reference, check
        changed = check.get('changed')
        rank = (changed is None, changed if changed is not None else 0)
        if best is None or rank < best[0]:
            best = rank, check
    return None, None, best[1] if best else {'status':'unavailable', 'reason':'grid_alignment'}


def assess_stroke(core, owners, stroke, frame, budget, *, trace=None, require_sides=False,
                  allow_grid_preview=False, rejected_sides=None, probe_endpoints=None):
    """Assess the published stroke and its encoding (or a read-only endpoint probe)."""
    if trace is None:
        trace = start_stroke_trace(stroke)

    def reject(reason, cell=None):
        trace.update(reason=reason, cell=cell)
        return None, trace

    _clip_crossings(core, stroke, trace)
    operation = 'published_split'
    try:
        desired = list(split(core, _nudge(stroke)).geoms)
        trace['piece_count'] = len(desired)
        if len(desired) < 2:
            return reject('finite_piece_count')
        operation = 'published_side_grouping'
        sides = _group_cut_pieces(desired, stroke, require_sides=require_sides)
        if sides is None:
            return reject('ambiguous_floor_side')
        desired, published_counts = sides
        operation = 'published_coverage'
        if not _covers_core_once(core, desired):
            return reject('incomplete_target')
        operation = 'published_ownership'
        groups = None
        reference = None
        matches = False
        try:
            groups = _published_groups(desired, owners)
            if groups is not None:
                reference = _reference_sides(owners, groups)
                matches = all(_same_floor(piece, wanted) for piece, wanted in zip(desired, reference, strict=True))
        except ShapelyError:
            if not allow_grid_preview:
                trace['ownership_difference'] = ownership_difference(desired, owners, groups)
                raise
        if not matches:
            trace['ownership_difference'] = ownership_difference(desired, owners, groups)
            if not allow_grid_preview:
                return reject('crosses_area')
            operation = 'published_grid'
            groups, reference, check = _grid_reference(core, desired, owners, groups, stroke, frame, budget)
            trace['published_grid_comparison'] = check
            if groups is None:
                if rejected_sides is not None:
                    rejected_sides.update(sides=desired, groups=None)
                return reject('crosses_area')
        trace.update(published_groups=groups, published_side_piece_counts=published_counts)
        operation = 'round_endpoints'
        if probe_endpoints is None:
            rounded = _rounded_stroke(stroke, frame)
        else:
            # Keep the published finite stroke and target comparison fixed.
            rounded = _stroke_from_robot_mm(probe_endpoints, frame)
        if rounded is None:
            return reject('invalid_coordinates')
        trace.update(stage='rounded', endpoints=[{'x': x, 'y': y} for x, y in rounded.coords],
                     published_piece_count=trace['piece_count'], piece_count=None)
        _clip_crossings(core, rounded, trace)
        operation = 'rounded_split'
        actual = list(split(core, _nudge(rounded)).geoms)
        trace['piece_count'] = len(actual)
        if len(actual) < 2:
            return reject('rounding_changes_cut')
        operation = 'rounded_side_grouping'
        sides = _group_cut_pieces(actual, rounded, require_sides=require_sides)
        if sides is None:
            return reject('rounding_changes_cut')
        actual, rounded_counts = sides
        operation = 'rounded_comparison'
        permutations = range(1) if require_sides else range(2)
        try:
            match = next((i for i in permutations if _same_floor(desired[i], actual[0]) and
                          _same_floor(desired[1-i], actual[1])), None)
        except ShapelyError:
            if not allow_grid_preview:
                raise
            match = None
        if match is None or not matches:
            trace['grid_comparison'] = compare_rounding(core, reference, actual, (stroke, rounded), frame,
                                                        budget, fixed_order=require_sides)
            if not (allow_grid_preview and trace['grid_comparison']['status'] == 'equivalent'):
                if rejected_sides is not None:
                    rejected_sides.update(sides=actual, groups=groups)
                return reject('rounding_moves_boundary')
            operation = 'published_grid'
            published_grid = trace.get('published_grid_comparison')
            if published_grid is None:
                published_grid = compare_rounding(core, reference, desired, (stroke,), frame, budget, fixed_order=True)
                trace['published_grid_comparison'] = published_grid
            if published_grid['status'] != 'equivalent':
                if rejected_sides is not None:
                    rejected_sides.update(sides=actual, groups=groups)
                return reject('rounding_moves_boundary')
            operation = 'rounded_coverage'
            if not _covers_core_once(core, actual):
                return reject('incomplete_target')
            swap = int(trace['grid_comparison']['swapped'])
            trace.update(verification='grid', side_piece_counts=[rounded_counts[swap], rounded_counts[1-swap]])
            return ([actual[swap], actual[1-swap]], groups, rounded), trace
        trace['side_piece_counts'] = [rounded_counts[match], rounded_counts[1-match]]
        operation = 'floor_grid'
        reason, cell = _grid_check(core, desired, (stroke, rounded), frame, budget)
        if reason:
            return reject(reason, cell)
    except ShapelyError:
        trace['error_step'] = operation
        return reject('geometry_check_failed')
    return (desired, groups, rounded), trace


def assess_joined_stroke(components, owners, owner_keys, stroke, frame, budget, trace, *, outside,
                         allow_grid_preview=False, rejected_sides=None):
    """Use one literal stroke for aligned spans on separate connected pieces.

    Only the two intended Spaces may occupy crossed components. Each checked
    component must independently reproduce both of its published sides. Other
    components are returned untouched for the detached-ownership stage.
    """
    operation = 'joined_components'

    def reject(reason):
        trace['reason'] = reason
        return None

    try:
        rounded = _rounded_stroke(stroke, frame)
        checked = [i for i, core in enumerate(components) if _crossed_floor(core, stroke).length > GRID]
        if len(checked) < 2:
            return reject('joined_not_multiple_components')
        touched = _union([components[i] for i in checked])
        trace['checked_components'] = len(checked)
        _clip_crossings(touched, stroke, trace)
        if rounded is None:
            return reject('invalid_coordinates')
        if any(_crossed_floor(outside, line).length > GRID for line in (stroke, rounded)):
            return reject('joined_crosses_outside_segment')
        if len(checked) > _MAX_JOINED_COMPONENTS or len(checked) > budget['cuts']:
            budget['limited'] = True
            return reject('search_limit')
        budget['cuts'] -= len(checked)
        if checked != [i for i, core in enumerate(components) if _crossed_floor(core, rounded).length > GRID]:
            return reject('joined_rounding_changes_components')
        if any(set(owners[i]) != set(owner_keys) for i in checked):
            return reject('joined_touches_other_floor')
        sides = {key: [] for key in owner_keys}
        total = {key: 0 for key in owner_keys}
        published_total = total.copy()
        orientation = None
        grid_checks = []
        for n, i in enumerate(checked, 1):
            outcome, subtrace = assess_stroke(components[i], owners[i], stroke, frame, budget, require_sides=True,
                                             allow_grid_preview=allow_grid_preview, rejected_sides=rejected_sides)
            if outcome is None:
                if rejected_sides is not None:
                    rejected_sides['component_index'] = i
                trace.update({k: subtrace[k] for k in ('stage','endpoints','piece_count','reason','cell')})
                for key in ('error_step','published_piece_count','published_groups','published_side_piece_counts',
                            'published_grid_comparison','grid_comparison','ownership_difference'):
                    if key in subtrace:
                        trace[key] = subtrace[key]
                trace['failed_component'] = n
                _clip_crossings(touched, rounded if trace['stage'] == 'rounded' else stroke, trace)
                return None
            if subtrace.get('verification') == 'grid':
                grid_checks.append((subtrace['published_grid_comparison'], subtrace['grid_comparison']))
            pieces, groups, _ = outcome
            keys = [side[0] for side in groups]
            if orientation is not None and keys != orientation:
                trace['failed_component'] = n
                return reject('joined_sides_conflict')
            orientation = keys
            for ix, (piece, key) in enumerate(zip(pieces, keys, strict=True)):
                sides[key].append(piece)
                total[key] += subtrace['side_piece_counts'][ix]
                published_total[key] += subtrace['published_side_piece_counts'][ix]
        operation = 'joined_coverage'
        pieces = [_union(sides[key]) for key in owner_keys]
        if not _same_floor(touched, _union(pieces)):
            return reject('incomplete_target')
        trace.update(stage='rounded', endpoints=[{'x': x, 'y': y} for x,y in rounded.coords],
                     piece_count=sum(total.values()), published_piece_count=sum(published_total.values()),
                     published_groups=[[key] for key in owner_keys],
                     published_side_piece_counts=[published_total[key] for key in owner_keys],
                     side_piece_counts=[total[key] for key in owner_keys])
        if grid_checks:
            def aggregate(index):
                return {'status':'equivalent', 'changed':0, 'ambiguous':0, 'partial':0, 'marks':[],
                        'compared':sum(pair[index]['compared'] for pair in grid_checks)}
            trace.update(verification='grid', grid_components=len(grid_checks),
                         published_grid_comparison=aggregate(0), grid_comparison=aggregate(1))
        _clip_crossings(touched, rounded, trace)
        return pieces, [[key] for key in owner_keys], rounded, checked
    except ShapelyError:
        trace['error_step'] = operation
        return reject('geometry_check_failed')

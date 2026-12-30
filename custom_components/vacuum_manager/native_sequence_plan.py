"""Preview a divide-first native room sequence against a saved target partition.

This is a bounded geometry model, not a firmware capability check. Plan-local
fragment references are never usable native IDs, even when a merge has a primary.
"""
from collections import Counter
from dataclasses import dataclass
from math import ceil, floor as floor_index

import numpy as np

from shapely import contains_xy, difference, get_num_coordinates, intersection, intersects_xy, union_all
from shapely.errors import ShapelyError
from shapely.strtree import STRtree

from .native_boundary_plan import MAX_GRID_PER_CUT, MAX_STEPS, _preview_lines
from .native_finite_cut import (
    _covers_core_once, _crossed_floor, _robot_endpoints_mm, _same_floor, assess_stroke, finite_strokes,
)
from .native_sequence_diagnostics import MAX_POINTS, MAX_SAMPLES, MAX_SAMPLES_PER_BLOCKER, rejection_samples
from .room_coverage import _join, _polygons
from .room_layout import MAX_VERTICES, shape_of, shape_rings
from .space_plan import GRID

_MAX_TRIALS = 96
_MAX_TRIALS_PER_FRAGMENT = 24
_MAX_GRID = 750_000
_MAX_COMPONENTS = 256
_MAX_ROOMS_PER_DIVIDE = 16
_MAX_OVERLAY_POINTS = 9_600
_MAX_CELL_GRID = 1_500_000
_MAX_LOOKAHEAD_TRIALS = 48
_MAX_LOOKAHEAD_GRID = 250_000
_MAX_LOOKAHEAD_CHOICES = 4


def _intersect(a, b):
    return _join(list(_polygons(intersection(a, b, grid_size=GRID))))


def _union(parts):
    return union_all(list(parts), grid_size=GRID)


def _edge(a, b):
    return intersection(a.boundary, b.boundary, grid_size=GRID)


@dataclass
class _Fragment:
    shape: object
    parts: dict


@dataclass
class _Divide:
    children: tuple
    groups: list
    line: object
    grid_only: bool
    detached: int
    counts: list
    floor_cells: int | None
    grid_detached: list

    @property
    def priority(self):
        # A plan-local impact measure, not a prediction of which ID survives.
        return (self.floor_cells is None, self.floor_cells or 0, self.grid_only,
                self.detached, sum(self.counts), self.line.length, tuple(self.line.coords))


def _centre_grid(shape, frame, budget):
    _, _, width, height, pitch = frame
    x0, y0, x1, y1 = shape.bounds
    c0, c1 = max(0, floor_index(x0/pitch)), min(width, ceil(x1/pitch))
    r0, r1 = max(0, floor_index(y0/pitch)), min(height, ceil(y1/pitch))
    size = (c1-c0)*(r1-r0)
    if c0 >= c1 or r0 >= r1 or size > min(MAX_GRID_PER_CUT, budget['cell_grid']):
        budget['limited'] = True
        return None
    budget['cell_grid'] -= size
    return np.meshgrid((np.arange(c0,c1)+.5)*pitch, (np.arange(r0,r1)+.5)*pitch)


def _detached_centres(shape, owners, frame, budget):
    xy = _centre_grid(shape, frame, budget)
    if xy is None:
        return None
    active = intersects_xy(shape, *xy)
    x, y = (coord[active] for coord in xy)
    hits = np.zeros(len(x), dtype=np.int32)
    counts = {}
    for key, part in owners.items():
        mask = contains_xy(part, x, y)
        hits += mask
        counts[key] = int(mask.sum())
    return {'total': len(x), 'ambiguous': int(((hits != 1) | ~contains_xy(shape, x, y)).sum()), 'counts': counts}


def _attempt_split(fragment, lookup, floor, frame, budget, *, first_only=False):
    """Split one connected component; account for any untouched pieces explicitly."""
    if not budget['cuts'] or len(fragment.parts) > _MAX_ROOMS_PER_DIVIDE:
        budget['limited'] = True
        return [], [{'reason': 'search_limit', 'count': 1}], []
    rejected, cells, samples, candidates, centre_cache = Counter(), {}, [], {}, {}
    shape = fragment.shape
    components = sorted(_polygons(shape), key=lambda s: (-s.area, s.bounds))
    if len(components) > _MAX_COMPONENTS:
        budget['limited'] = True
        return [], [{'reason': 'component_search_limit', 'count': 1}], []
    local = [lookup(part) for part in components] if len(components) > 1 else [fragment.parts]
    outside = difference(floor, shape, grid_size=GRID)

    def reject(reason, component, component_owners, stroke=None, trace=None, **detail):
        rejected[reason] += 1
        if trace and trace.get('cell'):
            cells.setdefault(reason, trace['cell'])
        if not first_only and len(samples) < MAX_SAMPLES_PER_BLOCKER:
            samples.append({'reason': reason, 'component': component, 'rooms': sorted(k+1 for k in component_owners),
                            **({'stroke': stroke, 'trace': trace} if stroke is not None else {}), **detail})

    trial_left = _MAX_TRIALS_PER_FRAGMENT
    for i, (core, owners) in enumerate(zip(components, local, strict=True)):
        if len(owners) < 2:
            continue
        strokes = list(finite_strokes(owners))
        if not strokes:
            reject('no_straight_transition', i+1, owners, component_shape=core)
        for stroke, _ in strokes:
            if not trial_left or not budget['cuts']:
                budget['limited'] = True
                rejected['search_limit'] += 1
                break
            budget['cuts'] -= 1
            trial_left -= 1
            detail = {} if not first_only and len(samples) < MAX_SAMPLES_PER_BLOCKER else None
            outcome, trace = assess_stroke(core, owners, stroke, frame, budget, allow_grid_preview=True,
                                           rejected_sides=detail)
            if outcome is None:
                if any(trace.get(key, {}).get('reason') == 'grid_limit'
                       for key in ('published_grid_comparison', 'grid_comparison')):
                    budget['limited'] = True
                reject(trace['reason'], i+1, owners, stroke, trace, side_detail=detail, owners=owners)
                continue
            pieces, groups, rounded = outcome
            lines = (stroke, rounded)
            crossing = next((line for line in lines if _crossed_floor(outside, line).length > GRID), None)
            if crossing is not None:
                reject('stroke_crosses_outside_segment', i+1, owners, stroke, trace, crossing=(outside, crossing))
                continue
            carry = [{}, {}]
            grid_detached = []
            for j, shape_part in enumerate(components):
                if j == i:
                    continue
                keys = local[j]
                crossing = next((line for line in lines if _crossed_floor(shape_part, line).length > GRID), None)
                if crossing is not None:
                    reject('stroke_touches_detached', i+1, owners, stroke, trace, crossing=(shape_part, crossing),
                           detached=('stroke_crosses_piece', shape_part, keys, groups, j+1, None))
                    break
                covered = bool(keys) and _same_floor(shape_part, _union(keys.values()))
                possible = [k for k, group in enumerate(groups) if covered and set(keys) <= set(group)]
                centres = None
                if not possible and keys and len(keys) <= _MAX_ROOMS_PER_DIVIDE:
                    if j not in centre_cache:
                        centre_cache[j] = _detached_centres(shape_part, keys, frame, budget)
                    centres = centre_cache[j]
                    # Only project a mixed island whole if it belongs to a single
                    # terminal room on the native cell grid. Never use a majority,
                    # move it across a centre tie, or drop an absent target.
                    if (covered and set(keys) <= set(groups[0] + groups[1])
                            and centres and centres['total'] and not centres['ambiguous']):
                        possible = [k for k, group in enumerate(groups) if len(group) == 1
                                    and centres['counts'].get(group[0]) == centres['total']]
                        if possible:
                            owner = groups[possible[0]][0]
                            grid_detached.append({'component': j+1, 'room': owner+1, 'cells': centres['total'],
                                                  'other_px2': round(sum(part.area for key, part in keys.items()
                                                                         if key != owner), 3)})
                            keys = {owner: shape_part}
                if len(possible) != 1:
                    reject('detached_owner_unresolved', i+1, owners, stroke, trace,
                           detached=(None, shape_part, keys, groups, j+1, centres))
                    break
                side = carry[possible[0]]
                for key, part in keys.items():
                    side.setdefault(key, []).append(part)
            else:
                if set(groups[0]).intersection(groups[1]) or set(groups[0] + groups[1]) != set(fragment.parts):
                    reject('crosses_area', i+1, owners, stroke, trace)
                    continue
                # Mixed children retain their saved target partition. In the
                # conditional island case the whole island goes to a terminal
                # child; the final polygon check still uses the original target.
                projected = [{k: fragment.parts[k] for k in group} for group in groups]
                if grid_detached:
                    projected = [{k: _union([owners[k], *carry[side].get(k, [])]) for k in group}
                                 for side, group in enumerate(groups)]
                child_shapes = [_union(parts.values()) for parts in projected]
                actual = [_union([piece, *(p for parts in islands.values() for p in parts)])
                          for piece, islands in zip(pieces, carry, strict=True)]
                if not _covers_core_once(shape, child_shapes) or not _covers_core_once(shape, actual):
                    reject('incomplete_target', i+1, owners, stroke, trace)
                    continue
                xy = None if first_only else _centre_grid(shape, frame, budget)
                impact = min(int(contains_xy(piece, *xy).sum()) for piece in actual) if xy is not None else None
                result = _Divide(tuple(_Fragment(part, mapping) for part, mapping in zip(child_shapes, projected, strict=True)),
                                 groups, rounded, bool(grid_detached or trace.get('verification') == 'grid'),
                                 len(components)-1, trace['side_piece_counts'], impact, grid_detached)
                if first_only:
                    return [result], [], []
                # Look-ahead is identical for the same projected target groups.
                # Keep geometry-distinct conditional assignments separate.
                key = (tuple(sorted(tuple(sorted(g)) for g in groups)),
                       tuple(sorted(child.shape.normalize().wkb for child in result.children))
                       if grid_detached else ())
                old = candidates.get(key)
                if old is None or result.priority < old.priority:
                    candidates[key] = result
        if rejected['search_limit']:
            break
    checks = [{'reason': reason, 'count': n, **({'cell': cells[reason]} if reason in cells else {})}
              for reason, n in rejected.most_common()]
    return (sorted(candidates.values(), key=lambda trial: trial.priority),
            checks or [{'reason': 'no_divider_within_component', 'count': 1}], samples)


def _choose_divide(candidates, lookup, floor, frame, left):
    """Prefer the smallest candidate unless another avoids a known next-step dead end."""
    def continuation(trial):
        unknown = False
        for child in trial.children:
            if len(child.parts) < 2:
                continue
            # A probe can use only a slice of the separate look-ahead budget;
            # it may not starve the main search or treat exhaustion as failure.
            probe = {'cuts': min(left['cuts'], 12), 'grid': min(left['grid'], 80_000),
                     'cell_grid': min(left['cell_grid'], 80_000), 'diagnostic_grid': min(left['diagnostic_grid'], 80_000),
                     'limited': False}
            before = probe.copy()
            options, _, _ = _attempt_split(child, lookup, floor, frame, probe, first_only=True)
            for k in ('cuts', 'grid', 'cell_grid', 'diagnostic_grid'):
                left[k] -= before[k] - probe[k]
            if not options:
                if not probe['limited']:
                    return 'blocked'
                unknown = left['limited'] = True
        return 'unknown' if unknown else 'continues'

    if len(candidates) == 1 or continuation(candidates[0]) != 'blocked':
        return candidates[0], False
    for trial in candidates[1:_MAX_LOOKAHEAD_CHOICES]:
        if continuation(trial) == 'continues':
            return trial, True
    if len(candidates) > _MAX_LOOKAHEAD_CHOICES:
        left['limited'] = True
    return candidates[0], False


def simulate_sequence(fp, native, targets):
    """Return a deterministic partial or complete preview; never merge before dividing."""
    keys = range(len(targets))
    tree = STRtree(targets)

    def lookup(shape):
        return {i: part for i in sorted(map(int, tree.query(shape, predicate='intersects')))
                if (part := _intersect(shape, targets[i])).area > 0}

    native = {f'N{key}': _join(list(_polygons(shape))) for key, shape in sorted(native.items()) if shape.area > 0}
    if sum(get_num_coordinates(s) for s in [*native.values(), *targets]) > MAX_VERTICES:
        return {'state': 'too_complex'}
    native_cover = _union(native.values())
    shapes = list(native.values())
    native_tree = STRtree(shapes)
    if (not _same_floor(native_cover, _intersect(native_cover, fp.shape)) or any(
            _intersect(a, shapes[j]).area for i, a in enumerate(shapes)
            for j in native_tree.query(a, predicate='intersects') if j > i)):
        return {'state': 'native_geometry_unverified'}
    unsegmented = _join(list(_polygons(difference(fp.shape, native_cover, grid_size=GRID))))
    budget = {'cuts': _MAX_TRIALS, 'grid': _MAX_GRID, 'cell_grid': _MAX_CELL_GRID, 'limited': False}
    lookahead = {'cuts': _MAX_LOOKAHEAD_TRIALS, 'grid': _MAX_LOOKAHEAD_GRID,
                 'cell_grid': _MAX_LOOKAHEAD_GRID, 'diagnostic_grid': _MAX_LOOKAHEAD_GRID, 'limited': False}
    working = {key: _Fragment(shape, lookup(shape)) for key, shape in native.items()}
    work = list(working)
    pending_divides = {}
    conditional_rooms = set()
    steps, blockers = [], []
    overlay_left = _MAX_OVERLAY_POINTS
    inspection_budget = {'samples': MAX_SAMPLES, 'points': MAX_POINTS}

    def block(ref, shape, areas, checks):
        nonlocal overlay_left
        points = get_num_coordinates(shape)
        polygons = []
        if points <= overlay_left:
            polygons = shape_rings(shape)
            overlay_left -= points
        blockers.append({'segment': ref, 'rooms': sorted(k+1 for k in areas), 'polygons': polygons,
                         'px2': round(shape.area, 3), 'checks': checks})

    def show_lines(geometry):
        nonlocal overlay_left
        if get_num_coordinates(geometry) > overlay_left:
            return []
        lines = _preview_lines(geometry)
        overlay_left -= sum(map(len, lines))
        return lines

    while work or pending_divides:
        for ref in work:
            fragment = working[ref]
            if len(fragment.parts) < 2:
                continue
            if len(steps) >= MAX_STEPS:
                budget['limited'] = True
                block(ref, fragment.shape, fragment.parts, [{'reason': 'search_limit', 'count': 1}])
                continue
            options, reasons, samples = _attempt_split(fragment, lookup, fp.shape, fp.frame, budget)
            if options:
                pending_divides[ref] = _choose_divide(options, lookup, fp.shape, fp.frame, lookahead)
                continue
            block(ref, fragment.shape, fragment.parts, reasons)
            total = sum(r['count'] for r in reasons if r['reason'] not in
                        ('search_limit', 'component_search_limit', 'no_divider_within_component'))
            if total:
                blockers[-1]['rejections'] = rejection_samples(samples, total, inspection_budget)
        work = []
        if not pending_divides:
            break
        if len(steps) >= MAX_STEPS:
            budget['limited'] = True
            for ref in pending_divides:
                fragment = working[ref]
                block(ref, fragment.shape, fragment.parts, [{'reason': 'search_limit', 'count': 1}])
            break
        # Other divides preserve the floor outside each input; a cached trial
        # cannot newly hit a different input just because that input was split.
        ref = min(pending_divides, key=lambda key: pending_divides[key][0].priority[:5])
        trial, reordered = pending_divides.pop(ref)
        n = len(steps)+1
        refs = [f'P{n}a', f'P{n}b']
        original = working.pop(ref)
        for new_ref, child, group in zip(refs, trial.children, trial.groups, strict=True):
            working[new_ref] = child
            work.append(new_ref)
            if trial.grid_detached:
                conditional_rooms.update(k for k in group if not _same_floor(child.parts[k], original.parts[k]))
        steps.append({'kind': 'divide', 'inputs': [ref], 'outputs': refs, 'lines': show_lines(trial.line),
                      'outputs_rooms': [sorted(k+1 for k in side) for side in trial.groups],
                      'endpoints_mm': _robot_endpoints_mm(trial.line, fp.frame), 'grid_only': trial.grid_only,
                      'detached_pieces': trial.detached, 'cut_piece_counts': trial.counts,
                      'affected_floor_cells': trial.floor_cells, 'lookahead_reordered': reordered,
                      'grid_detached': trial.grid_detached})

    # Never merge into a target with a pending mixed-owner fragment. For
    # other targets an unsegmented patch may coexist with a useful partial
    # model, but only complete, connected groups enter the final projection.
    mixed_rooms = set().union(*(item.parts for item in working.values() if len(item.parts) > 1))
    by_room = {k: [] for k in keys}
    for ref, item in working.items():
        if len(item.parts) == 1:
            by_room[next(iter(item.parts))].append(ref)
    final = []
    for k, refs in by_room.items():
        wanted = targets[k]
        if not refs or k in mixed_rooms:
            continue
        ordered = sorted(refs, key=lambda r: -working[r].shape.area)
        anchor, *pending = ordered
        if k in conditional_rooms:
            # Withhold merges and exact completion while the projected outline
            # differs from the saved target after a conditional reassignment.
            modeled = _union(working[ref].shape for ref in refs)
            if not _same_floor(modeled, wanted):
                block(anchor, modeled, [k], [{'reason': 'detached_grid_outline_mismatch', 'count': 1}])
                continue
        merged = working[anchor].shape
        merges = []
        while pending:
            for ref in pending:
                seam = _edge(merged, working[ref].shape)
                if seam.length > 0:
                    merges.append((ref, seam))
                    merged = _union([merged, working[ref].shape])
                    pending.remove(ref)
                    break
            else:
                break
        if pending:
            for ref in pending:
                block(ref, working[ref].shape, [k], [{'reason': 'no_shared_edge_to_primary', 'count': 1}])
            continue
        if len(steps)+len(merges) > MAX_STEPS:
            budget['limited'] = True
            block(anchor, wanted, [k], [{'reason': 'search_limit', 'count': 1}])
            continue
        primary = anchor
        for ref, seam in merges:
            out = f'P{len(steps)+1}'
            steps.append({'kind': 'merge', 'inputs': [primary, ref], 'outputs': [out],
                          'outputs_rooms': [[k+1]], 'primary': anchor, 'lines': show_lines(seam)})
            primary = out
        if _same_floor(merged, wanted):
            final.append({'room': k+1, 'ref': primary, 'primary': anchor})
    if not unsegmented.is_empty:
        block(None, unsegmented, lookup(unsegmented), [{'reason': 'unsegmented', 'count': 1}])
    complete = len(final) == len(targets) and not blockers
    return {'state': ('planned' if steps else 'matches') if complete else ('partial' if steps else 'blocked'),
            'steps': steps, 'blockers': blockers, 'final': final, 'native_count': len(native),
            'target_count': len(targets), 'limited': budget['limited'] or lookahead['limited'],
            'divide_order': 'smallest_valid_first'}


def sequence_preview(fp, index, native, reference, *, fresh):
    """Only compare matching frames and a complete target partition on this read."""
    if not fresh:
        return {'state': 'needs_fresh_map'}
    if fp.unresolved:
        return {'state': 'unclassified_floor'}
    if type(index) is not int or not 0 <= index <= 65535:
        return {'state': 'map_index_unverified'}
    if reference['state'] != 'ready':
        return {'state': reference['state']}
    if any(reference[k]['polygons'] for k in ('gaps', 'overlaps', 'outside')):
        return {'state': 'target_coverage'}
    try:
        # Keep distinct target rooms distinct, including unassigned rooms or
        # two outlines with the same Area name. No Area registry writes here.
        return simulate_sequence(fp, native, [shape_of(room, fp.size)[0] for room in reference['rooms']])
    except (ValueError, ShapelyError):
        return {'state': 'unavailable'}

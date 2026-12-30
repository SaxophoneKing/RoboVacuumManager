"""Preview a divide-first native room sequence against a saved target partition.

This is a bounded geometry model, not a firmware capability check. Plan-local
fragment references are never usable native IDs, even when a merge has a primary.
"""
from collections import Counter, deque
from dataclasses import dataclass

from shapely import difference, get_num_coordinates, intersection, union_all
from shapely.errors import ShapelyError
from shapely.strtree import STRtree

from .native_boundary_plan import MAX_STEPS, _preview_lines
from .native_finite_cut import (
    _covers_core_once, _crossed_floor, _robot_endpoints_mm, _same_floor, assess_stroke, finite_strokes,
)
from .native_sequence_diagnostics import MAX_POINTS, MAX_SAMPLES, MAX_SAMPLES_PER_BLOCKER, rejection_samples
from .room_coverage import _join, _polygons
from .room_layout import MAX_VERTICES, shape_of, shape_rings
from .space_plan import GRID

_MAX_TRIALS = 96
_MAX_GRID = 750_000
_MAX_COMPONENTS = 256
_MAX_ROOMS_PER_DIVIDE = 16
_MAX_OVERLAY_POINTS = 9_600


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


def _attempt_split(fragment, lookup, floor, frame, budget):
    """Split one connected component; account for any untouched pieces explicitly."""
    if not budget['cuts'] or len(fragment.parts) > _MAX_ROOMS_PER_DIVIDE:
        budget['limited'] = True
        return None, [{'reason': 'search_limit', 'count': 1}], []
    rejected, cells, samples = Counter(), {}, []
    shape = fragment.shape
    components = sorted(_polygons(shape), key=lambda s: (-s.area, s.bounds))
    if len(components) > _MAX_COMPONENTS:
        budget['limited'] = True
        return None, [{'reason': 'component_search_limit', 'count': 1}], []
    local = [lookup(part) for part in components] if len(components) > 1 else [fragment.parts]
    outside = difference(floor, shape, grid_size=GRID)

    def reject(reason, component, component_owners, stroke=None, trace=None, **detail):
        rejected[reason] += 1
        if trace and trace.get('cell'):
            cells.setdefault(reason, trace['cell'])
        if len(samples) < MAX_SAMPLES_PER_BLOCKER:
            samples.append({'reason': reason, 'component': component, 'rooms': sorted(k+1 for k in component_owners),
                            **({'stroke': stroke, 'trace': trace} if stroke is not None else {}), **detail})

    for i, (core, owners) in enumerate(zip(components, local, strict=True)):
        if len(owners) < 2:
            continue
        strokes = list(finite_strokes(owners))
        if not strokes:
            reject('no_straight_transition', i+1, owners, component_shape=core)
        for stroke, _ in strokes:
            if budget['cuts'] == 0:
                budget['limited'] = True
                rejected['search_limit'] += 1
                break
            budget['cuts'] -= 1
            detail = {} if len(samples) < MAX_SAMPLES_PER_BLOCKER else None
            outcome, trace = assess_stroke(core, owners, stroke, frame, budget, allow_grid_preview=True,
                                           rejected_sides=detail)
            if outcome is None:
                reject(trace['reason'], i+1, owners, stroke, trace, side_detail=detail, owners=owners)
                continue
            pieces, groups, rounded = outcome
            lines = (stroke, rounded)
            crossing = next((line for line in lines if _crossed_floor(outside, line).length > GRID), None)
            if crossing is not None:
                reject('stroke_crosses_outside_segment', i+1, owners, stroke, trace, crossing=(outside, crossing))
                continue
            carry = [[], []]
            for j, shape_part in enumerate(components):
                if j == i:
                    continue
                keys = local[j]
                crossing = next((line for line in lines if _crossed_floor(shape_part, line).length > GRID), None)
                if crossing is not None:
                    reject('stroke_touches_detached', i+1, owners, stroke, trace, crossing=(shape_part, crossing),
                           detached=('stroke_crosses_piece', shape_part, keys, groups, j+1))
                    break
                side = [k for k, group in enumerate(groups) if len(keys) == 1 and set(keys) <= set(group)]
                if len(side) != 1 or not _same_floor(shape_part, _union(keys.values())):
                    reject('detached_owner_unresolved', i+1, owners, stroke, trace,
                           detached=(None, shape_part, keys, groups, j+1))
                    break
                carry[side[0]].append(shape_part)
            else:
                if set(groups[0]).intersection(groups[1]) or set(groups[0] + groups[1]) != set(fragment.parts):
                    reject('crosses_area', i+1, owners, stroke, trace)
                    continue
                # Use the exact target subpart for chaining. If the rounded
                # cut only matches at cell centres, label this a conditional
                # projection, never claim we reproduced its vector boundary.
                projected = [_union(fragment.parts[k] for k in group) for group in groups]
                if not _covers_core_once(shape, projected) or not _covers_core_once(
                        shape, [_union([piece, *islands]) for piece, islands in zip(pieces, carry, strict=True)]):
                    reject('incomplete_target', i+1, owners, stroke, trace)
                    continue
                return (projected, groups, rounded, trace.get('verification') == 'grid',
                        len(components)-1, trace['side_piece_counts']), [], []
        if not budget['cuts']:
            break
    checks = [{'reason': reason, 'count': n, **({'cell': cells[reason]} if reason in cells else {})}
              for reason, n in rejected.most_common()]
    return None, checks or [{'reason': 'no_divider_within_component', 'count': 1}], samples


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
    budget = {'cuts': _MAX_TRIALS, 'grid': _MAX_GRID, 'limited': False}
    working = {key: _Fragment(shape, lookup(shape)) for key, shape in native.items()}
    work = deque(working)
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

    while work:
        ref = work.popleft()
        fragment = working[ref]
        if len(fragment.parts) < 2:
            continue
        samples = []
        if len(steps) >= MAX_STEPS:
            budget['limited'] = True
            outcome, reasons = None, [{'reason': 'search_limit', 'count': 1}]
        else:
            outcome, reasons, samples = _attempt_split(fragment, lookup, fp.shape, fp.frame, budget)
        if outcome is None:
            block(ref, fragment.shape, fragment.parts, reasons)
            total = sum(r['count'] for r in reasons if r['reason'] not in
                        ('search_limit', 'component_search_limit', 'no_divider_within_component'))
            if total:
                blockers[-1]['rejections'] = rejection_samples(samples, total, inspection_budget)
            continue
        pieces, groups, line, grid, detached, counts = outcome
        n = len(steps)+1
        refs = [f'P{n}a', f'P{n}b']
        del working[ref]
        for new_ref, shape, group in zip(refs, pieces, groups, strict=True):
            working[new_ref] = _Fragment(shape, {k: fragment.parts[k] for k in group})
            work.append(new_ref)
        steps.append({'kind': 'divide', 'inputs': [ref], 'outputs': refs, 'lines': show_lines(line),
                      'outputs_rooms': [sorted(k+1 for k in side) for side in groups],
                      'endpoints_mm': _robot_endpoints_mm(line, fp.frame), 'grid_only': grid,
                      'detached_pieces': detached, 'cut_piece_counts': counts})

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
            'target_count': len(targets), 'limited': budget['limited']}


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

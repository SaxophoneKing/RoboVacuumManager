"""Independent first-edit diagnostics for the current native partition (no I/O)."""
from collections import Counter
from itertools import combinations

from shapely import difference, intersection, union_all
from shapely.errors import GEOSException
from shapely.geometry import LineString
from shapely.ops import split
from shapely.strtree import STRtree

from .native_boundary_plan import (
    MAX_GRID_CHECKS, MAX_MERGE_TRIALS, MAX_TRIALS,
    _preview_lines, _same, _split_on_transition, _transition_axes,
)
from .room_coverage import _join, _polygons
from .space_plan import GRID, to_robot


def _finite_exact(source, desired, seam, frame):
    """Reject an edit that only works when its endpoints are extended across the map."""
    left, top, _, height, pitch = frame
    ends = [tuple(round(v) for v in p) for p in to_robot(LineString([seam.coords[0], seam.coords[-1]]), frame).coords]
    (x, y), (a, b) = [((u / 50 - left) * pitch, (height - 1 + top - v / 50) * pitch) for u, v in ends]
    dx, dy = a - x, b - y
    # Extend only by a numerical tolerance, so a rounded endpoint on an edge can node it.
    eps = GRID * 2 / max(abs(dx), abs(dy), GRID)
    line = LineString([(x - dx * eps, y - dy * eps), (a + dx * eps, b + dy * eps)])
    pieces = list(split(source, line).geoms)
    return len(pieces) == 2 and any(_same(pieces[i], desired[0]) and _same(pieces[1 - i], desired[1]) for i in range(2))


def first_edit_review(target, native, fp, names):
    """Find one geometrically exact, independent step on real IDs, even in a partial plan.

    A split must add only a desired edge. A merge must remove no desired edge,
    and either bring together fragments of one Space or admit an exact next split.
    Neither this test nor the full simulation predicts firmware acceptance.
    """
    keys = sorted(target)
    tree = STRtree([target[k] for k in keys])
    budget = {'cuts': MAX_TRIALS, 'grid': MAX_GRID_CHECKS, 'limited': False}
    native = {seg: shape for seg, shape in sorted(native.items()) if shape.area}
    checks = {seg: Counter() for seg in native}
    cells = {seg: {} for seg in native}
    candidates = []

    def overlaps(shape):
        out = {}
        if shape.is_empty:
            return out
        for i in sorted(tree.query(shape, predicate='intersects')):
            key = keys[i]
            part = _join(list(_polygons(intersection(shape, target[key], grid_size=GRID))))
            if part.area > 0:
                out[key] = part
        return out

    def record(seg, reason, cell=None):
        checks[seg][reason] += 1
        if cell is not None:
            cells[seg].setdefault(reason, cell)

    def exact_groups(parts):
        return [k for k, part in parts.items() if _same(part, target[k])]

    def find_split(shape, parts, rejected):
        if shape.geom_type != 'Polygon':
            rejected('detached_floor')
            return None
        if len(parts) < 2:
            rejected('no_boundary_inside')
            return None
        axes = _transition_axes(parts)
        if not axes:
            rejected('no_straight_transition')
            return None
        best = None
        for axis in axes:
            if not budget['cuts']:
                budget['limited'] = True
                rejected('search_limit')
                break
            budget['cuts'] -= 1
            try:
                result, reason, cell = _split_on_transition(shape, parts, axis, fp.frame, budget)
                if result is None:
                    rejected(reason, cell)
                    continue
                pieces, groups, seam, rounded, islands = result
                if islands:
                    rejected('detached_floor')
                    continue
                if rounded:
                    rejected('rounding_moves_boundary')
                    continue
                if not _finite_exact(shape, pieces, seam, fp.frame):
                    rejected('finite_line_does_not_split')
                    continue
            except GEOSException:
                rejected('geometry_check_failed')
                continue
            completed = [side[0] for side, piece in zip(groups, pieces, strict=True)
                         if len(side) == 1 and _same(piece, target[side[0]])]
            if best is None or len(completed) > len(best[2]):
                best = seam, groups, completed
            if len(completed) == 2:
                break
        return best

    owners = {seg: overlaps(shape) for seg, shape in native.items()}
    protected = {seg for seg, parts in owners.items()
                 if len(parts) == 1 and _same(native[seg], target[next(iter(parts))])}
    for seg, shape in native.items():
        if seg not in protected:
            found = find_split(shape, owners[seg], lambda reason, cell=None: record(seg, reason, cell))
            if found:
                seam, groups, completed = found
                candidates.append((len(completed), 1, {'kind': 'split', 'segments': [seg],
                    'groups': [[names[k] for k in side] for side in groups],
                    'completed': [names[k] for k in completed], 'lines': _preview_lines(seam)}))

    # Remove only an obsolete shared edge. A mixed merge is only useful if the
    # union exposes at least one exact published divider for a later split.
    joins = MAX_MERGE_TRIALS
    adjacent = set()
    for a, b in combinations((seg for seg in native if seg not in protected), 2):
        pa, pb = native[a], native[b]
        seam = intersection(pa.boundary, pb.boundary, grid_size=GRID)
        if not seam.length:
            continue
        adjacent.update((a, b))
        if not joins:
            budget['limited'] = True
            record(a, 'merge_search_limit')
            record(b, 'merge_search_limit')
            break
        joins -= 1
        combined = union_all([pa, pb], grid_size=GRID)
        parts = overlaps(combined)
        reason = None
        if pa.geom_type != 'Polygon' or pb.geom_type != 'Polygon' or combined.geom_type != 'Polygon':
            reason = 'detached_floor'
        elif not parts or not _same(combined, union_all(list(parts.values()), grid_size=GRID)):
            reason = 'incomplete_target'
        elif any(intersection(seam, target[k].boundary, grid_size=GRID).length > 0 for k in parts):
            reason = 'merge_removes_published_edge'
        elif len(parts) > 1 and not find_split(combined, parts, lambda *_: None):
            reason = 'merge_no_followup'
        if reason:
            record(a, reason)
            record(b, reason)
            continue
        completed = exact_groups(parts) if len(parts) == 1 else []
        candidates.append((len(completed), 0 if len(parts) == 1 else -1, {'kind': 'merge', 'segments': [a, b],
            'groups': [[names[k] for k in parts]], 'completed': [names[k] for k in completed],
            'lines': _preview_lines(seam), 'needs_followup_split': len(parts) > 1}))

    for seg in native.keys() - protected - adjacent:
        if len(owners[seg]) < 2 and joins:
            record(seg, 'no_adjacent_unmatched')

    def row(seg, shape, parts):
        reasons = [{'reason': r, 'count': n, 'cell': cells[seg].get(r)} for r, n in checks[seg].most_common()]
        return {'segment': seg, 'protected': seg in protected, 'components': sum(1 for _ in _polygons(shape)),
                'overlaps': [{'name': names[k], 'segment_percent': round(100 * parts[k].area / shape.area, 2),
                              'space_percent': round(100 * parts[k].area / target[k].area, 2)}
                             for k in sorted(parts, key=lambda k: (-parts[k].area, names[k].casefold(), k))],
                'checks': reasons}

    rows = [row(seg, shape, owners[seg]) for seg, shape in native.items()]
    unlabeled = _join(list(_polygons(difference(fp.shape, union_all(list(native.values()), grid_size=GRID), grid_size=GRID))))
    if unlabeled.area:
        checks[None], cells[None] = Counter({'unsegmented': 1}), {}
        rows.append(row(None, unlabeled, overlaps(unlabeled)))
    first = max(candidates, key=lambda item: item[:2])[2] if candidates else None
    return {'segments': rows, 'candidate': first, 'limited': budget['limited']}

"""Independent first-edit diagnostics for the current native partition (no I/O)."""
from collections import Counter
from dataclasses import dataclass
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

_MAX_SPLIT_COMPONENTS = 512


@dataclass
class _Divide:
    seam: LineString
    groups: list[list[str]]
    completed: list[str]
    checked_area: float
    detached_kept: int = 0
    detached_unresolved: int = 0

    @property
    def rank(self):
        return not self.detached_unresolved, len(self.completed), self.checked_area


def _finite_line(seam, frame):
    """The rounded finite stroke, with numerical tolerance only at its ends."""
    left, top, _, height, pitch = frame
    ends = [tuple(round(v) for v in p) for p in to_robot(LineString([seam.coords[0], seam.coords[-1]]), frame).coords]
    (x, y), (a, b) = [((u / 50 - left) * pitch, (height - 1 + top - v / 50) * pitch) for u, v in ends]
    dx, dy = a - x, b - y
    # Extend only by a numerical tolerance, so a rounded endpoint on an edge can node it.
    eps = GRID * 2 / max(abs(dx), abs(dy), GRID)
    return LineString([(x - dx * eps, y - dy * eps), (a + dx * eps, b + dy * eps)])


def _finite_exact(source, desired, line):
    pieces = list(split(source, line).geoms)
    return len(pieces) == 2 and any(_same(pieces[i], desired[0]) and _same(pieces[1 - i], desired[1]) for i in range(2))


def first_edit_review(target, native, fp, names):
    """Find one geometrically exact, independent step on real IDs, even in a partial plan.

    A split must add only a desired edge on the component being cut. Detached
    polygons are accounted for separately from the geometry of that cut. A
    merge must remove no desired edge and either bring together fragments of
    one Space or admit an exact next split.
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

    def account_for_detached(stroke, groups, connected_sides, detached):
        """Model whole pieces by published ownership, never by the infinite cut line."""
        sides = [set(side) for side in groups]
        kept = [[], []]
        reasons = Counter()
        for piece, parts in detached:
            # A finite command may touch another piece, e.g. an island inside a
            # hole. Never claim this piece was left intact in the model.
            if stroke.intersection(piece).difference(piece.boundary).length > GRID:
                reasons['stroke_touches_detached'] += 1
                continue
            matches = [i for i, side in enumerate(sides) if parts and set(parts) <= side]
            if len(matches) != 1 or not _same(piece, union_all(list(parts.values()), grid_size=GRID)):
                reasons['detached_owner_unresolved'] += 1
                continue
            kept[matches[0]].append(piece)
        projected = [union_all([core, *carry], grid_size=GRID)
                     for core, carry in zip(connected_sides, kept, strict=True)]
        return projected, sum(map(len, kept)), reasons

    def find_split(shape, parts, rejected):
        if len(parts) < 2:
            rejected('no_boundary_inside')
            return None
        components = sorted(_polygons(shape), key=lambda piece: (-piece.area, piece.bounds))
        if len(components) > _MAX_SPLIT_COMPONENTS:
            budget['limited'] = True
            rejected('component_search_limit')
            return None
        pieces_by_owner = [parts] if len(components) == 1 else [overlaps(piece) for piece in components]
        best, transitions, exhausted = None, False, False
        for i, (core, core_parts) in enumerate(zip(components, pieces_by_owner, strict=True)):
            if len(core_parts) < 2:
                continue
            transitions = True
            axes = _transition_axes(core_parts)
            if not axes:
                rejected('no_straight_transition')
                continue
            # Only the finite, actual crossing of this component defines the
            # cut. Never slice detached floor by extending the line past it.
            detached = [(piece, parts) for j, (piece, parts) in enumerate(
                zip(components, pieces_by_owner, strict=True)) if i != j]
            for axis in axes:
                if not budget['cuts']:
                    budget['limited'] = True
                    rejected('search_limit')
                    exhausted = True
                    break
                budget['cuts'] -= 1
                try:
                    result, reason, cell = _split_on_transition(core, core_parts, axis, fp.frame, budget)
                    if result is None:
                        rejected(reason, cell)
                        continue
                    pieces, groups, seam, rounded, _ = result
                    if rounded:
                        rejected('rounding_moves_boundary')
                        continue
                    stroke = _finite_line(seam, fp.frame)
                    if not _finite_exact(core, pieces, stroke):
                        rejected('finite_line_does_not_split')
                        continue
                    projected, kept, reasons = account_for_detached(stroke, groups, pieces, detached)
                    unresolved = sum(reasons.values())
                    if not unresolved and not _same(shape, union_all(projected, grid_size=GRID)):
                        rejected('geometry_check_failed')
                        continue
                except GEOSException:
                    rejected('geometry_check_failed')
                    continue
                # A connected-floor-only preview is useful, but no Space is
                # claimed complete while any detached ownership is unresolved.
                completed = [] if unresolved else [side[0] for side, piece in zip(groups, projected, strict=True)
                                                   if len(side) == 1 and _same(piece, target[side[0]])]
                current = _Divide(seam, groups, completed, core.area, kept, unresolved)
                if best is None or current.rank > best[0].rank:
                    best = current, reasons
                if len(completed) == 2:
                    return current
            if exhausted:
                break
        if not transitions:
            rejected('no_divider_within_component')
        if best:
            result, reasons = best
            for reason, count in reasons.items():
                for _ in range(count):
                    rejected(reason)
            return result
        return None

    owners = {seg: overlaps(shape) for seg, shape in native.items()}
    protected = {seg for seg, parts in owners.items()
                 if len(parts) == 1 and _same(native[seg], target[next(iter(parts))])}
    for seg, shape in native.items():
        if seg not in protected:
            found = find_split(shape, owners[seg], lambda reason, cell=None: record(seg, reason, cell))
            if found:
                candidates.append((not found.detached_unresolved, len(found.completed), 1, found.checked_area,
                    {'kind': 'split', 'segments': [seg], 'groups': [[names[k] for k in side] for side in found.groups],
                     'completed': [names[k] for k in found.completed], 'lines': _preview_lines(found.seam),
                     'detached_kept': found.detached_kept, 'detached_unresolved': found.detached_unresolved,
                     'checked_percent': round(100 * found.checked_area / shape.area, 1)}))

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
        candidates.append((True, len(completed), 0 if len(parts) == 1 else -1, 0, {'kind': 'merge', 'segments': [a, b],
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
    first = max(candidates, key=lambda item: item[:4])[4] if candidates else None
    return {'segments': rows, 'candidate': first, 'limited': budget['limited']}

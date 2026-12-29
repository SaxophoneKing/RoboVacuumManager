"""Independent first-edit diagnostics for the current native partition (no I/O)."""
from collections import Counter
from dataclasses import dataclass
from itertools import combinations

from shapely import difference, intersection, union_all
from shapely.errors import ShapelyError
from shapely.geometry import LineString
from shapely.strtree import STRtree

from .native_boundary_plan import (
    MAX_GRID_CHECKS, MAX_MERGE_TRIALS, MAX_TRIALS,
    _preview_lines, _same,
)
from .native_finite_cut import (
    _covers_core_once, _crossed_floor, _same_floor, assess_joined_stroke, assess_stroke,
    finite_strokes, start_stroke_trace,
)
from .room_coverage import _join, _polygons
from .space_plan import GRID

_MAX_SPLIT_COMPONENTS = 512
_MAX_PREVIEWS_PER_SEGMENT = 6
_MAX_JOINED_PREVIEWS = 3


@dataclass
class _Divide:
    seam: LineString
    groups: list[list[str]]
    completed: list[str]
    checked_area: float
    detached_kept: int = 0
    detached_unresolved: int = 0
    trace: dict | None = None

    @property
    def rank(self):
        return not self.detached_unresolved, self.trace.get('verification') != 'grid', len(self.completed), self.checked_area


def first_edit_review(target, native, fp, names):
    """Find an exact or grid-verified preview on real IDs, even in a partial plan.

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
    attempts = {seg: [] for seg in native}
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

    def account_for_detached(stroke, groups, connected_sides, detached, published_stroke=None):
        """Model whole pieces by published ownership, never by the infinite cut line."""
        sides = [set(side) for side in groups]
        kept = [[], []]
        reasons = Counter()
        for piece, parts in detached:
            # A finite command may touch another piece, e.g. an island inside a
            # hole. Never claim this piece was left intact in the model.
            if _crossed_floor(piece, stroke).length > GRID or (
                    published_stroke is not None and _crossed_floor(piece, published_stroke).length > GRID):
                reasons['stroke_touches_detached'] += 1
                continue
            if published_stroke is not None and len(parts) != 1:
                reasons['detached_owner_unresolved'] += 1
                continue
            matches = [i for i, side in enumerate(sides) if parts and set(parts) <= side]
            if len(matches) != 1 or not _same(piece, union_all(list(parts.values()), grid_size=GRID)):
                reasons['detached_owner_unresolved'] += 1
                continue
            kept[matches[0]].append(piece)
        projected = [union_all([core, *carry], grid_size=GRID)
                     for core, carry in zip(connected_sides, kept, strict=True)]
        return projected, sum(map(len, kept)), reasons

    def project_split(shape, pieces, groups, rounded, detached, checked_area, trace, rejected, *, published_stroke=None):
        operation = 'detached_projection'
        try:
            grid = trace.get('verification') == 'grid'
            projected, kept, reasons = account_for_detached(rounded, groups, pieces, detached,
                                                            published_stroke if grid else None)
            unresolved = sum(reasons.values())
            if grid and unresolved:
                trace.update(reason='grid_detached_unresolved', detached_unresolved=unresolved)
                rejected(trace['reason'])
                return None
            operation = 'projected_coverage'
            if not unresolved and not (_covers_core_once(shape, projected) if grid else
                                       _same_floor(shape, union_all(projected, grid_size=GRID))):
                trace.update(reason='incomplete_target', error_step=operation)
                rejected('incomplete_target')
                return None
            operation = 'whole_space_comparison'
            completed = [] if unresolved or grid else [side[0] for side, piece in zip(groups, projected, strict=True)
                                               if len(side) == 1 and _same_floor(piece, target[side[0]])]
        except ShapelyError:
            trace.update(reason='geometry_check_failed', error_step=operation)
            rejected('geometry_check_failed')
            return None
        if grid:
            trace.update(grid_preview_verified=True, detached_kept=kept)
        return _Divide(rounded, groups, completed, checked_area, kept, unresolved, trace), reasons

    def find_split(shape, parts, rejected, traced=lambda _: None, *, allow_grid_preview=False):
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
        outside = None
        # Try a joined line across components only for the same pair of
        # published Spaces. Each crossed component has to pass independently.
        if len(components) > 1 and len(parts) == 2:
            try:
                bridges = list(finite_strokes(parts, bridges_only=True))
            except ShapelyError:
                bridges = []
                rejected('seam_extraction_failed')
            for bridge, _ in bridges:
                if not budget['cuts']:
                    budget['limited'] = True
                    rejected('search_limit')
                    exhausted = True
                    break
                budget['cuts'] -= 1
                trace = start_stroke_trace(bridge)
                trace['joined'] = True
                try:
                    if outside is None:
                        outside = difference(fp.shape, shape, grid_size=GRID)
                    result = assess_joined_stroke(components, pieces_by_owner, sorted(parts), bridge, fp.frame,
                                                  budget, trace, outside=outside, allow_grid_preview=allow_grid_preview)
                except ShapelyError:
                    trace.update(reason='geometry_check_failed', error_step='joined_components')
                    result = None
                if trace['reason'] == 'joined_not_multiple_components':
                    continue  # Local stroke search handles a bridge through one component.
                traced(trace)
                transitions = True
                if result is None:
                    rejected(trace['reason'], trace['cell'])
                    continue
                pieces, groups, rounded, checked = result
                detached = [(piece, owners) for k, (piece, owners) in enumerate(zip(components, pieces_by_owner, strict=True))
                            if k not in checked]
                projected = project_split(shape, pieces, groups, rounded, detached,
                                          sum(components[k].area for k in checked), trace, rejected, published_stroke=bridge)
                if projected and (best is None or projected[0].rank > best[0].rank):
                    best = projected
                if projected and len(projected[0].completed) == 2:
                    return projected[0]
        for i, (core, core_parts) in enumerate(zip(components, pieces_by_owner, strict=True)):
            if len(core_parts) < 2:
                continue
            transitions = True
            try:
                strokes = list(finite_strokes(core_parts))
            except ShapelyError:
                rejected('seam_extraction_failed')
                continue
            if not strokes:
                rejected('no_straight_transition')
                continue
            # Only the finite, actual crossing of this component defines the
            # cut. Never slice detached floor by extending the line past it.
            detached = [(piece, parts) for j, (piece, parts) in enumerate(
                zip(components, pieces_by_owner, strict=True)) if i != j]
            for stroke, joined in strokes:
                if not budget['cuts']:
                    budget['limited'] = True
                    rejected('search_limit')
                    exhausted = True
                    break
                budget['cuts'] -= 1
                trace = start_stroke_trace(stroke)
                trace['joined'] = joined
                traced(trace)
                result, _ = assess_stroke(core, core_parts, stroke, fp.frame, budget, trace=trace,
                                          allow_grid_preview=allow_grid_preview)
                grid = trace.get('grid_comparison')
                if result is not None or grid and grid['status'] == 'equivalent':
                    # A grid-equivalent result may not be described as such if
                    # rounding moved the stroke into another native segment.
                    rounded = result[2] if result else LineString([(p['x'],p['y']) for p in trace['endpoints']])
                    try:
                        if outside is None:
                            outside = difference(fp.shape, shape, grid_size=GRID)
                        if any(_crossed_floor(outside, line).length > GRID for line in (stroke, rounded)):
                            trace['reason'] = 'joined_crosses_outside_segment' if joined else 'stroke_crosses_outside_segment'
                            if grid:
                                grid['status'] = 'outside_scope'
                            rejected(trace['reason'])
                            continue
                    except ShapelyError:
                        trace.update(reason='geometry_check_failed', error_step='scope_boundary')
                        if grid:
                            grid.update(status='unavailable', reason='scope_boundary')
                        rejected(trace['reason'])
                        continue
                if result is None:
                    rejected(trace['reason'], trace['cell'])
                    continue
                pieces, groups, rounded = result
                projected = project_split(shape, pieces, groups, rounded, detached, core.area, trace, rejected,
                                          published_stroke=stroke)
                if projected and (best is None or projected[0].rank > best[0].rank):
                    best = projected
                if projected and len(projected[0].completed) == 2:
                    return projected[0]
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
    def retain_trace(seg, trace):
        joined = bool(trace.get('joined'))
        limit = _MAX_JOINED_PREVIEWS if joined else _MAX_PREVIEWS_PER_SEGMENT
        if sum(bool(t.get('joined')) == joined for t in attempts[seg]) < limit:
            attempts[seg].append(trace)

    for seg, shape in native.items():
        if seg not in protected:
            found = find_split(shape, owners[seg], lambda reason, cell=None: record(seg, reason, cell),
                               lambda trace: retain_trace(seg, trace), allow_grid_preview=True)
            if found:
                if found.trace.get('grid_preview_verified') and all(t is not found.trace for t in attempts[seg]):
                    attempts[seg].append(found.trace)  # Keep one verified result beyond the rejection sample cap.
                candidates.append((not found.detached_unresolved, found.trace.get('verification') != 'grid',
                    len(found.completed), 1, found.checked_area,
                    {'kind': 'split', 'segments': [seg], 'groups': [[names[k] for k in side] for side in found.groups],
                     'completed': [names[k] for k in found.completed], 'lines': _preview_lines(found.seam),
                     'detached_kept': found.detached_kept, 'detached_unresolved': found.detached_unresolved,
                     'checked_percent': round(100 * found.checked_area / shape.area, 1), 'trace': found.trace,
                     'verification': found.trace.get('verification', 'exact')}))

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
        candidates.append((True, True, len(completed), 0 if len(parts) == 1 else -1, 0, {'kind': 'merge', 'segments': [a, b],
            'groups': [[names[k] for k in parts]], 'completed': [names[k] for k in completed],
            'lines': _preview_lines(seam), 'needs_followup_split': len(parts) > 1}))

    for seg in native.keys() - protected - adjacent:
        if len(owners[seg]) < 2 and joins:
            record(seg, 'no_adjacent_unmatched')

    def display_trace(trace):
        output = {key: value for key, value in trace.items() if key != 'published_groups'}
        if 'published_groups' in trace:
            output['published_space_groups'] = [[names[k] for k in side] for side in trace['published_groups']]
        if (owner_diff := trace.get('ownership_difference')) and 'patches' in owner_diff:
            output['ownership_difference'] = {**owner_diff, 'patches': [
                {**{key:value for key,value in patch.items() if key not in ('published_keys','proposed_keys')},
                 'published': [names[k] for k in patch['published_keys']],
                 'proposed': [names[k] for k in patch['proposed_keys']]} for patch in owner_diff['patches']]}
        return output

    def row(seg, shape, parts):
        reasons = [{'reason': r, 'count': n, 'cell': cells[seg].get(r)} for r, n in checks[seg].most_common()]
        return {'segment': seg, 'protected': seg in protected, 'components': sum(1 for _ in _polygons(shape)),
                'overlaps': [{'name': names[k], 'segment_percent': round(100 * parts[k].area / shape.area, 2),
                              'space_percent': round(100 * parts[k].area / target[k].area, 2)}
                             for k in sorted(parts, key=lambda k: (-parts[k].area, names[k].casefold(), k))],
                'checks': reasons, 'attempts': [display_trace(t) for t in attempts.get(seg, [])]}

    rows = [row(seg, shape, owners[seg]) for seg, shape in native.items()]
    unlabeled = _join(list(_polygons(difference(fp.shape, union_all(list(native.values()), grid_size=GRID), grid_size=GRID))))
    if unlabeled.area:
        checks[None], cells[None] = Counter({'unsegmented': 1}), {}
        rows.append(row(None, unlabeled, overlaps(unlabeled)))
    first = max(candidates, key=lambda item: item[:5])[5] if candidates else None
    if first and 'trace' in first:
        first['trace'] = display_trace(first['trace'])
    return {'segments': rows, 'candidate': first, 'limited': budget['limited']}

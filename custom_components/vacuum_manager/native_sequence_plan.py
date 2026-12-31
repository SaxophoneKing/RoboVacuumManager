"""Preview a divide-first native room sequence against a saved target partition.

This is a bounded geometry model, not a firmware capability check. Plan-local
fragment references are never usable native IDs, even when a merge has a primary.
"""
from collections import Counter
from dataclasses import dataclass
from itertools import chain, zip_longest
from math import ceil, floor as floor_index, hypot

import numpy as np

from shapely import contains_xy, difference, get_num_coordinates, intersection, intersects_xy, union_all
from shapely.errors import ShapelyError
from shapely.geometry import LineString
from shapely.ops import linemerge
from shapely.strtree import STRtree

from .native_boundary_plan import MAX_GRID_PER_CUT, MAX_STEPS, _lines, _preview_lines
from .native_finite_cut import (
    _covers_core_once, _crossed_floor, _robot_endpoints_mm, _rounded_stroke, _same_floor, assess_joined_stroke, assess_stroke,
    finite_strokes, nearby_endpoint_pairs, start_stroke_trace,
)
from .native_sequence_diagnostics import (
    MAX_POINTS, MAX_SAMPLES, MAX_SAMPLES_PER_BLOCKER, grid_evidence, largest_overlap, rejection_samples,
)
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
_MAX_ALTERNATIVES = 12
_MAX_MARKS_PER_KIND = 12
_MAX_CONDITIONAL_CASES = 3
_MAX_CONDITIONAL_PLACEMENTS = 4
_MAX_CONDITIONAL_CUTS = 32
_MAX_CONDITIONAL_GRID = 120_000
_MAX_CONDITIONAL_FOLLOWUPS = 4
_MAX_ROUNDING_REVIEWS = 2
_MAX_ROUNDING_PAIRS = 12
_MAX_ROUNDING_GRID = 120_000
_ROUNDING_REASONS = ('rounding_moves_boundary', 'rounding_changes_cut')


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
    checked_components: int = 1
    focus_room: int | None = None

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
    labels = np.full(len(x), -1, dtype=np.int32)
    counts = {}
    for key, part in owners.items():
        mask = contains_xy(part, x, y)
        labels[mask] = key
        hits += mask
        counts[key] = int(mask.sum())
    uncertain = (hits != 1) | ~contains_xy(shape, x, y)
    labels[uncertain] = -1
    certain = Counter(map(int, labels[~uncertain]))
    ranked = certain.most_common(2)
    dominant = ranked[0][0] if ranked and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]) else None
    minority = ~uncertain & (labels != dominant) if dominant is not None else ~uncertain
    pitch = frame[4]
    marks = []
    for kind, mask in (('minority', minority), ('ambiguous', uncertain)):
        for n in np.flatnonzero(mask)[:_MAX_MARKS_PER_KIND]:
            mark = {'x': float(x[n] - pitch/2), 'y': float(y[n] - pitch/2), 'kind': kind}
            if kind == 'minority':
                mark['room'] = int(labels[n])+1
            marks.append(mark)
    return {'total': len(x), 'ambiguous': int(uncertain.sum()), 'counts': counts, 'marks': marks,
            'cell_size': pitch, 'mark_count': int(minority.sum() + uncertain.sum())}


def _seam_chords(owners, focus=None):
    """Propose finite endpoint chords; a chord is not evidence of a straight boundary."""
    keys = list(owners)
    lines = []
    for i, key in enumerate(keys):
        for other in keys[i+1:]:
            if focus is not None and focus not in (key, other):
                continue
            spans = list(_lines(_edge(owners[key], owners[other])))
            if len(spans) > 1:
                spans = list(_lines(linemerge(spans)))
            for line in spans:
                a, b = line.coords[0], line.coords[-1]
                if a != b:
                    lines.append(LineString(sorted((a, b))))
    return sorted(lines, key=lambda line: (-line.length, tuple(line.coords)))[:_MAX_ALTERNATIVES]


def _join_along(stroke, first, second):
    """Extend a trial axis only far enough to cover the two intended components."""
    (x, y), (u, v) = stroke.coords
    length = hypot(u-x, v-y)
    dx, dy = (u-x)/length, (v-y)/length

    def along(px, py):
        return (px-x)*dx+(py-y)*dy

    def point(t):
        return x+t*dx, y+t*dy

    limits = [along(px, py) for shape in (first, second)
              for px in shape.bounds[::2] for py in shape.bounds[1::2]]
    probe = LineString([point(min(limits)-1), point(max(limits)+1)])
    pieces = [list(_lines(_crossed_floor(shape, probe))) for shape in (first, second)]
    if not all(pieces):
        return None
    values = [along(px, py) for spans in pieces for line in spans for px, py in line.coords]
    return LineString(sorted([point(min(values)), point(max(values))]))


def _attempt_split(fragment, lookup, floor, frame, budget, *, first_only=False, detached_review=None,
                   followup_samples=None, endpoint_probe=None):
    """Verify local cuts and a bounded set of alternatives on the full native input."""
    if not budget['cuts'] or len(fragment.parts) > _MAX_ROOMS_PER_DIVIDE:
        budget['limited'] = True
        return [], [{'reason': 'search_limit', 'count': 1}], []
    rejected, cells, samples, alternatives, candidates, centre_cache = Counter(), {}, [], [], {}, {}
    shape = fragment.shape
    components = sorted(_polygons(shape), key=lambda s: (-s.area, s.bounds))
    if len(components) > _MAX_COMPONENTS:
        budget['limited'] = True
        return [], [{'reason': 'component_search_limit', 'count': 1}], []
    local = [lookup(part) for part in components] if len(components) > 1 else [fragment.parts]
    outside = difference(floor, shape, grid_size=GRID)
    focus_requests, joined_requests = set(), {}
    review_row, review_inputs = None, None
    inventory_cache = {}

    def reject(reason, component, component_owners, stroke=None, trace=None, **detail):
        nonlocal review_row
        rejected[reason] += 1
        if trace and trace.get('cell'):
            cells.setdefault(reason, trace['cell'])
        evidence = alternatives if detail.get('alternative') else samples
        cap = min(2, MAX_SAMPLES_PER_BLOCKER//2) if evidence is alternatives else MAX_SAMPLES_PER_BLOCKER
        is_review = detail.pop('review_candidate', False)
        if followup_samples is not None:
            # Keep one representative per reason even if normal sample slots
            # filled up on earlier failures. Prefer a sample with split sides.
            previous = followup_samples.get(reason)
            if previous is None or (detail.get('side_detail') and not previous.get('side_detail')):
                followup_samples[reason] = {
                    'reason': reason, 'component': component, 'rooms': sorted(k+1 for k in component_owners),
                    'component_shape': components[component-1],
                    **({'stroke': stroke, 'trace': trace} if stroke is not None else {}), **detail,
                }
        if followup_samples is None and not first_only and (is_review or len(evidence) < cap):
            row = {'reason': reason, 'component': component, 'rooms': sorted(k+1 for k in component_owners),
                   **({'stroke': stroke, 'trace': trace} if stroke is not None else {}), **detail}
            if is_review:
                review_row = row
            else:
                evidence.append(row)

    def trials():
        if endpoint_probe is not None:
            focus = endpoint_probe.get('focus')
            yield endpoint_probe['component']-1, endpoint_probe['stroke'], 'local' if focus is None else 'focus', focus, None
            return
        local_left = _MAX_TRIALS_PER_FRAGMENT
        for i, (core, owners) in enumerate(zip(components, local, strict=True)):
            if len(owners) < 2:
                continue
            strokes = iter(finite_strokes(owners))
            first = next(strokes, None)
            if first is None:
                reject('no_straight_transition', i+1, owners, component_shape=core)
                continue
            for stroke, _ in chain((first,), strokes):
                if not local_left:
                    budget['limited'] = True
                    rejected['search_limit'] += 1
                    break
                local_left -= 1
                yield i, stroke, 'local', None, None

        if not _MAX_ALTERNATIVES:
            return

        def focus_trials():
            for i, focus in sorted(focus_requests, key=lambda item: (local[item[0]][item[1]].area, item)):
                used = set()
                pairs = ({focus: local[i][focus], key: part} for key, part in local[i].items() if key != focus)
                straight = (line for pair in pairs for line, _ in finite_strokes(pair))
                for stroke in chain(_seam_chords(local[i], focus), straight):
                    key = tuple(stroke.coords)
                    if key not in used:
                        used.add(key)
                        yield i, stroke, 'focus', focus, None

        def joined_trials():
            used = set()
            for (i, j), seeds in joined_requests.items():
                spans_both = False
                for seed in chain(seeds, _seam_chords(local[j])):
                    stroke = _join_along(seed, components[i], components[j])
                    if stroke is None:
                        continue
                    spans_both = True
                    key = tuple(round(float(t), 6) for point in stroke.coords for t in point)
                    if key not in used:
                        used.add(key)
                        yield i, stroke, 'joined', None, j
                if not spans_both:
                    reject('no_joined_stroke', i+1, local[i], alternative='joined', target_component=j+1)

        for n, pair in enumerate(zip_longest(focus_trials(), joined_trials())):
            if n == _MAX_ALTERNATIVES//2:
                budget['limited'] = True
                rejected['search_limit'] += 1
                break
            yield from (trial for trial in pair if trial is not None)

    for i, stroke, kind, focus, target in trials():
        if not budget['cuts']:
            budget['limited'] = True
            rejected['search_limit'] += 1
            break
        budget['cuts'] -= 1
        core, owners = components[i], local[i]
        has_sample_space = (len(samples) < MAX_SAMPLES_PER_BLOCKER if kind == 'local'
                            else len(alternatives) < min(2, MAX_SAMPLES_PER_BLOCKER//2))
        detail = {} if followup_samples is not None or (not first_only and has_sample_space) else None
        checked = [i]
        checked_owners = owners
        if kind == 'joined':
            trace = start_stroke_trace(stroke)
            outcome = assess_joined_stroke(components, local, tuple(owners), stroke, frame, budget, trace,
                                           outside=outside, allow_grid_preview=True,
                                           rejected_sides=detail if followup_samples is not None else None)
            if outcome is not None:
                pieces, groups, rounded, checked = outcome
                checked_owners = {k: _union(local[j][k] for j in checked) for k in owners}
                outcome = pieces, groups, rounded
        else:
            outcome, trace = assess_stroke(core, owners, stroke, frame, budget, allow_grid_preview=True,
                                           rejected_sides=detail, probe_endpoints=(endpoint_probe['endpoints_mm']
                                               if endpoint_probe is not None else None))
        if endpoint_probe is not None:
            endpoint_probe['grid_evidence'] = grid_evidence(trace)
            if outcome is not None:
                endpoint_probe['component_match'] = 'grid_only' if trace.get('verification') == 'grid' else 'exact'

        def fail(reason, *, component_index=i, **evidence):
            if endpoint_probe is not None and (piece := evidence.get('detached')) is not None:
                endpoint_probe['blocking_component'] = piece[4]
            reject(reason, component_index+1, local[component_index], stroke, trace, **evidence,
                   **({'alternative': kind, 'focus_room': focus+1 if focus is not None else None,
                       'target_component': target+1 if target is not None else None} if kind != 'local' else {}))
        if outcome is None:
            if any(trace.get(key, {}).get('reason') == 'grid_limit'
                   for key in ('published_grid_comparison', 'grid_comparison')):
                budget['limited'] = True
            extra = {}
            if trace['reason'] == 'joined_crosses_outside_segment':
                rounded = _rounded_stroke(stroke, frame)
                extra['crossing'] = (outside, stroke if _crossed_floor(outside, stroke).length > GRID else rounded)
            # A joined stroke can fail on a different component from the
            # one that supplied its axis. Bind evidence to the actual check.
            failed_at = detail.pop('component_index', i) if detail is not None else i
            fail(trace['reason'], component_index=failed_at, side_detail=detail, owners=local[failed_at], **extra)
            continue
        pieces, groups, rounded = outcome
        groups = [list(group) for group in groups]
        checked = set(checked)
        if kind == 'joined' and (i not in checked or target not in checked):
            fail('joined_not_multiple_components')
            continue
        remainder = None
        if focus is not None:
            if [focus] not in groups:
                fail('focus_room_not_separated')
                continue
            remainder = 1-groups.index([focus])
        lines = (stroke, rounded)
        crossing = next((line for line in lines if _crossed_floor(outside, line).length > GRID), None)
        if crossing is not None:
            fail('stroke_crosses_outside_segment', crossing=(outside, crossing))
            continue
        carry = [{}, {}]
        grid_detached = []
        unlinked = []
        other_unresolved = []
        for j, shape_part in enumerate(components):
            if j in checked:
                continue
            keys = local[j]
            crossing = next((line for line in lines if _crossed_floor(shape_part, line).length > GRID), None)
            if crossing is not None:
                fail('stroke_touches_detached', crossing=(shape_part, crossing),
                       detached=('stroke_crosses_piece', shape_part, keys, groups, j+1, None))
                break
            covered = bool(keys) and _same_floor(shape_part, _union(keys.values()))
            possible = [k for k, group in enumerate(groups) if covered and set(keys) <= set(group)]
            # An anchored remainder can keep an untouched component whole when
            # it shares an already checked remainder owner and contains no floor
            # of the isolated room. Never attach an unlinked piece by proximity.
            link = set(keys).intersection(groups[remainder]) if remainder is not None else set()
            centres = None
            if not possible and keys and len(keys) <= _MAX_ROOMS_PER_DIVIDE:
                if j in centre_cache:
                    centres = centre_cache[j]
                elif unlinked or other_unresolved:
                    # Extra evidence for an already-blocked stroke must not
                    # spend the ordinary pass's floor-cell budget.
                    if j not in inventory_cache:
                        inventory_cache[j] = _detached_centres(shape_part, keys, frame, detached_review)
                    centres = inventory_cache[j]
                else:
                    centres = centre_cache[j] = _detached_centres(shape_part, keys, frame, budget)
                if (focus is not None and covered and focus not in keys and centres and not centres['ambiguous']
                        and any(centres['counts'][k] > 0 for k in link)):
                    possible = [remainder]
                # Only project a mixed island whole if it belongs to a single
                # terminal room on the native cell grid. Never use a majority,
                # move it across a centre tie, or drop an absent target.
                if (focus is None and covered and set(keys) <= set(groups[0] + groups[1])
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
                can_inventory = kind == 'focus' and detached_review is not None and (
                    review_row is None or review_inputs is None)
                if (can_inventory and covered and len(keys) == 1 and centres and centres['total']
                        and not centres['ambiguous']):
                    owner = next(iter(keys))
                    if owner not in groups[0]+groups[1] and centres['counts'][owner] == centres['total']:
                        # No stroke crossed this component. Keep the whole separate
                        # shape and its saved owner, without choosing a native side.
                        unlinked.append((j+1, shape_part, owner, centres['total']))
                        continue
                if can_inventory:
                    other_unresolved.append((None, shape_part, keys, [group.copy() for group in groups], j+1, centres))
                    continue
                if kind == 'local' and covered and centres and not centres['ambiguous']:
                    largest = largest_overlap(keys)
                    assigned = set(groups[0] + groups[1])
                    if (largest is not None and largest not in assigned and centres['counts'][largest]
                            and any(centres['counts'][k] > 0 for k in set(keys).intersection(assigned))):
                        focus_requests.add((j, largest))
                    if len(keys) == 2 and set(keys) == set(owners) and all(centres['counts'].values()):
                        joined_requests.setdefault((i, j), []).append(stroke)
                fail('detached_owner_unresolved', detached=(None, shape_part, keys, groups, j+1, centres))
                break
            side = carry[possible[0]]
            for key, part in keys.items():
                side.setdefault(key, []).append(part)
        else:
            if other_unresolved:
                if unlinked and review_row is None:
                    fail('additional_detached_uncertainty', detached=other_unresolved[0],
                         detached_inventory=unlinked, blocked_components=[part[4] for part in other_unresolved],
                         review_candidate=True)
                else:
                    fail('detached_owner_unresolved', detached=other_unresolved[0])
                continue
            if remainder is not None:
                groups[remainder] = sorted(set(groups[remainder]).union(carry[remainder]))
            if unlinked:
                detached_floor = _union(piece[1] for piece in unlinked)
                owners_by_side = []
                for side, group in enumerate(groups):
                    mapping = {k: _union(geoms) for k, geoms in carry[side].items()}
                    for k in group:
                        if k in checked_owners:
                            mapping[k] = _union([checked_owners[k], *carry[side].get(k, [])])
                    owners_by_side.append(mapping)
                actual = [_union([piece, *(p for parts in carried.values() for p in parts)])
                          for piece, carried in zip(pieces, carry, strict=True)]

                def preserves_floor(whole):
                    together = _union(whole)
                    return (_covers_core_once(together, whole)
                            and _covers_core_once(shape, [together, detached_floor]))

                if (set(groups[0]).intersection(groups[1])
                        or set(groups[0]+groups[1]).union(piece[2] for piece in unlinked) != set(fragment.parts)
                        or not preserves_floor(actual)
                        or not preserves_floor([_union(parts.values()) for parts in owners_by_side])):
                    fail('incomplete_target')
                    continue
                review_inputs = (owners_by_side, unlinked, trace.get('verification') == 'grid')
                fail('detached_owner_unresolved', detached_inventory=unlinked, review_candidate=True)
                continue
            if set(groups[0]).intersection(groups[1]) or set(groups[0] + groups[1]) != set(fragment.parts):
                fail('crosses_area')
                continue
            # Mixed children retain their saved target partition. In the
            # conditional island case the whole island goes to a terminal
            # child; the final polygon check still uses the original target.
            projected = [{k: fragment.parts[k] for k in group} for group in groups]
            if grid_detached:
                projected = [{k: _union([checked_owners[k], *carry[side].get(k, [])]) for k in group}
                             for side, group in enumerate(groups)]
            child_shapes = [_union(parts.values()) for parts in projected]
            actual = [_union([piece, *(p for parts in islands.values() for p in parts)])
                      for piece, islands in zip(pieces, carry, strict=True)]
            if not _covers_core_once(shape, child_shapes) or not _covers_core_once(shape, actual):
                fail('incomplete_target')
                continue
            xy = None if first_only else _centre_grid(shape, frame, budget)
            impact = min(int(contains_xy(piece, *xy).sum()) for piece in actual) if xy is not None else None
            result = _Divide(tuple(_Fragment(part, mapping) for part, mapping in zip(child_shapes, projected, strict=True)),
                             groups, rounded, bool(grid_detached or trace.get('verification') == 'grid'),
                             len(components)-len(checked), trace['side_piece_counts'], impact, grid_detached, len(checked), focus)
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
    if not candidates and review_row is not None and MAX_SAMPLES_PER_BLOCKER:
        total = str(1 << len(review_row['detached_inventory']))
        if review_inputs is None:
            review = {'outcomes': [], 'total_placements': total, 'not_evaluated': total,
                      'blocked_components': review_row.pop('blocked_components')}
        elif detached_review['remaining'] > 0:
            detached_review['remaining'] -= 1
            review = _review_detached_outputs(*review_inputs, lookup, floor, frame)
        else:
            review = {'outcomes': [], 'total_placements': total, 'not_evaluated': total, 'scope_limit': True}
        review_row['conditional_detached'] = review
        # Prefer this evidence over generic rejects if the display cap is reached.
        alternatives = alternatives[:MAX_SAMPLES_PER_BLOCKER-1]
        samples = [review_row] + samples[:MAX_SAMPLES_PER_BLOCKER-1-len(alternatives)] + alternatives
    else:
        samples = samples[:MAX_SAMPLES_PER_BLOCKER-len(alternatives)] + alternatives
    checks = [{'reason': reason, 'count': n, **({'cell': cells[reason]} if reason in cells else {})}
              for reason, n in rejected.most_common()]
    return (sorted(candidates.values(), key=lambda trial: trial.priority),
            checks or [{'reason': 'no_divider_within_component', 'count': 1}], samples)


def _review_detached_outputs(parts, pieces, grid_only, lookup, floor, frame):
    """Keep each island intact and test assignments independently, with a hard bound."""
    outcomes = []
    total = 1 << len(pieces)
    limit = min(total, _MAX_CONDITIONAL_PLACEMENTS)
    # When capped, include opposite placements (including the two all-on-one-
    # side cases) rather than silently fixing the earliest pieces to one side.
    low, high = (limit+1)//2, limit//2
    placements = chain(range(low), range(total-high, total))
    for placement in placements:
        budget = {'cuts': _MAX_CONDITIONAL_CUTS, 'grid': _MAX_CONDITIONAL_GRID,
                  'cell_grid': _MAX_CONDITIONAL_GRID, 'limited': False}
        children = [mapping.copy() for mapping in parts]
        by_output = [[], []]
        for i, (number, island, owner, _) in enumerate(pieces):
            side = (placement >> (len(pieces)-1-i)) & 1
            by_output[side].append(number)
            mapping = children[side]
            # There may already be floor for that saved room on either side.
            mapping[owner] = _union([mapping[owner], island]) if owner in mapping else island
        mixed = [(i, _Fragment(_union(p.values()), p), 0) for i, p in enumerate(children, 1) if len(p) > 1]
        failure, best_evidence = {}, None

        def record(reason, fragment, initial_output, prior_divides, rejected=None):
            nonlocal failure, best_evidence
            summary = {'blocked_rooms': sorted(k+1 for k in fragment.parts), 'reason': reason}
            if not failure:
                failure = summary
            if not rejected:
                return

            def rank(row):
                return (row['reason'] == 'crosses_area' and bool((row.get('side_detail') or {}).get('sides')),
                        'stroke' in row, row['reason'] == reason)

            # Prefer a real attempted stroke to a component with no
            # candidate. Report one explored dead end, not all possible cuts.
            sample = max(rejected.values(), key=rank)
            priority = rank(sample)
            if best_evidence is None or priority > best_evidence:
                best_evidence = priority
                failure = dict(summary, followup=dict(sample, initial_output=initial_output,
                                                      prior_divides=prior_divides))

        def search(work, depth):
            if not work:
                return []
            (initial_output, fragment, prior_divides), *pending = work
            if depth == 0:
                budget['limited'] = True
                record('search_limit', fragment, initial_output, prior_divides)
                return None
            # Do not recurse into hypothetical placements inside a hypothetical
            # branch, or repurpose a detached island via cell-only reassignment.
            rejected = {}
            options, reasons, _ = _attempt_split(fragment, lookup, floor, frame, budget,
                                                 followup_samples=rejected)
            usable = [trial for trial in options if not trial.grid_detached]
            if not usable:
                reason = 'detached_grid_outline_mismatch' if options else reasons[0]['reason']
                record(reason, fragment, initial_output, prior_divides, None if options else rejected)
                return None
            for trial in usable:
                path = search([(initial_output, child, prior_divides+1) for child in trial.children
                               if len(child.parts) > 1] + pending, depth-1)
                if path is not None:
                    return [{'outputs_rooms': [[k+1 for k in group] for group in trial.groups],
                             'endpoints_mm': _robot_endpoints_mm(trial.line, frame), 'grid_only': trial.grid_only}, *path]
            return None

        path = search(mixed, _MAX_CONDITIONAL_FOLLOWUPS)
        outcomes.append({'placement': str(placement+1), 'components_by_output': by_output,
                         'state': 'path_found' if path is not None else 'limited' if budget['limited'] else 'no_path_found',
                         'divides': path if path is not None else [], **(failure if path is None else {})})
    return {'outcomes': outcomes, 'grid_only': grid_only, 'total_placements': str(total),
            'not_evaluated': str(total-limit), 'outputs_rooms': [sorted(k+1 for k in mapping) for mapping in parts]}


def _rounding_review(fragment, sample, lookup, floor, frame):
    """Probe an alternate integer encoding with independent budgets; never return plan steps."""
    stroke, number = sample['stroke'], sample['component']
    core = sorted(_polygons(fragment.shape), key=lambda s: (-s.area, s.bounds))[number-1]
    original = _robot_endpoints_mm(stroke, frame)
    pairs = nearby_endpoint_pairs(core, stroke, frame)
    # At most one plain and two room-first checks per pair. The grid pools
    # below are shared by the entire trial, not reset per encoding.
    budget = {'cuts': 3*_MAX_ROUNDING_PAIRS, 'grid': _MAX_ROUNDING_GRID, 'diagnostic_grid': _MAX_ROUNDING_GRID,
              'cell_grid': _MAX_ROUNDING_GRID, 'limited': False}
    trials, paths = [], {}
    for ends in pairs[:_MAX_ROUNDING_PAIRS]:
        def check(focus=None):
            probe = {'component': number, 'stroke': stroke, 'endpoints_mm': ends, 'focus': focus}
            options, checks, _ = _attempt_split(fragment, lookup, floor, frame, budget, first_only=True,
                                                 endpoint_probe=probe)
            reason = None if options else checks[0]['reason']
            return options, reason, probe

        options, reason, probe = check()
        row = {k: probe[k] for k in ('endpoints_mm','component_match','grid_evidence','blocking_component') if k in probe}
        trials.append(row)
        if not options and reason == 'detached_owner_unresolved' and not budget['limited']:
            # A local two-room cut cannot absorb a third owner by itself.
            # Try only the existing room-first rule: other owners may stay
            # with the remainder if the detached floor has a verified link.
            # Do not hypothesize new placements for unlinked floor here.
            for owner in sample['rooms']:
                other, _, _ = check(owner-1)
                if other:
                    options = other
                    row.pop('blocking_component', None)
                    row['focus_room'] = owner
                    break
                if budget['limited']:
                    break
        if not options:
            row.update(state='limited' if budget['limited'] else 'rejected', reason=reason)
        elif options[0].grid_detached:
            row.update(state='rejected', reason='detached_grid_outline_mismatch')
        else:
            candidate = options[0]
            row.update(state='segment_match', outputs_rooms=[sorted(k+1 for k in group) for group in candidate.groups],
                       grid_only=candidate.grid_only, line=_preview_lines(candidate.line)[0])
            # A different endpoint encoding can yield the same saved-room
            # partition. Check that continuation once, with its own budget.
            key = tuple(tuple(group) for group in row['outputs_rooms'])
            if key not in paths:
                if paths:
                    paths[key] = {'state':'limited', 'reason':'search_limit'}
                else:
                    review = _review_detached_outputs([child.parts for child in candidate.children], [],
                                                       candidate.grid_only, lookup, floor, frame)
                    case = review['outcomes'][0]
                    paths[key] = {k: case[k] for k in ('state','reason','blocked_rooms') if k in case}
                    paths[key]['divide_count'] = len(case['divides'])
                    if case['state'] == 'path_found':
                        paths[key]['grid_only'] = any(d['grid_only'] for d in case['divides'])
            row['continuation'] = paths[key]
        if budget['limited']:
            break
    return {'original_endpoints_mm': original, 'available_pairs': len(pairs), 'max_pairs': _MAX_ROUNDING_PAIRS,
            'limited': budget['limited'], 'trials': trials}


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
    rounding_reviews_left = _MAX_ROUNDING_REVIEWS
    detached_review = {'remaining': _MAX_CONDITIONAL_CASES, 'cell_grid': _MAX_CONDITIONAL_GRID, 'limited': False}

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
            options, reasons, samples = _attempt_split(fragment, lookup, fp.shape, fp.frame, budget,
                                                       detached_review=detached_review)
            if options:
                pending_divides[ref] = _choose_divide(options, lookup, fp.shape, fp.frame, lookahead)
                continue
            block(ref, fragment.shape, fragment.parts, reasons)
            total = sum(r['count'] for r in reasons if r['reason'] not in
                        ('search_limit', 'component_search_limit', 'no_divider_within_component'))
            if total:
                if rounding_reviews_left and ref.startswith('N'):
                    eligible = [sample for sample in samples[:inspection_budget['samples']]
                                if sample['reason'] in _ROUNDING_REASONS and len(sample['rooms']) == 2
                                and 'stroke' in sample and not sample.get('alternative')]
                    if eligible:
                        sample = min(eligible, key=lambda row: _ROUNDING_REASONS.index(row['reason']))
                        rounding_reviews_left -= 1
                        try:
                            sample['rounding_review'] = _rounding_review(fragment, sample, lookup, fp.shape, fp.frame)
                        except ShapelyError:
                            sample['rounding_review'] = {'unavailable': 'geometry_check_failed'}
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
                      'grid_detached': trial.grid_detached, 'checked_components': trial.checked_components,
                      'focus_room': trial.focus_room+1 if trial.focus_room is not None else None})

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

"""Test finite strokes from published native-map transitions; no device operations."""
from collections import defaultdict
from itertools import combinations
from math import ceil, floor

import numpy as np
from shapely import contains_xy, intersection, intersects_xy, union_all
from shapely.geometry import LineString
from shapely.ops import linemerge, split

from .native_boundary_plan import MAX_GRID_PER_CUT, _axis, _lines, _preview_lines, _same
from .space_plan import GRID, to_robot


def finite_strokes(owners):
    """Try real seam spans before joining aligned spans across an obstacle gap."""
    spans_by_axis = defaultdict(list)
    singles = set()
    for a, b in combinations(owners.values(), 2):
        spans = list(_lines(intersection(a.boundary, b.boundary, grid_size=GRID)))
        if not spans:
            continue
        shared = linemerge(spans) if len(spans) > 1 else spans[0]
        for span in _lines(shared):
            axis = _axis(span)
            if axis is None:
                continue  # Don't replace a bent published seam with its chord.
            (x, y), dx, dy = axis
            key = (round(dx, 9), round(dy, 9), round(dx*y-dy*x, 6))
            ends = tuple(sorted([span.coords[0], span.coords[-1]]))
            singles.add(ends)
            spans_by_axis[key].append(ends)
    bridges = set()
    for spans in spans_by_axis.values():
        if len(set(spans)) > 1:
            coords = [p for pair in spans for p in pair]
            # Projection onto the longest span orders near-vertical lines too.
            a, b = max(spans, key=lambda pair: LineString(pair).length)
            dx, dy = b[0] - a[0], b[1] - a[1]
            coords.sort(key=lambda p: (p[0]-a[0])*dx + (p[1]-a[1])*dy)
            pair = tuple(sorted([coords[0], coords[-1]]))
            if pair not in singles:
                bridges.add(pair)
    for group in (singles, bridges):
        for ends in sorted(group, key=lambda pair: (-LineString(pair).length, pair)):
            yield LineString(ends)


def _nudge(stroke):
    """Numerical tolerance at the endpoints only, not extension across the floor."""
    (x, y), (a, b) = stroke.coords
    dx, dy = a - x, b - y
    eps = GRID * 2 / max(abs(dx), abs(dy), GRID)
    return LineString([(x - dx * eps, y - dy * eps), (a + dx * eps, b + dy * eps)])


def _rounded_stroke(stroke, frame):
    left, top, _, height, pitch = frame
    ends = [tuple(round(v) for v in p) for p in to_robot(stroke, frame).coords]
    if ends[0] == ends[1] or any(not 0 <= v <= 65535 for p in ends for v in p):
        return None
    return LineString([((u/50-left)*pitch, (height-1+top-v/50)*pitch) for u,v in ends])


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


def assess_stroke(core, owners, stroke, frame, budget):
    """Return an exact finite divide or diagnostic for the actual tested stage."""
    def diagnostic(line, stage, pieces, reason=None, cell=None):
        crossed = line.intersection(core).difference(core.boundary)
        return {'endpoints': _preview_lines(line)[0], 'crossings': _preview_lines(crossed)[:16],
                'span_count':sum(1 for _ in _lines(crossed)), 'piece_count':len(pieces), 'stage':stage,
                'reason':reason, 'cell':cell}

    desired = list(split(core, _nudge(stroke)).geoms)
    if len(desired) != 2:
        return None, diagnostic(stroke, 'published', desired, 'finite_piece_count')
    groups = [[], []]
    for key, owner in owners.items():
        hits = [i for i, piece in enumerate(desired) if _same(intersection(piece, owner, grid_size=GRID), owner)]
        if len(hits) != 1:
            return None, diagnostic(stroke, 'published', desired, 'crosses_area')
        groups[hits[0]].append(key)
    if not all(groups) or any(not _same(piece, union_all([owners[k] for k in group], grid_size=GRID))
                              for piece, group in zip(desired, groups, strict=True)):
        return None, diagnostic(stroke, 'published', desired, 'incomplete_target')
    rounded = _rounded_stroke(stroke, frame)
    if rounded is None:
        return None, diagnostic(stroke, 'published', desired, 'invalid_coordinates')
    actual = list(split(core, _nudge(rounded)).geoms)
    if len(actual) != 2:
        return None, diagnostic(rounded, 'rounded', actual, 'rounding_changes_cut')
    if not any(_same(desired[i], actual[0]) and _same(desired[1-i], actual[1]) for i in range(2)):
        return None, diagnostic(rounded, 'rounded', actual, 'rounding_moves_boundary')
    reason, cell = _grid_check(core, desired, (stroke, rounded), frame, budget)
    if reason:
        return None, diagnostic(rounded, 'rounded', actual, reason, cell)
    return (desired, groups, rounded), diagnostic(rounded, 'rounded', actual)

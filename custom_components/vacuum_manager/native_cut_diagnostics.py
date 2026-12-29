"""Read-only ownership differences for otherwise rejected native divide strokes."""
from math import ceil, floor

import numpy as np
from shapely import area, box, contains_xy, covers, intersection, intersects_xy, symmetric_difference, union_all
from shapely.errors import ShapelyError

from .native_boundary_plan import MAX_GRID_CHECKS, MAX_GRID_PER_CUT
from .room_coverage import _polygons
from .room_layout import shape_rings
from .space_plan import GRID

_MAX_SAMPLE_PER_KIND = 32
_MAX_OWNERSHIP_POINTS = 2400


def compare_rounding(core, published, rounded, strokes, frame, budget, *, fixed_order=False):
    """Measure the grid effect of rounding; never change the exact-cut verdict."""
    _, _, width, height, pitch = frame
    min_x, min_y, max_x, max_y = core.bounds
    c0, c1 = max(0, floor(min_x/pitch)), min(width, ceil(max_x/pitch))
    r0, r1 = max(0, floor(min_y/pitch)), min(height, ceil(max_y/pitch))
    size = (c1-c0)*(r1-r0)
    remaining = budget.get('diagnostic_grid', MAX_GRID_CHECKS)
    if size <= 0 or size > min(remaining, MAX_GRID_PER_CUT):
        return {'status':'unavailable', 'reason':'grid_limit'}
    # Separate budget so diagnosing a rejected stroke cannot starve valid trials.
    budget['diagnostic_grid'] = remaining-size
    x, y = np.meshgrid((np.arange(c0,c1)+.5)*pitch, (np.arange(r0,r1)+.5)*pitch)
    try:
        active = contains_xy(core, x, y)
        if not np.any(active):
            return {'status':'unavailable', 'reason':'no_floor_cell'}

        def sides(pair):
            a, b = [contains_xy(p, x, y) for p in pair]
            return np.where(a & ~b, 0, np.where(b & ~a, 1, -1))

        before, after = sides(published), sides(rounded)
        ambiguous = active & ((before < 0) | (after < 0))
        for stroke in strokes:
            ambiguous |= active & intersects_xy(stroke.buffer(3*GRID, cap_style='square'), x, y)
        valid = active & ~ambiguous
        if not all(np.any(valid & (code == side)) for code in (before, after) for side in (0, 1)):
            # Keep true ties visible, but do not certify two-zone equivalence
            # if one output has no unambiguous floor-cell centre to compare.
            comparable = False
        else:
            comparable = True
        different = valid & (before != after)
        swap = False
        if not fixed_order and comparable:
            change_count, same_count = int(different.sum()), int(valid.sum()-different.sum())
            if same_count == change_count:
                return {'status':'unavailable', 'reason':'grid_alignment'}
            swap = same_count < change_count
            if swap:
                different = valid & (before == after)

        partial = np.zeros_like(active)
        if comparable:
            # A clipped cell may have no representative centre in the floor.
            # Expose any positive area change in such cells as uncertainty.
            delta = union_all([symmetric_difference(published[i], rounded[(i+int(swap)) % 2], grid_size=GRID)
                               for i in range(2)], grid_size=GRID)
            if not delta.is_empty:
                x0, y0, x1, y1 = delta.bounds
                half = pitch/2
                near = (x+half > x0) & (x-half < x1) & (y+half > y0) & (y-half < y1)
                if np.any(near):
                    cells = box(x[near]-half, y[near]-half, x[near]+half, y[near]+half)
                    clipped = ~covers(core, cells)
                    if np.any(clipped):
                        hits = np.zeros_like(clipped)
                        hits[clipped] = area(intersection(delta, cells[clipped], grid_size=GRID)) > 0
                        partial[near] = hits
        changed_count = int(different.sum()) if comparable else None
        ambiguous_count, partial_count = int(ambiguous.sum()), int(partial.sum()) if comparable else None
        if not comparable:
            status = 'ambiguous' if ambiguous_count else 'unavailable'
        else:
            status = 'changed' if changed_count else 'ambiguous' if ambiguous_count or partial_count else 'equivalent'
        marks = []
        # Draw uncertain cells first so a confirmed change stays visible on top
        # if one cell participates in more than one check.
        for kind, mask in (('partial', partial), ('ambiguous', ambiguous),
                           ('changed', different if comparable else np.zeros_like(valid))):
            for row, col in np.argwhere(mask)[:_MAX_SAMPLE_PER_KIND]:
                row, col = int(row)+r0, int(col)+c0
                marks.append({'kind':kind, 'row':row+1, 'column':col+1, 'x':col*pitch, 'y':row*pitch})
        result = {'status':status, 'compared':int(valid.sum()), 'changed':changed_count,
                  'ambiguous':ambiguous_count, 'partial':partial_count, 'cell_size':pitch, 'marks':marks,
                  'swapped':swap if comparable else None}
        if not comparable:
            result['reason'] = 'no_floor_cell'
        return result
    except ShapelyError:
        return {'status':'unavailable', 'reason':'geometry_check_failed'}


def ownership_difference(proposed, owners, groups):
    """Map published floor that the cut put on the wrong proposed side."""
    try:
        def expected_polygons(keys):
            return [union_all([owners[k] for k in group], grid_size=GRID) for group in keys]

        def conflicts(expected):
            return [intersection(wanted, proposed[1-i], grid_size=GRID) for i,wanted in enumerate(expected)]

        if len(owners) == 2:
            keys = list(sorted(owners))
            forward = [[keys[0]], [keys[1]]]
            alternatives = [(candidate, conflicts(expected_polygons(candidate))) for candidate in (forward, forward[::-1])]
            alternatives.sort(key=lambda item: sum(p.area for p in item[1]))
            if abs(sum(p.area for p in alternatives[0][1])-sum(p.area for p in alternatives[1][1])) <= GRID**2:
                return {'status':'unavailable', 'reason':'grid_alignment'}
            labels, shapes = alternatives[0]
        elif groups:
            labels, shapes = groups, conflicts(expected_polygons(groups))
        else:
            return {'status':'unavailable', 'reason':'grid_alignment'}
        patches, remaining = [], _MAX_OWNERSHIP_POINTS
        for i, geom in enumerate(shapes):
            if not geom.area:
                continue
            polygons = [rings for polygon in _polygons(geom) for rings in shape_rings(polygon)]
            vertices = sum(len(ring) for polygon in polygons for ring in polygon)
            fits = vertices <= remaining
            if fits:
                remaining -= vertices
            patches.append({'published_keys': labels[i], 'proposed_keys': labels[1-i],
                            'area_px2': geom.area, 'polygons': polygons if fits else [], 'omitted': not fits})
        return {'status':'measured' if patches else 'unavailable', 'patches':patches}
    except ShapelyError:
        return {'status':'unavailable', 'reason':'geometry_check_failed'}

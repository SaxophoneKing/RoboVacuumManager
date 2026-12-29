"""Suggest local draft boundary choices; never persist or dispatch native edits."""
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
from math import ceil, floor

import numpy as np  # installed with Shapely
from shapely import difference, intersection, intersects_xy, normalize, union_all
from shapely.errors import GEOSException
from shapely.strtree import STRtree

from .native_boundary_plan import _preview_lines, _same, plan_boundaries
from .room_coverage import _join, _polygon_cut, _polygons, analyze, require_complete
from .room_layout import shape_of, shape_rings
from .room_operations import describe, request_regions
from .space_plan import GRID

MAX_SUGGESTIONS = 16
MAX_PATCH_TRIALS = 256
MAX_PATCH_VERTICES = 1000
MAX_PATCH_GRID = 16_000


def _boundary(a, b):
    return intersection(a.boundary, b.boundary, grid_size=GRID)


def _connected_count(shape):
    return sum(1 for _ in _polygons(shape))


def _has_cell(patch, pitch):
    """Ignore raster stair-steps which do not change an observed cell's owner."""
    xmin, ymin, xmax, ymax = patch.bounds
    i, j = ceil(xmin/pitch-.5), ceil(ymin/pitch-.5)
    m, n = floor(xmax/pitch-.5)+1, floor(ymax/pitch-.5)+1
    if m <= i or n <= j or (m-i)*(n-j) > MAX_PATCH_GRID:
        return False
    x, y = np.meshgrid((np.arange(i, m)+.5)*pitch, (np.arange(j, n)+.5)*pitch)
    return bool(np.any(intersects_xy(patch, x, y)))


def _suggestions(spaces, native, by_area, pitch, blocked=()):
    """Only offer small whole patches anchored to both an HA seam and a native seam.

    A native segment's dominant overlap is evidence, not an Area assignment.
    Remote dividers, ambiguous labels, and patches clipped just to fit the
    search radius are not offered. They stay in the planner's diagnostics.
    """
    keys = sorted(spaces)
    tree = STRtree([spaces[key] for key in keys])
    components = defaultdict(list)
    protected = set()
    for shape in native.values():
        # An island cannot lend its label to another island across a wall.
        for component in _polygons(shape):
            hits = sorted((intersection(component, spaces[keys[i]], grid_size=GRID).area, keys[i])
                          for i in tree.query(component, predicate='intersects'))
            if hits and hits[-1][0] >= .60 * component.area:
                components[hits[-1][1]].append(component)
        for idx in tree.query(shape, predicate='intersects'):
            key = keys[idx]
            if _same(shape, spaces[key]):
                protected.add(key)
    observed = {key: _join(parts) for key, parts in components.items()}
    eligible = [key for key in keys if key in observed and len(by_area[key]) == 1
                and key not in protected and key not in blocked]
    items = []
    limit = max(2.5*pitch, 4*GRID)
    trials = 0
    for giver in eligible:
        for taker in eligible:
            if giver == taker:
                continue
            current = _boundary(spaces[giver], spaces[taker])
            robot = _boundary(observed[giver], observed[taker])
            if min(current.length, robot.length) < pitch/2 or current.distance(robot) > limit:
                continue
            if not spaces[giver].intersects(observed[taker]):
                continue
            moved = intersection(spaces[giver], observed[taker], grid_size=GRID)
            already_exhausted = False
            for patch in _polygons(normalize(moved)):
                trials += 1
                if trials > MAX_PATCH_TRIALS or len(items) >= MAX_SUGGESTIONS:
                    already_exhausted = True
                    break
                if patch.area > .20*min(spaces[giver].area, spaces[taker].area) or not _has_cell(patch, pitch):
                    continue
                before = intersection(current, patch.boundary, grid_size=GRID)
                after = intersection(robot, patch.boundary, grid_size=GRID)
                if min(before.length, after.length) < pitch/2:
                    continue
                if not before.buffer(limit).covers(patch) or not after.buffer(limit).covers(patch):
                    continue
                remaining = _polygon_cut(spaces[giver], patch)
                expanded = union_all([spaces[taker], patch], grid_size=GRID)
                if (remaining.is_empty or _connected_count(remaining) > _connected_count(spaces[giver])
                        or _connected_count(expanded) > _connected_count(spaces[taker])):
                    continue
                # Ensure the actual resulting shared edge has the observed span;
                # an interior native seam elsewhere in the patch is not a choice.
                actual = _boundary(remaining, expanded)
                if difference(after, actual, grid_size=GRID).length > 4*GRID:
                    continue
                rings, drawn, alternative = shape_rings(patch), _preview_lines(before), _preview_lines(after)
                if not drawn or not alternative or (sum(len(r) for p in rings for r in p)
                        + sum(map(len, drawn + alternative)) > MAX_PATCH_VERTICES):
                    continue
                src, dst = by_area[giver][0].id, by_area[taker][0].id
                key = sha256(repr((src, dst, giver, taker)).encode() + normalize(patch).wkb
                             + normalize(before).wkb + normalize(after).wkb).hexdigest()
                items.append(({'id': key, 'from_area': giver, 'to_area': taker,
                               'patch': rings, 'drawn': drawn, 'robot': alternative}, src, dst, patch))
            if already_exhausted:
                return items, True
    return items, False


def review_divisions(snapshot, msg, areas, floors, native, retain_empty=()):
    fp = snapshot['footprint']
    if not native:
        raise ValueError('The current map has no supported robot segment labels to compare.')
    regions, plans = request_regions(fp.size, msg['regions'], msg['new_rooms'], areas, floors)
    coverage = analyze(fp.shape, regions)
    require_complete(coverage)
    by_area = defaultdict(list)
    for region in coverage.regions:
        by_area[region.area_id].append(region)
    spaces = {key: _join([r.shape for r in items]) for key, items in by_area.items()}
    names = {key: areas[key].name if key in areas else plans[key]['name'] for key in spaces}
    suggestions, limited = _suggestions(spaces, native, by_area, fp.frame[-1], plans)
    if msg['action'] == 'division_review':
        for item, _, _, _ in suggestions:
            item.update(from_name=names[item['from_area']], to_name=names[item['to_area']])
        return {'boundary_plan': plan_boundaries(spaces, native, fp, names),
                'suggestions': [item for item, _, _, _ in suggestions], 'suggestions_limited': limited}

    match = next((entry for entry in suggestions if entry[0]['id'] == msg.get('division_choice')), None)
    if match is None:
        raise ValueError('That division choice is no longer valid. Review the current map and draft again.')
    _, src, dst, patch = match
    try:
        edited = []
        for region in regions:
            if region.id in (src, dst):
                shape = (_polygon_cut(region.shape, patch) if region.id == src
                         else union_all([region.shape, patch], grid_size=GRID))
                # Preserve the untouched drawn intent, including outside of the footprint.
                shape, _ = shape_of({'polygons': shape_rings(shape)}, fp.size)
                region = replace(region, shape=shape)
            edited.append(region)
        result = analyze(fp.shape, edited)
        require_complete(result)
        updated = {r.id: r.shape for r in result.regions}
        for r in coverage.regions:
            expected = (_polygon_cut(r.shape, patch) if r.id == src else
                        union_all([r.shape, patch], grid_size=GRID) if r.id == dst else r.shape)
            if r.id not in updated or not _same(updated[r.id], expected):
                raise ValueError('Using that division would change other floor ownership. Keep the drawn division.')
        return describe(fp, edited, areas, plans, retain_empty=retain_empty, result=result)
    except GEOSException:
        raise ValueError('Could not verify the new division. No draft change was applied.') from None

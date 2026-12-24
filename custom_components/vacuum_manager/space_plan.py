"""Plan cleaning against the published floor, never against room bounding boxes alone."""
from collections import defaultdict
from itertools import pairwise
from math import ceil, floor
import re
import unicodedata

from shapely import difference, intersection, union_all
from shapely.affinity import affine_transform
from shapely.geometry import box

from .roborock_footprint import _MAX_RUNS, decode_image_block
from .room_coverage import _polygons, analyze, require_complete
from .room_layout import shape_rings
from .room_operations import request_regions

GRID = 1e-6
MODES = ('vacuum', 'mop', 'clean')
MAX_SELECTION = 48


def normalize_name(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def area_catalog(layout, areas):
    spaces = {}
    for region in layout['regions']:
        key = region['area_id']
        if key in areas:
            area = areas[key]
            spaces[key] = (area.name, tuple(sorted(getattr(area, 'aliases', None) or ())))
    return spaces


def resolve_names(spoken, spaces):
    """Resolve exact live Area names/aliases; never use fuzzy or partial matches."""
    if not isinstance(spoken, str) or len(spoken) > 400:
        raise ValueError('Say the name or alias of a published space.')
    names = defaultdict(set)
    for key, (name, aliases) in spaces.items():
        for label in (name, *aliases):
            names[normalize_name(label)].add(key)
    phrase = normalize_name(spoken.strip().rstrip('!?.,'))
    values = [phrase] if phrase in names else re.split(r' and (?:the )?', phrase)
    resolved = []
    if not values or len(values) > MAX_SELECTION:
        raise ValueError('Say the name or alias of a published space.')
    for value in values:
        matches = names.get(value, ())
        if len(matches) > 1:
            raise ValueError(f'More than one space is called {value}. Use a unique name or alias.')
        if not matches:
            raise ValueError(f'I could not find a published space called {value}.')
        resolved.append(next(iter(matches)))
    return list(dict.fromkeys(resolved))


def effective_spaces(fp, layout, areas, floors):
    if fp.unresolved:
        raise ValueError('The active map still has unclassified floor. Refresh the map first.')
    regions, _ = request_regions(fp.size, layout['regions'], [], areas, floors, allow_missing=True)
    verified = analyze(fp.shape, regions)
    require_complete(verified)
    grouped = defaultdict(list)
    for region in verified.regions:
        grouped[region.area_id].append(region.shape)
    return {key: union_all(items, grid_size=GRID) for key, items in grouped.items()}


def space_view(shapes, catalog):
    return [{'id': key, 'name': catalog[key][0], 'aliases': catalog[key][1], 'polygons': shape_rings(region)}
            for key, region in sorted(shapes.items(), key=lambda kv: (catalog[kv[0]][0].casefold(), kv[0]))]


def native_shapes(fp, content):
    """Registered V1 raster labels, not rendered colors, names or bounding boxes."""
    _, _, width, height, cells = decode_image_block(content.raw_api_response)
    known = getattr(content.map_data, 'rooms', None) or {}
    size = fp.frame[-1]
    spans = defaultdict(list)
    runs = 0
    for y in range(height):
        offset = (height - 1 - y) * width
        start, previous = 0, None
        for x in range(width + 1):
            v = cells[offset + x] if x < width else 0
            key = (v >> 3) if v not in (7, 255) and v & 7 == 7 else None
            if key not in known:
                key = None
            if key == previous:
                continue
            if previous is not None:
                spans[previous].append(box(start * size, y * size, x * size, (y + 1) * size))
                runs += 1
                if runs > _MAX_RUNS:
                    return {}
            start, previous = x, key
    return {key: intersection(union_all(parts), fp.shape, grid_size=GRID) for key, parts in spans.items()}


def matching_segments(shapes, native, keys):
    """Require a union of entire current segments that covers the target exactly."""
    target = union_all([shapes[key] for key in keys], grid_size=GRID)
    chosen = {key: shape for key, shape in native.items()
              if shape.area and difference(shape, target, grid_size=GRID).area == 0}
    if chosen and difference(target, union_all(list(chosen.values())), grid_size=GRID).area == 0:
        return sorted(chosen)
    return []


def already_synced(shapes, native):
    return bool(shapes) and all(len(matching_segments(shapes, native, [key])) == 1 for key in shapes)


def to_robot(shape, frame):
    left, top, _, height, scale = frame
    # Inverse of the pinned V1 renderer (also used by _robot_no_go).
    return affine_transform(shape, [50 / scale, 0, 0, -50 / scale, 50 * left, 50 * (height - 1 + top)])


def _bands(shape, axis):
    """Bounded sweep over vertex coordinates; coalesce rectangular bands."""
    cuts = sorted({round(pt[axis], 6) for p in _polygons(shape)
                   for ring in (p.exterior, *p.interiors) for pt in ring.coords})
    if len(cuts) > 160:
        return []
    xmin, ymin, xmax, ymax = shape.bounds
    active = {}
    total = []
    for lo, hi in pairwise(cuts):
        slab = box(lo, ymin, hi, ymax) if axis == 0 else box(xmin, lo, xmax, hi)
        parts = list(_polygons(intersection(shape, slab, grid_size=GRID)))
        current = {}
        for part in parts:
            a, b, c, d = part.bounds
            transverse = (b, d) if axis == 0 else (a, c)
            begin, end = (a, c) if axis == 0 else (b, d)
            start = active.pop(transverse, None)
            if start is not None and start[1] != begin:
                total.append((*transverse, *start))
                start = None
            current[transverse] = (begin if start is None else start[0], end)
        total.extend((*span, *bounds) for span, bounds in active.items())
        active = current
    total.extend((*span, *bounds) for span, bounds in active.items())
    return [(c, a, d, b) if axis == 0 else (a, c, b, d) for a, b, c, d in total]


def rectangular_cover(target, forbidden, frame, limit=5):
    """Accept only complete, spill-free, integer robot rectangles. No batching."""
    target = to_robot(target, frame)
    forbidden = to_robot(forbidden, frame)
    candidates = [[target.bounds], [p.bounds for p in _polygons(target)], _bands(target, 0), _bands(target, 1)]
    valid = []
    for candidate in candidates:
        if not 1 <= len(candidate) <= limit:
            continue
        dims = sorted(set((floor(x + GRID), floor(y + GRID), ceil(X - GRID), ceil(Y - GRID))
                          for x, y, X, Y in candidate))
        if any(X - x < 50 or Y - y < 50 or min(x, y) < 0 or max(X, Y) > 65535 for x, y, X, Y in dims):
            continue
        boxes = [box(*coords) for coords in dims]
        total = union_all(boxes)
        if (difference(target, total, grid_size=GRID).area == 0
                and intersection(forbidden, total, grid_size=GRID).area == 0
                and sum(b.area for b in boxes) == total.area):
            valid.append(dims)
    if not valid:
        raise ValueError('Cannot cover all selected space boundaries with up to five robot zones without cleaning outside the selection. Try a different selection or use Zone Cleanup manually.')
    return min(valid, key=lambda items: (len(items), sum((X-x)*(Y-y) for x, y, X, Y in items), items))


def make_plan(shapes, native, keys, fp, passes):
    if (not isinstance(keys, list) or not 1 <= len(keys) <= MAX_SELECTION
            or any(key not in shapes for key in keys) or type(passes) is not int or not 1 <= passes <= 3):
        raise ValueError('Select at least one current published space and one to three passes.')
    keys = list(dict.fromkeys(keys))
    if segments := matching_segments(shapes, native, keys):
        return {'route': 'native_segments', 'space_ids': keys, 'segments': segments,
                'command': 'app_segment_clean', 'params': [{'segments': segments, 'repeat': passes, 'custom': 0}]}
    target = union_all([shapes[k] for k in keys], grid_size=GRID)
    forbidden = difference(fp.shape, target, grid_size=GRID)
    zones = rectangular_cover(target, forbidden, fp.frame)
    return {'route': 'home_assistant_zones', 'space_ids': keys, 'zones': zones,
            'command': 'app_zoned_clean', 'params': [[*rect, passes] for rect in zones]}

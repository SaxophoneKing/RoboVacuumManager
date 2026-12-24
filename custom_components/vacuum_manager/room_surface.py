"""Conservative, optional alignment to floor-surface transitions (map coordinates)."""
from hashlib import sha256
from itertools import combinations
import math

from shapely import STRtree, intersection, line_merge, normalize, polygonize, set_precision, union_all
from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import substring

from .room_coverage import _GRID, _cut, _join, _polygons

_MAX_EDGES = 24_000
_MAX_SAMPLES = 640
_MAX_HINTS = 24


def carpet_edges(carpet, width, height, scale, is_floor):
    """Make edges only between two classified, traversable raster cells."""
    edges = []
    for i in sorted(carpet):
        if not is_floor(i):
            continue
        col, row = i % width, i // width
        x, y = col * scale, (height - 1 - row) * scale
        for valid, neighbor, ends in (
            (col > 0, i - 1, ((x, y), (x, y + scale))),
            (col < width - 1, i + 1, ((x + scale, y), (x + scale, y + scale))),
            (row > 0, i - width, ((x, y + scale), (x + scale, y + scale))),
            (row < height - 1, i + width, ((x, y), (x + scale, y))),
        ):
            if valid and neighbor not in carpet and is_floor(neighbor):
                edges.append(ends)
                if len(edges) > _MAX_EDGES:
                    return None  # Optional layer; leave room coverage available.
    return line_merge(MultiLineString(edges)) if edges else MultiLineString([])


def _lines(geom):
    if geom.is_empty:
        return
    if geom.geom_type == 'LineString':
        yield geom
    elif hasattr(geom, 'geoms'):
        for part in geom.geoms:
            yield from _lines(part)


def _straight(points, cell):
    """Orthogonal least squares, with bounded influence from isolated spikes."""
    def axis(samples):
        x, y = (sum(v) / len(samples) for v in zip(*samples))
        xx = sum((a - x)**2 for a, b in samples)
        yy = sum((b - y)**2 for a, b in samples)
        xy = sum((a - x)*(b - y) for a, b in samples)
        angle = .5 * math.atan2(2 * xy, xx - yy)
        return x, y, math.cos(angle), math.sin(angle)

    x, y, u, v = axis(points)
    inliers = [p for p in points if abs((p[0]-x)*v - (p[1]-y)*u) <= cell]
    if len(inliers) >= 3:
        x, y, u, v = axis(inliers)
    ends = []
    for a, b in (points[0], points[-1]):
        d = (a-x)*u + (b-y)*v
        ends.append((x+d*u, y+d*v))
    return ends


def _angle(a, b, c):
    u, v = (b[0]-a[0], b[1]-a[1]), (c[0]-b[0], c[1]-b[1])
    return abs(math.atan2(u[0]*v[1]-u[1]*v[0], u[0]*v[0]+u[1]*v[1]))


def fit_transition(raw, cell):
    """Keep one-cell scatter out of the fit; retain abrupt bends and smooth arcs."""
    count = math.ceil(raw.length / cell)
    if not 5 <= count <= _MAX_SAMPLES:
        return None
    points = [raw.interpolate(i / count, normalized=True).coords[0] for i in range(count + 1)]
    sampled = LineString(points)
    simple = sampled.simplify(cell * 1.12, preserve_topology=False)
    if len(simple.coords) == 2:
        return LineString(_straight(points, cell))

    # Only protect localized, sustained changes in heading, not each step of
    # a raster staircase. A curve normally keeps turning on its shoulders.
    breaks = [0]
    for corner in list(simple.coords)[1:-1]:
        j = points.index(corner)
        if (j - breaks[-1] >= 6 and count - j >= 6
                and _angle(points[j-3], points[j], points[j+3]) >= math.radians(45)
                and _angle(points[j-6], points[j-3], points[j]) <= math.radians(28)
                and _angle(points[j], points[j+3], points[j+6]) <= math.radians(28)):
            breaks.append(j)
    breaks.append(count)
    fitted = [points[0]]
    for lo, hi in zip(breaks, breaks[1:]):
        segment = LineString(points[lo:hi+1])
        if len(segment.simplify(cell * .85, preserve_topology=False).coords) > 2:
            for j in range(lo+1, hi):
                r = min(3, j-lo, hi-j)
                window = points[j-r:j+r+1]
                fitted.append(tuple(sum(v)/len(v) for v in zip(*window)))
        fitted.append(points[hi])
    curve = LineString(fitted).simplify(cell * .17, preserve_topology=False)
    return curve if curve.is_simple else None


def _replacement(old, fitted, cell):
    """Keep the original joins; taper only where the fit misses an anchor."""
    a, b = old.coords[0], old.coords[-1]
    coords = list(fitted.coords)
    if math.dist(a, coords[0]) > math.dist(a, coords[-1]):
        coords.reverse()
    oriented = LineString(coords)
    # Blend away the offset at each join, rather than add a near-perpendicular
    # hook. A true corner in the interior of the fit remains untouched.
    inset = [min(oriented.length / 5, math.dist(p, end) * 1.25)
             for p, end in ((a, coords[0]), (b, coords[-1]))]
    fitted = substring(oriented, inset[0], oriented.length - inset[1])
    path = [a, *fitted.coords, b]
    path = [p for i, p in enumerate(path) if i == 0 or math.dist(p, path[i-1]) > _GRID * 2]
    if len(path) < 2:
        return None
    proposed = set_precision(LineString(path).simplify(.12 * cell, preserve_topology=False), _GRID)
    if (proposed.is_empty or not proposed.is_simple or proposed.is_ring
            or old.hausdorff_distance(proposed) < .38 * cell):
        return None
    return proposed


def _candidate(old, nearby, cell):
    """Find a single transition spanning this seam; do not pick between lookalikes."""

    matches = []
    radius = 6 * cell
    for edge in _lines(intersection(nearby, old.buffer(radius))):
        # Rings are likely rugs. A boundary that only touches/crosses a surface
        # edge at one point should not be mistaken for a parallel transition.
        if edge.is_ring or edge.length < 5 * cell:
            continue
        ends = [edge.project(Point(p)) for p in (old.coords[0], old.coords[-1])]
        if abs(ends[1]-ends[0]) < max(5 * cell, .65 * old.length):
            continue
        raw = substring(edge, *ends)
        if raw.length > old.length * 1.8 or raw.hausdorff_distance(old) > radius:
            continue
        old_progress = [old.project(raw.interpolate(t/8, normalized=True)) for t in range(9)]
        if (old_progress[0] > min(2 * cell, .18 * old.length)
                or old.length-old_progress[-1] > min(2 * cell, .18 * old.length)
                or any(b + cell < a for a, b in zip(old_progress, old_progress[1:]))):
            continue
        matches.append(raw)
        if len(matches) > 1:
            return None
    if matches:
        fitted = fit_transition(matches[0], cell)
        if fitted is not None:
            return _replacement(old, fitted, cell)
    return None


def _serial(line):
    return [{'x': x, 'y': y} for x, y in line.coords]


def suggestions(footprint, displayed):
    """Yield independently reviewable, frame-bound shared-seam edits."""
    edges = getattr(footprint, 'surface', None)
    if edges is None or edges.is_empty or not displayed:
        return
    cell = footprint.frame[-1]
    emitted = 0
    segments = tuple(_lines(line_merge(edges)))
    index = STRtree(segments)
    floor_rim = footprint.shape.buffer(_GRID * 4)
    for a, b in combinations(displayed, 2):
        if not a.area_id or not b.area_id or a.area_id == b.area_id or not a.shape.touches(b.shape):
            continue
        shared = line_merge(intersection(a.shape.boundary, b.shape.boundary, grid_size=_GRID))
        for seam in _lines(shared):
            if not 6 * cell <= seam.length <= (_MAX_SAMPLES / 2) * cell or seam.is_ring or not seam.is_simple:
                continue
            old = normalize(seam)
            nearby = index.query(old.buffer(6 * cell))
            if not len(nearby):
                continue
            proposed = _candidate(old, MultiLineString([segments[i] for i in nearby]), cell)
            if proposed is None or not floor_rim.covers(proposed):
                continue
            key = sha256(repr((a.id, b.id, footprint.surface_id)).encode() + old.wkb + proposed.wkb).hexdigest()
            yield {'id': key, 'rooms': [a.id, b.id], 'current': _serial(old), 'line': _serial(proposed)}
            emitted += 1
            if emitted == _MAX_HINTS:
                return


def transfer(footprint, a, b, hint, others):
    """Transfer the bounded faces between the two lines, without clipping intent."""
    old, new = [LineString([(p['x'], p['y']) for p in hint[key]]) for key in ('current', 'line')]
    # Node crossings so a wavering boundary can transfer area in both directions.
    noded = union_all([old, new], grid_size=_GRID)
    swept = _join(list(_polygons(polygonize(list(_lines(noded))))))
    if swept.is_empty:
        raise ValueError('This seam is already aligned.')
    pair = _join([a.shape, b.shape])
    if (_cut(swept, footprint.shape).area or _cut(swept, pair).area
            or intersection(a.shape, b.shape, grid_size=_GRID).area
            or any(intersection(swept, r.shape, grid_size=_GRID).area for r in others)):
        raise ValueError('This alignment would change floor outside the two rooms. No draft changes were made.')
    # Build one noded subdivision, rather than editing two polygons with
    # independent overlay intersections at each old/new line crossing.
    shared = intersection(a.shape.boundary, b.shape.boundary, grid_size=_GRID)
    remaining = _cut(shared, old)
    network = union_all([pair.boundary, remaining, new], grid_size=_GRID)
    assigned = [[], []]
    for face in _polygons(polygonize(list(_lines(network)))):
        if not pair.covers(face.representative_point()):
            continue
        left, right = (intersection(face, r.shape, grid_size=_GRID).area for r in (a, b))
        assigned[0 if left > right else 1].append(face)
    shapes = [_join(faces) for faces in assigned]
    # The small precision buffer is only for comparing the locus of changes.
    # Coverage/overlap checks below still require exact area equality.
    corridor = swept.buffer(_GRID * 4)
    if any(_cut(_cut(r.shape, s), corridor).area or _cut(_cut(s, r.shape), corridor).area
           for r, s in zip((a, b), shapes, strict=True)):
        raise ValueError('This alignment would affect more than the selected seam.')
    joined = _join(shapes)
    if (any(s.geom_type not in ('Polygon', 'MultiPolygon') or not s.is_valid or s.is_empty
            or len(list(_polygons(s))) != len(list(_polygons(r.shape))) for s, r in zip(shapes, (a, b)))
            or _cut(joined, pair).area or _cut(pair, joined).area
            or intersection(*shapes, grid_size=_GRID).area):
        raise ValueError('This alignment would change room topology or coverage. No draft changes were made.')
    # Reject an inset strip that did not actually move the seam (e.g. a fit
    # sliding along an existing boundary) or introduced a second split.
    revised = intersection(shapes[0].boundary, shapes[1].boundary, grid_size=_GRID)
    if not revised.buffer(_GRID * 4).covers(new):
        raise ValueError('This alignment did not form a verified shared boundary.')
    return shapes

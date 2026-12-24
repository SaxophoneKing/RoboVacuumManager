"""Conservative, optional alignment to floor-surface transitions (map coordinates)."""
from hashlib import sha256
from itertools import combinations
import math
from statistics import median

from shapely import STRtree, intersection, line_merge, normalize, polygonize, set_precision, union_all
from shapely.geometry import LineString, MultiLineString, Point, box
from shapely.ops import nearest_points, substring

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
    """Orthogonal regression with a robust second pass, at any orientation."""
    def axis(samples):
        x, y = (sum(v) / len(samples) for v in zip(*samples))
        xx = sum((a - x)**2 for a, b in samples)
        yy = sum((b - y)**2 for a, b in samples)
        xy = sum((a - x)*(b - y) for a, b in samples)
        angle = .5 * math.atan2(2 * xy, xx - yy)
        return x, y, math.cos(angle), math.sin(angle)

    x, y, u, v = axis(points)
    offset = median((a-x)*v - (b-y)*u for a, b in points)
    inliers = [(a, b) for a, b in points if abs((a-x)*v - (b-y)*u - offset) <= 1.2 * cell]
    if len(inliers) >= max(3, len(points) // 2):
        x, y, u, v = axis(inliers)
    ends = []
    for a, b in (points[0], points[-1]):
        d = (a-x)*u + (b-y)*v
        ends.append((x+d*u, y+d*v))
    return LineString(ends)


def _angular(points, cell, corners):
    """Spend each vertex on a sustained departure, rather than a raster step."""
    nodes = [0, len(points)-1]
    while len(nodes)-2 < corners:
        best = None
        for lo, hi in zip(nodes, nodes[1:]):
            chord = LineString([points[lo], points[hi]])
            for i in range(lo+3, hi-2):
                errors = [chord.distance(Point(p)) for p in points[i-1:i+2]]
                error = median(errors) + .2 * errors[1]
                if best is None or error > best[0]:
                    best = (error, i)
        if best is None or best[0] <= .55 * cell:
            return None
        nodes.append(best[1])
        nodes.sort()
    line = LineString([points[i] for i in nodes])
    return line if line.is_simple else None


def _curve(points, cell):
    """Fit a single parametric cubic; do not follow individual scan pixels."""
    a, b = points[0], points[-1]
    # Estimate arc length from averaged positions, not the staircase length.
    guides = []
    for i in range(len(points)):
        radius = min(i, len(points)-1-i, 3)
        window = points[i-radius:i+radius+1]
        guides.append(tuple(sum(values)/len(window) for values in zip(*window)))
    length = [0.0]
    for p, q in zip(guides, guides[1:]):
        length.append(length[-1] + math.dist(p, q))
    if length[-1] <= cell:
        return None
    aa = ab = bb = 0.0
    r = [0.0, 0.0]
    s = [0.0, 0.0]
    for distance, p in zip(length, points, strict=True):
        t = distance / length[-1]
        u = 1-t
        l, m = 3*u*u*t, 3*u*t*t
        aa += l*l
        ab += l*m
        bb += m*m
        for j in range(2):
            e = p[j] - u**3*a[j] - t**3*b[j]
            r[j] += l*e; s[j] += m*e
    det = aa*bb-ab*ab
    if det <= 1e-9:
        return None
    c = [(bb*r[j]-ab*s[j])/det for j in range(2)]
    d = [(aa*s[j]-ab*r[j])/det for j in range(2)]
    n = min(48, max(12, len(points)//2))
    curve = LineString([tuple((1-t)**3*a[j] + 3*(1-t)**2*t*c[j] + 3*(1-t)*t*t*d[j] + t**3*b[j]
                             for j in range(2)) for t in (i/n for i in range(n+1))])
    return curve if curve.is_simple else None


def _sustained(points, line, cell):
    """Require a run of residuals, not just a spike or a staircase corner."""
    run = 0
    for p in points:
        run = run+1 if line.distance(p if isinstance(p, Point) else Point(p)) > 1.35 * cell else 0
        if run >= max(4, math.ceil(.12 * len(points))):
            return True
    return False


def _fit(raw, cell, mode, corners):
    count = math.ceil(raw.length / cell)
    if not 3 <= count <= _MAX_SAMPLES:
        return None, mode
    points = [raw.interpolate(i / count, normalized=True).coords[0] for i in range(count + 1)]
    if mode == 'straight':
        return _straight(points, cell), mode
    if mode == 'curve':
        return _curve(points, cell), mode
    if mode == 'angled':
        return _angular(points, cell, corners), mode
    straight = _straight(points, cell)
    if not _sustained(points, straight, cell):
        return straight, 'straight'
    # Try the fewest supported corners first. A broad bend that needs several
    # corners is represented by one smooth curve when the curve fits better.
    for n in range(1, 4):
        angled = _angular(points, cell, n)
        if angled is not None and not _sustained(points, angled, cell):
            return angled, 'angled'
    curve = _curve(points, cell)
    return (curve if curve is not None and not _sustained(points, curve, cell) else None), 'curve'


def fit_transition(raw, cell, mode='auto', corners=1):
    """Fit a scan without considering the endpoints of the existing seam."""
    return _fit(raw, cell, mode, corners)[0]


def _valid_path(coords, old, cell, shape, *, minimum_move=True):
    line = set_precision(LineString(coords), _GRID)
    if (line.is_empty or not line.is_simple or line.is_ring
            or not shape.buffer(_GRID * 4).covers(line)
            or minimum_move and old.hausdorff_distance(line) < .32 * cell):
        return None
    return line


def _join_windows(old, rim, protected, cell):
    """Define the two local attachment sites before fitting the transition."""
    for p in (old.coords[0], old.coords[-1]):
        origin = Point(p)
        if rim.is_empty or rim.distance(origin) > 2*_GRID or (
                not protected.is_empty and protected.distance(origin) <= 2*_GRID):
            yield origin, ()  # Interior or third-room junction: never slide.
            continue
        reach = 6*cell
        local = intersection(rim, box(p[0]-reach, p[1]-reach, p[0]+reach, p[1]+reach), grid_size=_GRID)
        yield origin, tuple(line for line in _lines(line_merge(local)) if line.distance(origin) <= 2*_GRID)


def _hit_points(geom):
    if geom.is_empty:
        return
    if geom.geom_type == 'Point':
        yield geom
    elif hasattr(geom, 'geoms'):
        for part in geom.geoms:
            yield from _hit_points(part)


def _wall_hits(ray, window, cell):
    origin, edges = window
    pts = (p for edge in edges for p in _hit_points(intersection(ray, edge, grid_size=_GRID)))
    return sorted({p.coords[0] for p in pts if p.distance(origin) <= 6*cell},
                  key=lambda p: (math.dist(p, origin.coords[0]), p))


def _straight_path(old, fitted, windows, pair, samples, cell, relaxed, joins_ok):
    """Intersect one line with both join sites; try nearby parallel fits if needed."""
    a, b = fitted.coords
    n = fitted.length
    if n <= _GRID:
        return None
    ux, uy = (b[0]-a[0])/n, (b[1]-a[1])/n
    reach = 2*old.length+16*cell
    ranked = {}
    for shift in (0, -.25, .25, -.5, .5, -1, 1):
        x, y = a[0]-shift*cell*uy, a[1]+shift*cell*ux
        axis = LineString([(x-reach*ux, y-reach*uy), (x+reach*ux, y+reach*uy)])
        starts, ends = [(_wall_hits(axis, window, cell) or [window[0].coords[0]])[:3] for window in windows]
        for start in starts:
            for end in ends:
                if (start, end) in ranked:
                    continue
                candidate = _valid_path([start, end], old, cell, pair, minimum_move=False)
                if candidate is not None and not _sustained(samples, candidate, relaxed*cell):
                    distances = sorted(candidate.distance(p) for p in samples)
                    score = distances[len(distances)//2] + .35*distances[int(len(distances)*.8)]
                    ranked[start, end] = (score, abs(shift), candidate)
    for _, _, candidate in sorted(ranked.values(), key=lambda result: result[:2]):
        if joins_ok(candidate):
            return candidate
    return None


def _anchors(old, fitted, windows, cell, shape):
    """Attach nonstraight fits to the same local sites as straight fits."""
    coords = list(fitted.coords)
    start, end = old.coords[0], old.coords[-1]
    if math.dist(start, coords[0]) + math.dist(end, coords[-1]) > math.dist(start, coords[-1]) + math.dist(end, coords[0]):
        coords.reverse()
    anchors = []
    for window, at, inward in zip(windows, (coords[0], coords[-1]), (coords[1], coords[-2]), strict=True):
        origin, edges = window
        dx, dy = (x-y for x, y in zip(at, inward))
        size = math.hypot(dx, dy)
        hits = []
        if size and edges and origin.distance(Point(at)) <= 8*cell:
            ux, uy = dx/size, dy/size
            ray = LineString([(at[0]-ux*3*cell, at[1]-uy*3*cell), (at[0]+ux*9*cell, at[1]+uy*9*cell)])
            hits = _wall_hits(ray, window, cell)
        anchors.append(hits[0] if hits else origin.coords[0])
    if shape == 'curve':
        first, last = [(a[0]-b[0], a[1]-b[1]) for a, b in zip(anchors, (coords[0], coords[-1]))]
        # Linear displacement of the cubic samples keeps one continuous curve.
        return [tuple(p[j] + (1-t)*first[j] + t*last[j] for j in range(2))
                for t, p in ((i/(len(coords)-1), p) for i, p in enumerate(coords))]
    return [anchors[0], *coords[1:-1], anchors[-1]]


def _scan_matches(old, nearby, cell, picked):
    """Detect first, fit later; a map pick can select a partial or ambiguous edge."""
    radius = (9 if picked is not None else 6) * cell
    clips = MultiLineString(list(_lines(intersection(nearby, old.buffer(radius)))))
    chord = LineString([old.coords[0], old.coords[-1]])
    for edge in _lines(line_merge(clips)):
        if (edge.is_ring or edge.length < 3*cell
                or (picked is not None and edge.distance(picked) > 3*cell)):
            continue
        ends = [edge.project(Point(p)) for p in (old.coords[0], old.coords[-1])]
        if abs(ends[1]-ends[0]) < 3*cell:
            continue
        raw = substring(edge, *ends)
        if raw.length > old.length*1.85 or (picked is not None and raw.distance(picked) > 3*cell):
            continue
        samples = [raw.interpolate(t/12, normalized=True) for t in range(13)]
        progress = [old.project(p) for p in samples]
        span = progress[-1]-progress[0]
        gap = max(progress[0], old.length-progress[-1])
        if (span >= max(3*cell, (.23 if picked is not None else .60)*old.length)
                and span >= .5*raw.length and all(b+1.25*cell >= a for a, b in zip(progress, progress[1:]))
                and (picked is not None or gap <= max(3*cell, .23*old.length))):
            yield raw
            continue
        # Allow a clear straight run to guide both joins even when the raster
        # stops short or the old drawn boundary zigzags. Do not guess from a
        # short fragment, a perpendicular crossing, or an off-center run.
        if not chord.length:
            continue
        progress = [chord.project(p) for p in samples]
        span = progress[-1]-progress[0]
        gap = max(progress[0], chord.length-progress[-1])
        if (span < max(3*cell, (.24 if picked is not None else .43)*chord.length, .57*raw.length)
                or picked is None and gap > max(3*cell, .36*chord.length)
                or any(b+cell < a for a, b in zip(progress, progress[1:]))):
            continue
        coords = [p.coords[0] for p in samples]
        if not _sustained(coords, _straight(coords, cell), .8*cell):
            yield raw


def _serial(line):
    return [{'x': x, 'y': y} for x, y in line.coords]


def _manual_path(points, old, windows, pair, cell, mode, corners):
    need = {'straight': 2, 'curve': 3, 'angled': corners+2}.get(mode)
    if need != len(points):
        raise ValueError('Mark both endpoints and the requested corners or curve control.')
    coords = [tuple(p) for p in points]
    old_ends = [old.coords[0], old.coords[-1]]
    if sum(math.dist(a, b) for a, b in zip(old_ends, (coords[-1], coords[0]))) < sum(
            math.dist(a, b) for a, b in zip(old_ends, (coords[0], coords[-1]))):
        coords.reverse()
    for i, (origin, edges) in zip((0, -1), windows, strict=True):
        anchor = origin.coords[0]
        if math.dist(coords[i], anchor) > 5*cell:
            raise ValueError('Mark each endpoint closer to its original join.')
        p = Point(coords[i])
        snap = anchor
        if edges:
            rim = min(edges, key=lambda edge: edge.distance(p))
            if rim.distance(p) <= 2*cell:
                q = nearest_points(p, rim)[1]
                if q.distance(origin) <= 5*cell:
                    snap = q.coords[0]
        coords[i] = snap
    if mode == 'curve':
        a, c, b = coords
        coords = [tuple((1-t)**2*a[j]+2*(1-t)*t*c[j]+t*t*b[j] for j in range(2)) for t in (i/32 for i in range(33))]
    elif mode == 'angled' and any(LineString([a, c]).distance(Point(b)) < .22*cell
                                  for a, b, c in zip(coords, coords[1:], coords[2:])):
        raise ValueError('Mark distinct corners that bend the line, or choose fewer corners.')
    return _valid_path(coords, old, cell, pair, minimum_move=False)


def suggestions(footprint, displayed, *, picked=None, mode='auto', corners=1, target=None, manual=False, points=()):
    """Return scan and fitting as separate layers of a reviewable draft edit."""
    edges = getattr(footprint, 'surface', None)
    if not displayed or not manual and (edges is None or edges.is_empty):
        return
    cell = footprint.frame[-1]
    emitted = 0
    segments = tuple(_lines(line_merge(edges))) if not manual else ()
    index = STRtree(segments)
    rooms = STRtree([r.shape for r in displayed])
    for a, b in combinations(displayed, 2):
        if not a.area_id or not b.area_id or a.area_id == b.area_id or not a.shape.touches(b.shape):
            continue
        shared = line_merge(intersection(a.shape.boundary, b.shape.boundary, grid_size=_GRID))
        for seam in _lines(shared):
            if (not (2 if manual else 3)*cell <= seam.length <= (_MAX_SAMPLES / 2)*cell
                    or seam.is_ring or not seam.is_simple):
                continue
            old = normalize(seam)
            if picked is not None and old.distance(picked) > (4 if manual else 10)*cell:
                continue
            if manual:
                matches = [None]
            else:
                nearby = index.query(old.buffer((9 if picked is not None else 6)*cell))
                if not len(nearby):
                    continue
                matches = list(_scan_matches(old, MultiLineString([segments[i] for i in nearby]), cell, picked))
                if picked is None and len(matches) != 1:
                    continue
                if picked is not None:
                    matches.sort(key=lambda raw: (raw.distance(picked), raw.wkb))
            if not matches:
                continue
            pair = _join([a.shape, b.shape])
            rim = intersection(pair.boundary, footprint.shape.boundary, grid_size=_GRID)
            shared_rest = _cut(shared, old)
            nearby_rooms = rooms.query(old.buffer(9*cell))
            protected = union_all([shared_rest, *(
                displayed[i].shape.boundary for i in nearby_rooms if displayed[i].id not in (a.id, b.id)
            )], grid_size=_GRID)
            windows = tuple(_join_windows(old, rim, protected, cell))

            def joins_ok(candidate):
                try:
                    _rim_links(rim, old, candidate, protected, cell)
                except ValueError:
                    return False
                # A replacement may join the outer boundary or another room at
                # its ends, never cut along or hit it in the middle.
                return _only_end_contacts(candidate, pair, shared_rest)

            for raw in matches:
                key = sha256(repr((a.id, b.id, footprint.identity, None if manual else footprint.surface_id)).encode()
                             + old.wkb + (raw.wkb if raw is not None else b'')).hexdigest()
                if target is not None and target != key:
                    continue
                hint = {'target': key, 'rooms': [a.id, b.id], 'current': _serial(old),
                        'edge': _serial(raw) if raw is not None else [], 'line': [], 'shape': None}
                if manual and not points:
                    yield hint
                else:
                    if manual:
                        proposed = _manual_path(points, old, windows, pair, cell, mode, corners)
                        shape = mode
                    else:
                        fit, shape = _fit(raw, cell, mode, corners)
                        proposed = None
                        if fit is not None:
                            samples = [raw.interpolate(i/24, normalized=True) for i in range(25)]
                            if shape == 'straight':
                                proposed = _straight_path(old, fit, windows, pair, samples, cell,
                                                          1.75 if mode == 'straight' else 1, joins_ok)
                                if proposed is None:
                                    hint['reason'] = ('No straight move fits the transition at both existing joins. '
                                                      'A wall or another room may limit where an endpoint can move.')
                                elif old.hausdorff_distance(proposed) < .32*cell:
                                    proposed = None
                                    hint['reason'] = 'The shared boundary is already aligned within the scan resolution.'
                            else:
                                path = _anchors(old, fit, windows, cell, shape)
                                candidate = _valid_path(path, old, cell, pair)
                                if candidate is not None and joins_ok(candidate) and not _sustained(samples, candidate, cell):
                                    proposed = candidate
                                if proposed is not None and shape == 'angled' and any(
                                        LineString([x,z]).distance(Point(y)) < .22*cell
                                        for x,y,z in zip(path,path[1:],path[2:])):
                                    proposed = None
                    if proposed is not None:
                        hint.update(id=sha256(key.encode()+proposed.wkb+shape.encode()).hexdigest(),
                                    line=_serial(proposed), shape=shape)
                    elif 'reason' not in hint:
                        hint['reason'] = ('No change or no safe fit for this shape and its joins. Try a different shape or draw it.'
                                          if mode != 'angled' else 'Could not fit that number of corners safely. Try a different count or draw them.')
                    yield hint
                emitted += 1
                if emitted == _MAX_HINTS:
                    return


def _rim_links(rim, old, new, protected, cell):
    """Find short wall paths linking moved endpoints without crossing another join."""
    links = []
    lines = tuple(_lines(line_merge(rim)))
    for a, b in zip((old.coords[0], old.coords[-1]), (new.coords[0], new.coords[-1])):
        if math.dist(a, b) <= _GRID:
            continue
        pa, pb = Point(a), Point(b)
        shorter = None
        for edge in lines:
            if max(edge.distance(pa), edge.distance(pb)) > 3*_GRID:
                continue
            lo, hi = sorted([edge.project(pa), edge.project(pb)])
            choices = [substring(edge, lo, hi)]
            if edge.is_ring:
                one, two = substring(edge, hi, edge.length), substring(edge, 0, lo)
                if one.geom_type == 'LineString' and two.geom_type == 'LineString':
                    choices.append(LineString([*one.coords, *list(two.coords)[1:]]))
                else:
                    choices.append(one if one.geom_type == 'LineString' else two)
            for path in choices:
                if (path.geom_type != 'LineString' or path.length > 8*cell
                        or not protected.is_empty and path.distance(protected) <= 2*_GRID):
                    continue
                if shorter is None or path.length < shorter.length:
                    shorter = path
        if shorter is None:
            raise ValueError('A moved endpoint cannot reach its original join along the same wall without crossing another room boundary.')
        path = list(shorter.coords)
        if math.dist(a, path[0]) > math.dist(a, path[-1]):
            path.reverse()
        links.append(LineString([a, *path[1:-1], b]))
    return links


def _only_end_contacts(line, pair, remaining):
    contacts = intersection(line, union_all([pair.boundary, remaining], grid_size=_GRID), grid_size=_GRID)
    ends = [Point(p).buffer(4*_GRID) for p in (line.coords[0], line.coords[-1])]
    return all(end.intersects(contacts) for end in ends) and union_all(ends).covers(contacts)


def transfer(footprint, a, b, hint, others):
    """Transfer the bounded faces between the two lines, without clipping intent."""
    old, new = [LineString([(p['x'], p['y']) for p in hint[key]]) for key in ('current', 'line')]
    # Node crossings so a wavering boundary can transfer area in both directions.
    pair = _join([a.shape, b.shape])
    shared = intersection(a.shape.boundary, b.shape.boundary, grid_size=_GRID)
    remaining = _cut(shared, old)
    rim = intersection(pair.boundary, footprint.shape.boundary, grid_size=_GRID)
    cell = footprint.frame[-1]
    padded = old.buffer(9*cell)
    protected = union_all([remaining, *(r.shape.boundary for r in others
                                         if r.shape.intersects(padded))], grid_size=_GRID)
    links = _rim_links(rim, old, new, protected, cell)
    noded = union_all([old, new, *links], grid_size=_GRID)
    swept = _join(list(_polygons(polygonize(list(_lines(noded))))))
    if swept.is_empty:
        raise ValueError('This seam is already aligned.')
    if (_cut(swept, footprint.shape).area or _cut(swept, pair).area
            or intersection(a.shape, b.shape, grid_size=_GRID).area
            or any(intersection(swept, r.shape, grid_size=_GRID).area for r in others)):
        raise ValueError('The proposed seam would change floor outside the two rooms.')
    if not _only_end_contacts(new, pair, remaining):
        raise ValueError('The proposed seam touches a wall or another boundary between its endpoints.')
    # Build one noded subdivision, rather than editing two polygons with
    # independent overlay intersections at each old/new line crossing.
    network = union_all([pair.boundary, remaining, new], grid_size=_GRID)
    assigned = [[], []]
    for face in _polygons(polygonize(list(_lines(network)))):
        if not pair.covers(face.representative_point()):
            continue
        stable = _cut(face, swept)
        left, right = (intersection(stable, r.shape, grid_size=_GRID).area for r in (a, b))
        if left == right:
            raise ValueError("This alignment cannot verify what room owns each side of the seam.")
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
        raise ValueError('The replacement would create a room fragment, an overlap, or an unassigned patch.')
    # Reject an inset strip that did not actually move the seam (e.g. a fit
    # sliding along an existing boundary) or introduced a second split.
    revised = intersection(shapes[0].boundary, shapes[1].boundary, grid_size=_GRID)
    expected = union_all([remaining, new], grid_size=_GRID)
    if (not revised.buffer(_GRID * 4).covers(expected)
            or not expected.buffer(_GRID * 4).covers(revised)):
        raise ValueError('The replacement did not form a single shared boundary at the selected joins, or changed another shared edge.')
    return shapes

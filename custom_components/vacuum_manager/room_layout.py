"""Validate bounded, map-local room editor drafts before any registry writes."""
import math
import re


MAX_REGIONS = 48
MAX_POINTS = 160
_ID = re.compile(r"[a-zA-Z0-9_-]{1,100}\Z")
_EPS = 1e-6


def _identifier(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_edge(p, a, b):
    return abs(_cross(a, b, p)) < _EPS and all(
        min(a[i], b[i]) - _EPS <= p[i] <= max(a[i], b[i]) + _EPS for i in (0, 1))


def _intersects(a, b, c, d):
    s, t, u, v = _cross(a, b, c), _cross(a, b, d), _cross(c, d, a), _cross(c, d, b)
    return ((min(s, t) < -_EPS < _EPS < max(s, t) and min(u, v) < -_EPS < _EPS < max(u, v))
            or _on_edge(a, c, d) or _on_edge(b, c, d) or _on_edge(c, a, b) or _on_edge(d, a, b))


def validate_layout(size, regions, new_rooms, areas, floors):
    """Return normalized geometry and a prevalidated plan for new Areas."""
    if not isinstance(size, list) or len(size) != 2 or any(type(v) is not int or not 1 <= v <= 20000 for v in size):
        raise ValueError("Map dimensions are invalid.")
    if not isinstance(regions, list) or not 1 <= len(regions) <= MAX_REGIONS:
        raise ValueError("Save between 1 and 48 regions.")
    if not isinstance(new_rooms, list) or len(new_rooms) > MAX_REGIONS:
        raise ValueError("Too many new rooms.")
    existing_names = {a.name.casefold() for a in areas.values()}
    plans = {}
    for rec in new_rooms:
        if not isinstance(rec, dict) or not _identifier(rec.get("id")):
            raise ValueError("Invalid new room reference.")
        ref, name, floor = rec["id"], rec.get("name"), rec.get("floor_id")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or any(ord(c) < 32 for c in name):
            raise ValueError("Enter a room name of 1–64 characters.")
        if floor is not None and (not _identifier(floor) or floor not in floors):
            raise ValueError("A selected floor no longer exists.")
        if ref in plans or ref in areas or name.strip().casefold() in existing_names:
            raise ValueError("A new room duplicates an existing name or pending assignment. Use the existing Area.")
        plans[ref] = {"name": name.strip(), "floor_id": floor}
        existing_names.add(name.strip().casefold())
    out, used, ids = [], set(), set()
    for region in regions:
        if not isinstance(region, dict) or not _identifier(region.get("id")) or region["id"] in ids:
            raise ValueError("Invalid or duplicate region ID.")
        ids.add(region["id"])
        area = region.get("area_id")
        if area is not None:
            if not _identifier(area) or (area not in areas and area not in plans):
                raise ValueError("An Area assignment no longer exists. Reassign it or choose Unassigned.")
            used.add(area)
        points = region.get("points")
        if not isinstance(points, list) or not 3 <= len(points) <= MAX_POINTS:
            raise ValueError("Outlines must have 3–160 vertices.")
        p = []
        for point in points:
            if not isinstance(point, dict):
                raise ValueError("Invalid outline point.")
            coords = (point.get("x"), point.get("y"))
            if any(type(v) not in (int, float) or not 0 <= v <= limit or not math.isfinite(v)
                   for v, limit in zip(coords, size)):
                raise ValueError("An outline point is outside the map image.")
            p.append(coords)
        edges = list(zip(p, p[1:] + p[:1]))
        double_area = sum(a[0] * b[1] - a[1] * b[0] for a, b in edges)
        if double_area < 8 or any(math.dist(a, b) < _EPS for a, b in edges):
            raise ValueError("An outline is too small or invalid.")
        for i, (a, b) in enumerate(edges):
            c = edges[(i + 1) % len(edges)][1]
            if abs(_cross(a, b, c)) < _EPS and sum((a[k] - b[k]) * (c[k] - b[k]) for k in (0, 1)) > 0:
                raise ValueError("An outline doubles back.")
            for j in range(i + 2, len(edges)):
                if (i or j != len(edges) - 1) and _intersects(a, b, *edges[j]):
                    raise ValueError("An outline crosses or touches itself.")
        out.append({"id": region["id"], "area_id": area,
                    "points": [{"x": x, "y": y} for x, y in p]})
    return out, {key: value for key, value in plans.items() if key in used}

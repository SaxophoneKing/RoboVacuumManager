"""Validate bounded, map-local room editor drafts before any registry writes."""
import math
import re


MAX_REGIONS = 48
MAX_POINTS = 160
_ID = re.compile(r"[a-zA-Z0-9_-]{1,100}\Z")


def _identifier(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def _ring(points, size, limit):
    if not isinstance(points, list) or not 3 <= len(points) <= limit:
        raise ValueError("A room outline has an invalid vertex count.")
    out = []
    for point in points:
        if not isinstance(point, dict):
            raise ValueError("Invalid outline point.")
        x, y = point.get("x"), point.get("y")
        if any(type(v) not in (int, float) or not 0 <= v <= cap or not math.isfinite(v)
               for v, cap in zip((x, y), size)):
            raise ValueError("An outline point is outside the map image.")
        if out and (x, y) == out[-1]:
            raise ValueError("A room outline contains duplicate consecutive points.")
        out.append((x, y))
    if out[0] == out[-1]:
        raise ValueError("Do not repeat a room outline's closing point.")
    return out


MAX_VERTICES = 75_000


def shape_of(region, size, *, polygon_class=None, multi_class=None):
    if polygon_class is None:
        from shapely.geometry import MultiPolygon, Polygon
        polygon_class, multi_class = Polygon, MultiPolygon
    if ("points" in region) == ("polygons" in region):
        raise ValueError("Send either a drawn outline or the room's polygon geometry.")
    if "points" in region:
        points = _ring(region["points"], size, MAX_POINTS)
        shape = polygon_class(points)
        if shape.area < 4:
            raise ValueError("An outline is too small or invalid.")
        normalized = {"points": [{"x": x, "y": y} for x, y in points]}
    else:
        polygons = region["polygons"]
        if not isinstance(polygons, list) or not 1 <= len(polygons) <= 4000:
            raise ValueError("A room has an unsupported number of pieces.")
        parts, total = [], 0
        for rings in polygons:
            if not isinstance(rings, list) or not 1 <= len(rings) <= 4000:
                raise ValueError("A room has an unsupported number of rings.")
            cleaned = []
            for ring in rings:
                points = _ring(ring, size, MAX_VERTICES - total)
                total += len(points)
                cleaned.append(points)
            parts.append(polygon_class(cleaned[0], cleaned[1:]))
        shape = parts[0] if len(parts) == 1 else multi_class(parts)
        normalized = {"polygons": polygons}
    if shape.is_empty or not shape.is_valid or shape.area <= 0:
        raise ValueError("A room outline crosses or touches itself incorrectly.")
    return shape, normalized


def shape_rings(shape):
    return [[[{"x": x, "y": y} for x, y in list(ring.coords)[:-1]]
             for ring in (p.exterior, *p.interiors)]
            for p in (shape.geoms if shape.geom_type == "MultiPolygon" else (shape,))]


def validate_layout(size, regions, new_rooms, areas, floors, *, allow_empty=False, allow_missing=False, keep_unused_plans=False):
    """Return normalized geometry and a prevalidated plan for new Areas."""
    if not isinstance(size, list) or len(size) != 2 or any(type(v) is not int or not 1 <= v <= 20000 for v in size):
        raise ValueError("Map dimensions are invalid.")
    if not isinstance(regions, list) or not (0 if allow_empty else 1) <= len(regions) <= MAX_REGIONS:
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
            if not _identifier(area) or (not allow_missing and area not in areas and area not in plans):
                raise ValueError("An Area assignment no longer exists. Reassign it or choose Unassigned.")
            used.add(area)
        _, geometry = shape_of(region, size)
        out.append({"id": region["id"], "area_id": area, **geometry})
    if sum(len(ring) for r in out for polygon in r.get("polygons", [[r.get("points", [])]])
           for ring in polygon) > MAX_VERTICES:
        raise ValueError("This room draft is too complex to verify.")
    return out, {key: value for key, value in plans.items() if keep_unused_plans or key in used}

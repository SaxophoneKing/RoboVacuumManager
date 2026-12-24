"""Geometry and validation for the Room Editor's admin-only commands."""
import math

from shapely import union_all
from shapely.geometry import LineString, Point
from shapely.ops import split

from .room_coverage import Region, analyze, assign_issue, require_complete, resolution_options
from .room_layout import MAX_REGIONS, MAX_VERTICES, _identifier, shape_of, shape_rings, validate_layout


def serialize_region(region):
    return {"id": region.id, "area_id": region.area_id, "polygons": shape_rings(region.shape)}


def request_regions(size, raw, plans, areas, floors, *, allow_missing=False, keep_unused_plans=False):
    clean, valid_plans = validate_layout(list(size), raw, plans, areas, floors,
                                        allow_empty=True, allow_missing=allow_missing, keep_unused_plans=keep_unused_plans)
    result = tuple(Region(r["id"], r["area_id"] if r["area_id"] in areas or r["area_id"] in valid_plans else None,
                          shape_of(r, size)[0]) for r in clean)
    return result, valid_plans


def describe(footprint, regions, areas, plans):
    result = analyze(footprint.shape, regions)
    out = []
    pieces = 0
    near = max(3, min(24, min(footprint.size) * .025))
    known = (*areas, *plans)
    counts = {"overlap": 0, "void": 0}
    for i in result.issues:
        counts[i.kind] += 1
        choices = resolution_options(result, i.id, known, near)
        polygons = shape_rings(i.shape)
        pieces += sum(len(ring) for polygon in polygons for ring in polygon)
        out.append({"id": i.id, "kind": i.kind, "number": counts[i.kind], "polygons": polygons,
                    "rooms": list(choices.suggested_regions), "areas": list(choices.unused_area_ids)})
    normalized = [serialize_region(r) for r in result.regions]
    pieces += sum(len(ring) for r in normalized for p in r["polygons"] for ring in p)
    if pieces > MAX_VERTICES:
        raise ValueError("This map has too many outline vertices to review.")
    return {"regions": normalized, "issues": out,
            "can_publish": bool(result.regions and result.can_publish and not footprint.unresolved)}


def resolve(footprint, regions, plans, areas, issue, target_region, target_area, new_id):
    near = max(3, min(24, min(footprint.size) * .025))
    if new_id is not None and not _identifier(new_id):
        raise ValueError("Invalid new region ID.")
    result = assign_issue(footprint.shape, regions, issue, (*areas, *plans), target_region=target_region,
                          target_area=target_area, new_region_id=new_id, nearby_limit=near)
    return describe(footprint, result.regions, areas, plans)


def review_edit(footprint, regions, action, first, other, points):
    by_id = {r.id: r for r in regions}
    room = by_id.get(first)
    if room is None:
        raise ValueError("Select a room first.")
    if action == "merge":
        if other == first or other not in by_id:
            raise ValueError("Select a different room to merge.")
        neighbor = by_id[other]
        if room.shape.boundary.intersection(neighbor.shape.boundary).length == 0:
            raise ValueError("Merge rooms that share a boundary edge.")
        shapes = [union_all([room.shape, neighbor.shape], grid_size=1e-6)]
    elif action == "divide":
        if len(by_id) >= MAX_REGIONS:
            raise ValueError("This layout already has 48 regions.")
        if not isinstance(points, list) or not 2 <= len(points) <= 40:
            raise ValueError("Draw a division with 2–40 points.")
        coords = []
        for point in points:
            if (not isinstance(point, list) or len(point) != 2
                    or any(type(v) not in (int, float) or not 0 <= v <= cap
                           for v, cap in zip(point, footprint.size))):
                raise ValueError("Division points must lie on the map.")
            coords.append(point)
        if any(not room.shape.covers(Point(p)) for p in coords[1:-1]):
            raise ValueError("Bends must lie within the selected room.")
        line = LineString(coords)
        if not line.is_valid or not line.is_simple or not line.length:
            raise ValueError("The dividing line cannot cross itself or double back.")
        if any(room.shape.boundary.distance(p) > .001 for p in line.boundary.geoms):
            raise ValueError("Start and finish on the room boundary.")
        # Extend only the two endpoints by an imperceptible amount, so a
        # numerically rounded boundary projection still crosses the edge.
        if line.is_closed:
            raise ValueError("Use two different boundary points.")
        for i, j in ((0, 1), (-1, -2)):
            d = math.dist(coords[i], coords[j])
            if d < 1e-6:
                raise ValueError("Division points are too close together.")
            coords[i] = [a + (a - b) / d * .00001 for a, b in zip(coords[i], coords[j])]
        originals = list(room.shape.geoms) if room.shape.geom_type == "MultiPolygon" else [room.shape]
        sliced = [list(split(part, LineString(coords)).geoms) for part in originals]
        divided = [i for i, pieces in enumerate(sliced) if len(pieces) != 1]
        if len(divided) != 1 or len(sliced[divided[0]]) != 2:
            raise ValueError("Draw a division that splits one connected room piece into two.")
        index = divided[0]
        primary, secondary = sliced[index]
        shapes = [union_all([primary, *(p for i, p in enumerate(originals) if i != index)], grid_size=1e-6), secondary]
    else:
        raise ValueError("Unknown room editing action.")
    rings = [shape_rings(s) for s in shapes]
    if sum(len(r) for geom in rings for p in geom for r in p) > MAX_VERTICES:
        raise ValueError("The proposed room is too complex to review.")
    return rings


def check_publish(footprint, regions):
    if footprint.unresolved:
        raise ValueError("Publish blocked: the Roborock frame contains unclassified map cells.")
    verified = analyze(footprint.shape, regions)
    require_complete(verified)
    if not verified.regions:
        raise ValueError("Publish blocked: no rooms cover the traversable footprint.")
    return [serialize_region(r) for r in verified.regions]

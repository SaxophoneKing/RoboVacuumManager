"""Geometry and validation for the Room Editor's admin-only commands."""
from dataclasses import replace
import math

from shapely import intersection, union_all
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point
from shapely.ops import split

from .room_coverage import (
    Region, _current_issue, _join, _polygon_cut, _polygons, analyze, edit_issue, require_complete, resolution_options,
    verify_transfer,
)
from .room_layout import MAX_REGIONS, MAX_VERTICES, _identifier, shape_of, shape_rings, validate_layout
from .room_surface import suggestions, transfer


def serialize_region(region):
    return {"id": region.id, "area_id": region.area_id, "polygons": shape_rings(region.shape)}


def _vertices(polygons):
    return sum(len(ring) for polygon in polygons for ring in polygon)


def request_regions(size, raw, plans, areas, floors, *, allow_missing=False, keep_unused_plans=False):
    clean, valid_plans = validate_layout(list(size), raw, plans, areas, floors,
                                        allow_empty=True, allow_missing=allow_missing, keep_unused_plans=keep_unused_plans)
    result = tuple(Region(r["id"], r["area_id"] if r["area_id"] in areas or r["area_id"] in valid_plans else None,
                          shape_of(r, size)[0]) for r in clean)
    return result, valid_plans


def describe(footprint, regions, areas, plans, *, retain_empty=(), result=None):
    regions = tuple(regions)
    if result is None:
        result = analyze(footprint.shape, regions)
    effective = {r.id: r.shape for r in result.regions}
    regions = tuple(r for r in regions if r.id in effective or r.id in retain_empty and r.area_id in areas)
    # Empty draft remnants don't reserve an Area; dormant published outlines do.
    result = replace(result, used_area_ids=frozenset(r.area_id for r in regions if r.area_id))
    out = []
    pieces = intent_vertices = 0
    near = max(3, min(24, min(footprint.size) * .025))
    known = (*areas, *plans)
    counts = {"overlap": 0, "void": 0}
    for i in result.issues:
        counts[i.kind] += 1
        choices = resolution_options(result, i.id, known, near)
        polygons = shape_rings(i.shape)
        pieces += _vertices(polygons)
        out.append({"id": i.id, "kind": i.kind, "number": counts[i.kind], "polygons": polygons,
                    "rooms": list(choices.suggested_regions), "areas": list(choices.unused_area_ids)})
    normalized = []
    for region in sorted(regions, key=lambda r: r.id):
        intent = shape_rings(region.shape)
        clipped = shape_rings(effective[region.id]) if region.id in effective else []
        intent_vertices += _vertices(intent)
        pieces += _vertices(clipped)
        normalized.append({"id": region.id, "area_id": region.area_id, "polygons": clipped, "intent": intent})
    if max(pieces, intent_vertices) > MAX_VERTICES:
        raise ValueError("This map has too many outline vertices to review.")
    return {"regions": normalized, "issues": out,
            "can_publish": bool(result.regions and result.can_publish and not footprint.unresolved)}


def resolve(footprint, regions, plans, areas, issue, target_region, target_area, new_id, *, retain_empty=()):
    near = max(3, min(24, min(footprint.size) * .025))
    if new_id is not None and not _identifier(new_id):
        raise ValueError("Invalid new region ID.")
    try:
        checked = analyze(footprint.shape, regions)
        patch = _current_issue(checked, issue)
        edited = edit_issue(footprint.shape, regions, issue, (*areas, *plans), target_region=target_region,
                            target_area=target_area, new_region_id=new_id, nearby_limit=near, current=checked)
        if patch.kind == "overlap":
            edited, result = verify_transfer(footprint.shape, edited, patch, target_region or new_id)
        else:
            result = None
        return describe(footprint, edited, areas, plans, retain_empty=retain_empty, result=result)
    except GEOSException:
        raise ValueError("The floor geometry could not be recalculated for this patch. No draft changes were applied.") from None


def check_trace(footprint, regions, region_id):
    room = next((r for r in regions if r.id == region_id), None)
    if room is None or not intersection(footprint.shape, room.shape, grid_size=1e-6).area:
        raise ValueError("Trace an outline that includes some traversable floor.")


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
    intent = [shape_rings(s) for s in shapes]
    projected = [_join(list(_polygons(intersection(s, footprint.shape, grid_size=1e-6)))) for s in shapes]
    parts = [shape_rings(s) if not s.is_empty else [] for s in projected]
    if sum(map(_vertices, (*intent, *parts))) > MAX_VERTICES:
        raise ValueError("The proposed room is too complex to review.")
    return {"intent": intent, "parts": parts}


def check_publish(footprint, regions, *, retain_empty=()):
    if footprint.unresolved:
        raise ValueError("Publish blocked: the Roborock frame contains unclassified map cells.")
    verified = analyze(footprint.shape, regions)
    require_complete(verified)
    if not verified.regions:
        raise ValueError("Publish blocked: no rooms cover the traversable footprint.")
    effective_ids = {r.id for r in verified.regions}
    approved = [serialize_region(r) for r in sorted(regions, key=lambda r: r.id)
                if r.area_id and (r.id in effective_ids or r.id in retain_empty)]
    displayed = [serialize_region(r) for r in verified.regions]
    if max(sum(_vertices(r["polygons"]) for r in group) for group in (approved, displayed)) > MAX_VERTICES:
        raise ValueError("This map has too many outline vertices to review.")
    return approved, effective_ids


def surface_edit(footprint, regions, areas, plans, requested=None, *, retain_empty=(),
                 picked=None, mode="auto", corners=1, target=None, manual=False, points=()):
    def coordinate(p):
        if (not isinstance(p, (list, tuple)) or len(p) != 2
                or any(type(v) not in (float, int) or not 0 <= v <= bound
                       for v, bound in zip(p, footprint.size, strict=True))):
            raise ValueError("Mark a point within the map.")
        return p

    if mode not in ("auto", "straight", "curve", "angled") or type(corners) is not int or not 1 <= corners <= 5:
        raise ValueError("Select a valid shape and between one and five corners.")
    if picked is not None:
        picked = Point(coordinate(picked))
    if len(points) > 7 or points and (not manual or target is None):
        raise ValueError("Select a shared boundary before marking its replacement points.")
    points = tuple(coordinate(p) for p in points)
    if manual and picked is None:
        raise ValueError("Pick a shared boundary on the map first.")
    if not manual and footprint.surface_id is None:
        raise ValueError("No usable carpet scan is available in this cached map.")
    before = analyze(footprint.shape, regions)
    if footprint.unresolved or not before.can_publish:
        raise ValueError("Resolve coverage issues before aligning room boundaries.")
    displayed = {r.id: r for r in before.regions}
    intent = {r.id: r for r in regions}
    hints = []
    for hint in suggestions(footprint, before.regions, picked=picked, mode=mode, corners=corners,
                            target=target, manual=manual, points=points):
        if requested is not None and hint.get("id") != requested:
            continue
        if not hint.get("id"):
            hints.append(hint)
            continue
        a, b = (displayed[r] for r in hint["rooms"])
        try:
            # The proposed seam was derived from the clipped floor. Rebuild that
            # same partition, then restore the original intent outside the scan.
            shapes = transfer(footprint, a, b, hint, [r for r in before.regions if r.id not in hint["rooms"]])
            changes = {r.id: replace(intent[r.id], shape=_join([shape, _polygon_cut(intent[r.id].shape, footprint.shape)]))
                       for r, shape in zip((a, b), shapes, strict=True)}
            edited = tuple(changes.get(r.id, r) for r in regions)
            after = analyze(footprint.shape, edited)
            if not after.can_publish:
                raise ValueError("The replacement would leave an overlap or an unassigned patch on the traversable floor.")
            revised = {r.id: r.shape for r in after.regions}
            expected = {**{r.id: r.shape for r in before.regions}, a.id: shapes[0], b.id: shapes[1]}
            if revised.keys() != expected.keys() or any(
                    _polygon_cut(revised[k], shape).area or _polygon_cut(shape, revised[k]).area
                    for k, shape in expected.items()):
                raise ValueError("The fitted seam could not be saved without changing the clipped room outlines.")
            result = describe(footprint, edited, areas, plans, retain_empty=retain_empty, result=after)
        except (GEOSException, ValueError) as err:
            reason = ("The room geometry could not be verified at map precision."
                      if isinstance(err, GEOSException) else str(err))
            if requested is not None:
                raise ValueError(f"{reason} No draft changes were applied.") from None
            hint.pop("id", None)
            hint.update(line=[], shape=None, reason=reason)
            hints.append(hint)
            continue
        if requested is not None:
            return result
        hints.append(hint)
    if requested is not None:
        raise ValueError("The surface suggestion is no longer current. Check for surface changes again.")
    if picked is not None:
        hints.sort(key=lambda h: LineString([(p['x'], p['y']) for p in h['edge'] or h['current']]).distance(picked))
    return {"suggestions": hints}

"""Vector coverage engine for the administrator Room Editor.

Inputs must be normalized to the same coordinate frame by a trusted provider.
The footprint is the full robot-reported traversable surface, not the union of
room outlines. A region without an assigned Area is not room coverage.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
import math

from shapely import difference, intersection, normalize, set_precision, union_all
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry

# One millionth of a map pixel. Node all overlay operations
# on the same grid; use no area cutoff to discard holes or overlaps.
_GRID = 1e-6
_MAX_REGIONS = 48
_MAX_OWNER_GROUPS = 4096
_MAX_ISSUES = 4096


@dataclass(frozen=True)
class Region:
    id: str
    area_id: str | None
    shape: BaseGeometry


@dataclass(frozen=True)
class Issue:
    id: str
    kind: str
    # Every region covering the patch, including unnamed draft regions.
    owners: tuple[str, ...]
    shape: Polygon


@dataclass(frozen=True)
class Coverage:
    regions: tuple[Region, ...]
    issues: tuple[Issue, ...]
    used_area_ids: frozenset[str]

    @property
    def can_publish(self):
        return not self.issues


@dataclass(frozen=True)
class ResolutionOptions:
    suggested_regions: tuple[str, ...]
    unused_area_ids: tuple[str, ...]


def _polygons(shape):
    """Discard lines and points, including corner-only or edge-only contacts."""
    if shape.is_empty:
        return
    if isinstance(shape, Polygon):
        yield shape
    elif hasattr(shape, "geoms"):
        for part in shape.geoms:
            yield from _polygons(part)


def _surface(shape):
    if not isinstance(shape, (Polygon, MultiPolygon)) or shape.is_empty or not shape.is_valid:
        raise ValueError("Expected valid nonempty polygonal geometry.")
    if shape.has_z or shape.has_m or not all(math.isfinite(n) for n in shape.bounds):
        raise ValueError("Expected finite 2D map coordinates.")
    precise = set_precision(shape, _GRID)
    if precise.is_empty:
        raise ValueError("Surface collapses at map precision.")
    return precise


def _join(parts):
    return set_precision(union_all(parts, grid_size=_GRID), _GRID)


def _cut(a, b):
    return difference(a, b, grid_size=_GRID)


def _polygon_cut(a, b):
    # Fixed-precision overlay can leave a line or a mixed collection. Keep
    # all polygonal parts, but never mistake a collapsed edge for room floor.
    return _join(list(_polygons(_cut(a, b))))


def analyze(footprint, regions):
    """Clip outlines and partition the entire footprint by exact owner sets.

    Positive-area pieces with multiple outlines are overlaps (even if two
    outlines refer to the same Area). Pieces with no Area are voids. An
    unnamed region therefore cannot satisfy the publish check. Shared edges
    and vertices are allowed; they are not overlapping floor area.
    """
    footprint = _surface(footprint)
    regions = tuple(regions)
    if len(regions) > _MAX_REGIONS or len({r.id for r in regions}) != len(regions):
        raise ValueError("Use at most 48 distinct region IDs.")
    clipped = []
    cells = {(): footprint}
    for region in sorted(regions, key=lambda r: r.id):
        shape = _join(list(_polygons(intersection(footprint, _surface(region.shape), grid_size=_GRID))))
        if shape.is_empty:
            continue
        clipped.append(replace(region, shape=shape))
        next_cells = {}
        for owners, cell in cells.items():
            common = _join(list(_polygons(intersection(cell, shape, grid_size=_GRID))))
            if common.is_empty:
                next_cells[owners] = cell
                continue
            rest = _cut(cell, shape)
            if not rest.is_empty:
                next_cells[owners] = rest
            next_cells[(*owners, region.id)] = common
        cells = next_cells
        if len(cells) > _MAX_OWNER_GROUPS:
            raise ValueError("Room coverage is too complex to verify.")
    by_id = {r.id: r for r in clipped}
    grouped = defaultdict(list)
    for owners, cell in cells.items():
        if len(owners) > 1:
            grouped[("overlap", owners)].append(cell)
        elif not owners or not by_id[owners[0]].area_id:
            # A single connected void may cross one or more unnamed outlines.
            grouped[("void", ())].append(cell)
    issues = []
    for (kind, owners), shapes in grouped.items():
        for patch in _polygons(_join(shapes)):
            patch = normalize(patch)
            patch_owners = owners if kind == "overlap" else tuple(
                r.id for r in clipped if not r.area_id
                and intersection(r.shape, patch, grid_size=_GRID).area > 0)
            key = sha256(kind.encode() + b"\0" + patch.wkb + repr(patch_owners).encode()).hexdigest()
            issues.append(Issue(key, kind, patch_owners, patch))
            if len(issues) > _MAX_ISSUES:
                raise ValueError("Room coverage is too complex to verify.")
    issues.sort(key=lambda issue: (issue.kind, issue.shape.bounds, issue.id))
    # A region erased by clipping won't be suggested, but its assigned Area
    # is not eligible as an unused Area while it remains in the input draft.
    used_area_ids = frozenset(r.area_id for r in regions if r.area_id)
    return Coverage(tuple(clipped), tuple(issues), used_area_ids)


def require_complete(coverage):
    """Raise before any persistence side effect when coverage is incomplete."""
    if not coverage.can_publish:
        counts = {k: sum(i.kind == k for i in coverage.issues) for k in ("overlap", "void")}
        raise ValueError(f'Resolve all coverage issues: {counts["overlap"]} overlap(s), {counts["void"]} void(s).')


def _current_issue(coverage, issue_id):
    for issue in coverage.issues:
        if issue.id == issue_id:
            return issue
    raise ValueError("This coverage issue has changed. Review the current draft.")


def resolution_options(coverage, issue_id, known_area_ids, nearby_limit=0):
    """Order eligible existing rooms first, then actual unused Areas.

    nearby_limit is in image-coordinate units. With the default zero, suggest
    adjacent rooms only, including corner neighbors after shared-edge rooms.
    Creating a new Area is a separate UI action, not a fake ID in the list.
    """
    if not math.isfinite(nearby_limit) or nearby_limit < 0:
        raise ValueError("Nearby limit must be finite and nonnegative.")
    issue = _current_issue(coverage, issue_id)
    assigned = {r.id: r for r in coverage.regions if r.area_id}
    if issue.kind == "overlap":
        existing = issue.owners
    else:
        neighbors = []
        for rid, room in assigned.items():
            distance = room.shape.distance(issue.shape)
            if distance <= nearby_limit:
                shared = room.shape.boundary.intersection(issue.shape.boundary).length if distance == 0 else 0
                neighbors.append((distance, -shared, rid))
        existing = tuple(rid for _, _, rid in sorted(neighbors))
    unused = tuple(sorted(set(known_area_ids) - coverage.used_area_ids))
    return ResolutionOptions(existing, unused)


def edit_issue(footprint, regions, issue_id, known_area_ids, *, target_region=None,
               target_area=None, new_region_id=None, nearby_limit=0, current=None):
    """Recompute the patch and eligible destinations; never accept client geometry.

    Pass a suggested existing region ID, or an unused Area ID and a fresh
    region ID. A validated pending new Area can be included in known_area_ids
    by the host. Return the edited *intent*, not the clipped floor. A
    resolution changes only the verified patch, not unrelated blocked floor.
    """
    regions = tuple(regions)
    if current is None:
        current = analyze(footprint, regions)
    issue = _current_issue(current, issue_id)
    options = resolution_options(current, issue_id, known_area_ids, nearby_limit)
    if target_region is not None:
        if target_region not in options.suggested_regions or target_area is not None or new_region_id is not None:
            raise ValueError("Choose a room suggested for this coverage issue.")
    elif target_area not in options.unused_area_ids or not new_region_id or any(r.id == new_region_id for r in regions):
        raise ValueError("Choose an unused Area and a new region ID for this patch.")
    edited = []
    for room in regions:
        if room.id == target_region:
            # An overlap claimant already owns the selected patch. Leave its
            # outline intact; re-unioning it can re-node a diagonal boundary.
            edited.append(room if issue.kind == "overlap" else
                          replace(room, shape=_join([room.shape, issue.shape])))
        elif room.id in issue.owners:
            remaining = _polygon_cut(room.shape, issue.shape)
            if not remaining.is_empty:
                edited.append(replace(room, shape=remaining))
        else:
            edited.append(room)
    if target_region is None:
        edited.append(Region(new_region_id, target_area, issue.shape))
    return tuple(edited)


def verify_transfer(footprint, regions, issue, winner):
    """Check the exact patch after reprojection, repairing boundary roundoff if possible."""
    for attempt in range(3):
        checked = analyze(footprint, regions)
        changes = {}
        for room in checked.regions:
            if room.id == winner:
                missing = _polygon_cut(issue.shape, room.shape)
                if not missing.is_empty:
                    changes[room.id] = missing
            else:
                stray = intersection(room.shape, issue.shape, grid_size=_GRID)
                if stray.area > 0:
                    changes[room.id] = _join(list(_polygons(stray)))
        if not any(r.id == winner for r in checked.regions):
            break
        if not changes:
            return regions, checked
        if attempt == 2 or set(changes) - {winner, *issue.owners}:
            break
        # Recut only measurable residuals inside the selected patch. No
        # buffering or area tolerance, and never rewrite an unrelated room.
        repaired = []
        for room in regions:
            if room.id not in changes:
                repaired.append(room)
                continue
            piece = changes[room.id]
            shape = _join([room.shape, piece]) if room.id == winner else _polygon_cut(room.shape, piece)
            if not shape.is_empty:
                repaired.append(replace(room, shape=shape))
        regions = tuple(repaired)
    raise ValueError("The selected overlap could not be transferred cleanly. No draft changes were applied.")


def assign_issue(footprint, regions, issue_id, known_area_ids, **target):
    """Return the coverage produced by a validated patch assignment."""
    return analyze(footprint, edit_issue(footprint, regions, issue_id, known_area_ids, **target))

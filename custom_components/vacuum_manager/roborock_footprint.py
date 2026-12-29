"""Read the floor layer of a saved V1 frame already cached by HA Core.

Format references: python-roborock 7.26.1 (V1 HomeTrait and MapContent),
vacuum-map-parser-roborock 0.1.5 (RoborockMapDataParser, RoborockImageParser),
and vacuum-map-parser-base 0.1.5 (ImageDimensions). The upstream raw cache is
an internal format. Do not interpret other parser versions or protocols.
"""
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import struct

from shapely import intersection, normalize, union_all
from shapely.geometry import Polygon, box

from .room_surface import carpet_edges

_PINNED = {
    "python-roborock": "7.26.1",
    "vacuum-map-parser-roborock": "0.1.5",
    "vacuum-map-parser-base": "0.1.5",
}
_MAX_FRAME = 16 * 1024 * 1024
_MAX_RENDER = 6 * 1024 * 1024
_MAX_CELLS = 2_000_000
_MAX_RUNS = 30_000
_IMAGE = 2
_SUBMAP = 17
_PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"


@dataclass(frozen=True)
class Footprint:
    frame: tuple[int, ...]  # raw left/top, width/height, rendered scale
    size: tuple[int, int]
    shape: object  # Shapely Polygon/MultiPolygon
    identity: str
    png: bytes
    scan: int
    unknown: int
    surface: object | None = None  # optional classified carpet transition lines
    surface_id: str | None = None

    @property
    def unresolved(self):
        return self.scan + self.unknown


@cache
def check_versions():
    try:
        compatible = all(version(key) == value for key, value in _PINNED.items())
    except PackageNotFoundError:
        compatible = False
    if not compatible:
        raise ValueError("This build cannot verify the installed Roborock parser versions.")


def select_v1_coordinator(runtime, device_ids):
    """Select only the V1 coordinator bound to the exact HA device."""
    candidates = [c for c in getattr(runtime, "v1", ()) if ("roborock", c.duid) in device_ids]
    if len(candidates) != 1:
        raise ValueError("No unique Roborock V1 coordinator for this vacuum.")
    return candidates[0]


def select_active_map(runtime, device_ids, image_uid):
    """Match the exact HA device, Core's V1 image unique ID, and active map flag.

    Match the entity's unique ID using Core's current convention; display
    names and HA entity IDs are not authoritative map identities.
    """
    coord = select_v1_coordinator(runtime, device_ids)
    home = coord.properties_api.home
    flags = [flag for flag, info in (home.home_map_info or {}).items()
             if type(flag) is int and info.map_flag == flag
             and image_uid == f"{coord.duid_slug}_map_{info.name or f'Map {flag}'}"]
    if len(flags) != 1:
        raise ValueError("The configured image cannot be matched to a unique saved Roborock map.")
    flag = flags[0]
    if (getattr(home.current_map_data, "map_flag", None) != flag
            or coord.properties_api.maps.current_map != flag):
        raise ValueError("Select the configured saved map on your vacuum, then reload the editor.")
    updated = getattr(coord, "last_home_update", None)
    attempt = getattr(coord, "_last_home_update_attempt", None)
    if (not coord.last_update_success or not isinstance(updated, datetime)
            or not isinstance(attempt, datetime) or attempt > updated):
        raise ValueError("Core has not confirmed a successful map refresh. Reload after its next map update.")
    content = (home.home_map_content or {}).get(flag)
    if content is None:
        raise ValueError("Core has not cached this map's robot data yet.")
    raw = getattr(content, "raw_api_response", None)
    if not raw or getattr(coord.properties_api.map_content, "raw_api_response", None) != raw:
        raise ValueError("The selected map has not been confirmed by a current V1 frame yet.")
    return flag, content


def decode_image_block(raw, *, with_submap=False):
    """Extract the sole V1 IMAGE block; reject bounds, duplicates, and partial frames."""
    if not isinstance(raw, bytes) or not 20 <= len(raw) <= _MAX_FRAME:
        raise ValueError("Roborock's cached frame is missing or unsupported.")
    at = struct.unpack_from("<H", raw, 2)[0]
    if not 20 <= at <= len(raw):
        raise ValueError("Roborock's cached frame has an unsupported header.")
    image = None
    submaps = []
    blocks = 0
    while at < len(raw):
        blocks += 1
        if blocks > 2048 or len(raw) - at < 8:
            raise ValueError("Roborock's cached frame has an incomplete block.")
        kind, length, count = struct.unpack_from("<HHI", raw, at)
        begin, end = at + length, at + length + count
        # The pinned parser advances by the low header-length byte. A block
        # with a nonzero high byte is outside the format this adapter verifies.
        if not 8 <= length <= 255 or end > len(raw):
            raise ValueError("Roborock's cached frame has unsupported block lengths.")
        if kind == _IMAGE:
            if image is not None or length < 24:
                raise ValueError("Roborock's cached frame has an ambiguous IMAGE block.")
            top, left, height, width = struct.unpack_from("<IIII", raw, begin - 16)
            if not width or not height or count != width * height or count > _MAX_CELLS:
                raise ValueError("Roborock's cached frame has unsupported floor-grid dimensions.")
            image = left, top, width, height, memoryview(raw)[begin:end]
        if kind == _SUBMAP:
            submaps.append(count)
        at = end
    if image is None:
        raise ValueError("Roborock's cached frame does not contain a floor grid.")
    return (*image, submaps == [image[2] * image[3]]) if with_submap else image


def _cell_kind(code):
    if code == 0x07:
        return 2  # SCAN is distinct from confirmed inside or segmented floor.
    if code == 0xFF or (code & 7) == 7:
        return 1
    if (code & 7) in (0, 1):
        return 0  # outside, walls, grey walls, V2 walls
    return 3  # An undocumented code is not a publishable assumption.


_CELL_KIND = tuple(map(_cell_kind, range(256)))


def _floor_runs(grid, width, height, scale, removed):
    """Union exact rendered cell rectangles. Coalesce equal runs across rows."""
    pending = {}
    rectangles = []
    scan = unknown = 0
    for y in range(height):
        first = None
        runs = []
        for x in range(width + 1):
            i = (height - 1 - y) * width + x
            kind = _CELL_KIND[grid[i]] if x < width and i not in removed else 0
            if kind == 2:
                scan += 1
            elif kind == 3:
                unknown += 1
            if kind == 1 and first is None:
                first = x
            elif kind != 1 and first is not None:
                runs.append((first, x))
                first = None
        next_pending = {run: pending.pop(run, y) for run in runs}
        rectangles.extend(box(x0 * scale, y0 * scale, x1 * scale, y * scale)
                          for (x0, x1), y0 in pending.items())
        if len(rectangles) + len(next_pending) > _MAX_RUNS:
            raise ValueError("This map's floor grid is too complex to verify.")
        pending = next_pending
    rectangles.extend(box(x0 * scale, y0 * scale, x1 * scale, height * scale)
                      for (x0, x1), y0 in pending.items())
    return union_all(rectangles), scan, unknown


def _robot_no_go(map_data, left, top, height, scale):
    """Convert explicit robot no-go areas; never infer areas from obstacle icons."""
    zones = getattr(map_data, "no_go_areas", None) or ()
    if len(zones) > 128:
        raise ValueError("This map has too many Roborock no-go areas to verify.")
    for zone in zones:
        corners = zone.as_list()
        if len(corners) != 8 or any(type(v) is not int or not 0 <= v <= 65535 for v in corners):
            raise ValueError("The map has an unsupported Roborock no-go area.")
        # Use the same coordinate transform the pinned renderer uses to place
        # robot geometry. A virtual wall has no width and removes no floor area.
        shape = Polygon([((x / 50 - left) * scale, (height - 1 - (y / 50 - top)) * scale)
                         for x, y in zip(corners[::2], corners[1::2], strict=True)])
        if not shape.is_valid or not shape.area:
            raise ValueError("The map has an invalid Roborock no-go area.")
        yield shape


def read_footprint(content):
    """Verify the raw grid against the rendered frame and extract traversable floor."""
    left, top, width, height, cells, has_surface_grid = decode_image_block(
        getattr(content, "raw_api_response", None), with_submap=True)
    png = getattr(content, "image_content", None)
    data = getattr(content, "map_data", None)
    image = getattr(data, "image", None)
    dims = getattr(image, "dimensions", None)
    scale = getattr(dims, "scale", None)
    if (dims is None or image.is_empty or dims.rotation or type(scale) not in (int, float) or scale not in range(1, 9)
            or image.size != len(cells) or (dims.left, dims.top, dims.width, dims.height) != (left, top, width, height)):
        raise ValueError("The cached grid and rendered image use different or unsupported map transforms.")
    scale = int(scale)
    size = width * scale, height * scale
    if (not isinstance(png, bytes) or not 24 <= len(png) <= _MAX_RENDER or max(size) > 20000
            or not png.startswith(_PNG_HEADER) or struct.unpack_from(">II", png, 16) != size
            or image.data.size != size):
        raise ValueError("The cached PNG does not match the floor-grid dimensions.")
    params = data.additional_parameters
    if (params.get("map_index"), params.get("map_sequence")) != struct.unpack_from("<II", content.raw_api_response, 12):
        raise ValueError("The floor grid and rendered image are not from the same cached map frame.")
    removed = params.get("removed_map")
    if removed is None:
        removed = frozenset()
    if not isinstance(removed, (set, frozenset)) or any(type(i) is not int or not 0 <= i < len(cells) for i in removed):
        raise ValueError("The map's removed-floor layer could not be verified.")
    floor, scan, unknown = _floor_runs(cells, width, height, scale, removed)
    no_go = list(_robot_no_go(data, left, top, height, scale))
    if no_go:
        floor = floor.difference(union_all(no_go), grid_size=1e-6)
    if floor.is_empty or not floor.is_valid or floor.geom_type not in ("Polygon", "MultiPolygon"):
        raise ValueError("This map has no verifiable traversable floor.")
    frame = (left, top, width, height, scale)
    identity = sha256(repr((frame, scan, unknown)).encode() + normalize(floor).wkb).hexdigest()
    # Type 17 is optional; absence, duplicate or mis-sized grids must not
    # silently label the entire floor as a known surface. Use the pinned
    # parser's semantic carpet flag, not rendered colors or room names.
    surface = surface_id = None
    carpet = getattr(data, "carpet_map", None)
    if (has_surface_grid and isinstance(carpet, (set, frozenset))
            and all(type(i) is int and 0 <= i < len(cells) for i in carpet)):
        surface = carpet_edges(carpet, width, height, scale, lambda i: i not in removed and _CELL_KIND[cells[i]] == 1)
        if surface is not None:
            surface = intersection(surface, floor, grid_size=1e-6)
            surface_id = sha256(normalize(surface).wkb).hexdigest()
    return Footprint(frame, size, floor, identity, png, scan, unknown, surface, surface_id)

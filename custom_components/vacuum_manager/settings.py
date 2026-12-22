"""Parse local calibration and validate the live opt-in fields."""
import json
import math

from .const import CALIBRATION, EXPECTED_MAP, MAP_HEIGHT, MAP_WIDTH, PREVIEW, SINGLE_MAP


def _coordinates_valid(points):
    if not isinstance(points, list) or len(points) != 3:
        return False
    for side in ("map", "vacuum"):
        pairs = []
        for pair in points:
            coords = pair.get(side) if isinstance(pair, dict) else None
            if not isinstance(coords, dict):
                return False
            x, y = coords.get("x"), coords.get("y")
            if any(type(v) not in (int, float) or abs(v) > 10**8 or not math.isfinite(v) for v in (x, y)):
                return False
            pairs.append((x, y))
        a, b, c = pairs
        ux, uy = b[0] - a[0], b[1] - a[1]
        vx, vy = c[0] - a[0], c[1] - a[1]
        if abs(ux * vy - uy * vx) < 1e-6 * max(1, math.hypot(ux, uy) * math.hypot(vx, vy)):
            return False
    return True


def parse_calibration(text):
    if not text or not text.strip():
        return []
    if len(text) > 4096:
        raise ValueError("Calibration input is too long")
    points = json.loads(text)
    if not _coordinates_valid(points):
        raise ValueError("Expected three finite, noncollinear point pairs")
    return [{key: {axis: point[key][axis] for axis in ("x", "y")} for key in ("map", "vacuum")} for point in points]


def parse_options(user_input):
    """Empty calibration is allowed because the image may publish it itself."""
    result = {PREVIEW: user_input.get(PREVIEW, True), SINGLE_MAP: user_input.get(SINGLE_MAP, False)}
    try:
        result[CALIBRATION] = parse_calibration(user_input.get(CALIBRATION, ""))
    except (ValueError, TypeError):
        return None, {CALIBRATION: "invalid_calibration"}
    for field in (MAP_WIDTH, MAP_HEIGHT):
        text = user_input.get(field, "").strip()
        if text:
            if len(text) > 5 or not text.isascii() or not text.isdecimal() or not 0 < int(text) <= 20000:
                return None, {field: "invalid_dimension"}
            result[field] = int(text)
        elif result[PREVIEW] is False:
            return None, {field: "invalid_dimension"}
    name = user_input.get(EXPECTED_MAP, "").strip()
    if name:
        result[EXPECTED_MAP] = name
    return result, {}

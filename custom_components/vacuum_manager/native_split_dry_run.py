"""Describe a verified split in the wrapped wire format. No transport or writes."""
from math import isfinite

from shapely.errors import ShapelyError
from shapely.geometry import LineString

from .native_finite_cut import _robot_endpoints_mm, _stroke_from_robot_mm
from .space_plan import GRID


def split_dry_run(snap, layout, diagnostic, native):
    """Build a report from the fresh preflight result, never from user input."""
    def blocked(reason):
        return {'status': 'unavailable', 'reason': reason, 'sent': False}

    if layout.get('native_sync') == 'unconfirmed':
        return blocked('A prior robot write is still unconfirmed.')
    candidate = diagnostic.get('candidate')
    if not candidate or candidate.get('kind') != 'split':
        return blocked('The first-edit check did not pick a verified divide.')
    segments = candidate.get('segments') or []
    protected = {r['segment'] for r in diagnostic['segments'] if r['protected']}
    if len(segments) != 1 or type(segments[0]) is not int or segments[0] not in native or segments[0] in protected:
        return blocked('The preview does not identify one eligible native segment.')
    if candidate.get('detached_unresolved') != 0:
        return blocked('The preview has unresolved detached floor ownership.')
    flag = snap.get('flag')
    if type(flag) is not int or flag < 0:
        return blocked('The active Roborock map flag could not be verified.')
    trace = candidate.get('trace') or {}
    verification = candidate.get('verification')
    groups = candidate.get('groups') or []
    if (verification not in ('exact', 'grid') or len(groups) != 2 or not all(groups)
            or trace.get('stage') != 'rounded' or trace.get('reason') is not None):
        return blocked('The preview did not verify a rounded two-zone divide.')
    if verification == 'grid' and not (trace.get('grid_preview_verified') is True and all(
            (trace.get(key) or {}).get('status') == 'equivalent'
            for key in ('published_grid_comparison', 'grid_comparison'))):
        return blocked('Both floor-grid checks must pass on the scoped preview.')

    fp = snap['footprint']
    points = trace.get('endpoints') or []
    if len(points) != 2 or any(not isinstance(p, dict) or any(
            type(p.get(axis)) not in (int, float) or not isfinite(p[axis]) or not -GRID <= p[axis] <= limit+GRID
            for axis, limit in zip(('x', 'y'), fp.size, strict=True)) for p in points):
        return blocked('The verified endpoints are missing or outside the active map.')
    xy = [(p['x'], p['y']) for p in points]
    try:
        ends = _robot_endpoints_mm(LineString(xy), fp.frame)
        if ends is None or any(abs(observed-encoded) > GRID for p,q in zip(
                xy, _stroke_from_robot_mm(ends, fp.frame).coords, strict=True) for observed,encoded in zip(p,q, strict=True)):
            return blocked('The endpoints did not round-trip to the verified stroke.')
    except (ShapelyError, ValueError, OverflowError):
        return blocked('The active map transform could not encode the verified stroke.')

    metadata = getattr(snap['content'].map_data, 'additional_parameters', None)
    index = metadata.get('map_index') if isinstance(metadata, dict) else None
    segment = segments[0]
    return {'status': 'ready', 'sent': False, 'map_flag': flag,
            'map_index': index if type(index) is int else None,
            'published_revision': layout['revision'], 'segment': segment, 'verification': verification,
            'endpoints_mm': [list(p) for p in ends],
            # Wrapper confirmed in the public LocalRock 4351a7d encoder. This
            # is preview data only; dispatch requires a separate confirmed action.
            'payload': {'method': 'split_segment', 'params': {'data': [segment, *ends[0], *ends[1]], 'need_retry': 1}}}

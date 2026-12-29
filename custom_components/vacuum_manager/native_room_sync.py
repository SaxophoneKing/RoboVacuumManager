"""Opt-in native synchronization with an explicitly supported local writer.

The supplied Home Assistant V1 provider has map read-back, not a room writer.
A compatible local transport may install an async writer via WRITER_KEY. The
writer receives a verified single operation, never a user-provided RPC method.
"""
from asyncio import timeout
from collections import defaultdict
from hashlib import sha256

from shapely import difference, union_all
from shapely.geometry import LineString
from shapely.ops import split

from .native_boundary_plan import plan_boundaries
from .native_first_edit import first_edit_review
from .native_split_dry_run import split_dry_run
from .space_plan import GRID, already_synced, effective_spaces, matching_segments, native_shapes, to_robot
from .room_coverage import analyze, require_complete

WRITER_KEY = 'vacuum_manager.native_boundary_writer'


def _equals(a, b):
    return difference(a, b, grid_size=GRID).area == difference(b, a, grid_size=GRID).area == 0


def single_operation(shapes, native, fp):
    if already_synced(shapes, native) or not native:
        return None
    # Drop unchanged 1:1 areas. Never orchestrate a destructive sequence of
    # several writes or attempt to emulate a divider with a restriction.
    remaining = {k: shape for k, shape in shapes.items()}
    current = {key: shape for key, shape in native.items() if shape.area}
    for key, shape in shapes.items():
        matches = [seg for seg, existing in current.items() if _equals(existing, shape)]
        if len(matches) == 1:
            current.pop(matches[0])
            remaining.pop(key)
    if len(remaining) == 1 and len(current) == 2:
        a, b = current.values()
        if a.boundary.intersection(b.boundary).length and _equals(next(iter(remaining.values())), union_all([a, b])):
            return {'kind': 'merge', 'segments': sorted(current)}
    if len(remaining) != 2 or len(current) != 1:
        return None
    a, b = remaining.values()
    old = next(iter(current.values()))
    if old.geom_type != 'Polygon' or not _equals(old, union_all([a, b])):
        return None
    common = a.boundary.intersection(b.boundary)
    if common.geom_type != 'LineString' or len(common.coords) < 2:
        return None
    line = LineString([common.coords[0], common.coords[-1]])
    if line.length == 0 or not line.equals(common):
        return None
    pts = [[round(v) for v in c] for c in to_robot(line, fp.frame).coords]
    if pts[0] == pts[1] or any(not 0 <= n <= 65535 for p in pts for n in p):
        return None
    # Verify the integer endpoint line, extended infinitesimally to cross the
    # old outline, actually produces the two desired sides in this frame.
    left, top, _, height, scale = fp.frame
    (x0, y0), (x1, y1) = [((x / 50 - left) * scale, (height - 1 + top - y / 50) * scale) for x, y in pts]
    dx, dy = x1-x0, y1-y0
    candidate = LineString([(x0-dx*.001, y0-dy*.001), (x1+dx*.001, y1+dy*.001)])
    pieces = list(split(old, candidate).geoms)
    if len(pieces) == 2 and any(_equals(pieces[i], a) and _equals(pieces[1-i], b) for i in range(2)):
        return {'kind': 'split', 'segment': next(iter(current)), 'points': pts}
    return None


def published_preflight(snap, layout, areas, floors, observed_names):
    """Compare the published Spaces with the freshly read robot map; never write."""
    fp = snap['footprint']
    shapes = effective_spaces(fp, layout, areas, floors)
    native = {seg: shape for seg, shape in native_shapes(fp, snap['content']).items() if shape.area}
    names = {key: areas[key].name for key in shapes}
    plan = plan_boundaries(shapes, native, fp, names)
    candidate = single_operation(shapes, native, fp) if (
        plan['status'] == 'planned' and len(plan['steps']) == 1 and not plan['island_assumptions']) else None
    diagnostic = first_edit_review(shapes, native, fp, names)
    rows = []
    for key, name in sorted(names.items(), key=lambda item: (item[1].casefold(), item[0])):
        segments = matching_segments(shapes, native, [key])
        current = observed_names.get(segments[0]) if len(segments) == 1 else None
        rows.append({'area_name': name, 'segments': segments, 'current_name': current})
    return {'status': plan['status'], 'robot_count': plan['robot_count'], 'target_count': plan['target_count'],
            'steps': [{key: value for key, value in step.items() if key != 'lines'} for step in plan['steps']],
            'blockers': [{key: value for key, value in block.items() if key != 'polygons'} for block in plan['blockers']],
            'unsegmented': plan['unsegmented'], 'limited': plan['limited'],
            'area_matches': rows, 'one_edit_candidate': bool(candidate), 'revision': layout['revision'],
            'prior_write_unconfirmed': layout.get('native_sync') == 'unconfirmed', 'first_edit': diagnostic,
            'split_dry_run': split_dry_run(snap, layout, diagnostic, native)}


def _review(snap, layout, areas, floors, plan_operation):
    fp = snap['footprint']
    shapes = effective_spaces(fp, layout, areas, floors)
    native = native_shapes(fp, snap['content'])
    return already_synced(shapes, native), single_operation(shapes, native, fp) if plan_operation else None


def preview_native(snap, regions):
    """The same geometric check used at publish, without accessing any writer."""
    fp = snap['footprint']
    if fp.unresolved:
        raise ValueError('Refresh the map to remove unclassified cells before checking native boundaries.')
    coverage = analyze(fp.shape, regions)
    require_complete(coverage)
    groups = defaultdict(list)
    for region in coverage.regions:
        groups[region.area_id].append(region.shape)
    shapes = {key: union_all(parts, grid_size=GRID) for key, parts in groups.items()}
    native = native_shapes(fp, snap['content'])
    if already_synced(shapes, native):
        return {'status': 'synced'}
    operation = single_operation(shapes, native, fp)
    if operation is None:
        return {'status': 'not_representable'}
    return {'status': 'representable', 'operation': operation}


async def sync_after_publish(hass, store, layout, snap, connection, msg):
    """Persist uncertainty before writing; clear it only after fresh map verification."""
    requested = msg.get('sync_native', False)
    pending = layout.get('native_sync') == 'unconfirmed'
    if not requested and not pending:
        return 'not_requested'
    # Local imports keep the editor's geometry and standalone tests independent.
    from homeassistant.auth.permissions.const import POLICY_CONTROL
    from .const import DOMAIN, PREVIEW
    from .room_api import _choices, _context, _same_frame, _snapshot, _source
    from .space_api import _refresh_map

    writer = hass.data.get(WRITER_KEY)
    selected = snap['selected']
    writable = (requested and not pending and not hass.data[DOMAIN].options.get(PREVIEW, True)
                and callable(writer) and connection.user.permissions.check_entity(selected.entity_id, POLICY_CONTROL))
    attempted = False
    try:
        # A requested write or previously uncertain result requires a new read.
        if writable or pending:
            await _refresh_map(hass, snap)
            ctx, entry, uid = _context(hass, connection)
            fresh = await _snapshot(hass, ctx, entry, uid)
            if entry != selected or fresh['flag'] != snap['flag'] or not _same_frame(fresh, layout) or fresh['footprint'].identity != layout['footprint']:
                return 'unconfirmed' if pending else 'map_changed'
            snap = fresh
        areas, floors = _choices(hass)
        matched, operation = await hass.async_add_executor_job(_review, snap, layout, areas, floors, writable)
        _source(hass, snap)
        if matched:
            return 'synced'
        if pending:
            # Only a fresh, compatible map read can make zoned fallback eligible.
            return 'local_after_readback'
        if hass.data[DOMAIN].options.get(PREVIEW, True):
            return 'preview_only'
        if not callable(writer):
            return 'writer_unavailable'
        if not writable:
            return 'not_allowed'
        if operation is None:
            return 'not_representable'
        state = hass.states.get(selected.entity_id)
        if not state or state.state not in ('idle', 'docked'):
            return 'robot_busy'
        await store.async_save({**layout, 'native_sync': 'unconfirmed'})
        layout['native_sync'] = 'unconfirmed'
        attempted = True
        ctx, entry, uid = _context(hass, connection)
        if (entry != selected or uid != snap['image_uid']
                or ctx['legacy_signature'] != layout['space_calibration']):
            return 'map_changed'
        _source(hass, snap)
        current_state = hass.states.get(selected.entity_id)
        if (not current_state or current_state.state not in ('idle', 'docked')
                or hass.data[DOMAIN].options.get(PREVIEW, True)):
            return 'not_allowed'
        before = sha256(snap['content'].raw_api_response).hexdigest()
        uncertain = False
        try:
            async with timeout(15):
                await writer(entity_id=selected.entity_id, map_flag=snap['flag'], operation=operation,
                             frame_digest=before, context=connection.context(msg))
        except Exception:
            # A timeout or partial success is not evidence of failure. No retry.
            uncertain = True
        await _refresh_map(hass, snap)
        ctx, entry, uid = _context(hass, connection)
        fresh = await _snapshot(hass, ctx, entry, uid)
        if entry != selected or fresh['flag'] != snap['flag'] or not _same_frame(fresh, layout) or fresh['footprint'].identity != layout['footprint']:
            return 'unconfirmed'
        matched, _ = await hass.async_add_executor_job(_review, fresh, layout, areas, floors, False)
        _source(hass, fresh)
        return 'synced' if matched else ('unconfirmed' if uncertain else 'local_after_readback')
    except Exception:
        return 'unconfirmed' if attempted or pending else 'readback_unavailable'

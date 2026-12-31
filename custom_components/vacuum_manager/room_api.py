"""Administrator room editor backed by the cached Roborock map and local storage."""
from asyncio import Lock, sleep, timeout
from base64 import b64encode
from dataclasses import asdict
import hashlib
import json
import logging

import probatio as vol

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er, floor_registry as fr
from homeassistant.helpers.storage import Store

from ._release import BUILD_ID
from .const import CALIBRATION, DOMAIN, EXPECTED_MAP, MAP_UID, UPSTREAM, VACUUM_UID
from .discovery import discover, map_entries, matching_device_entries, robovac_entries
from .native_area_links import _native, adopt_outline, inspect_links
from .native_division_review import review_divisions
from .native_divide_test import BASELINE_KEY, CONFIRM, TEST_KEY, divide_baseline, journal_baseline, verify_divide
from .native_map_diagnostics import describe_native_map
from .native_witness_divide import (WITNESS_CONFIRM, WITNESS_KEY, prepare_witness_divide,
                                    verify_witness_divide, witness_journal)
from .native_room_sync import WRITER_KEY, preview_native, published_preflight, sync_after_publish
from .roborock_footprint import check_versions, read_footprint, select_active_map, select_v1_coordinator
from .roborock_lan_probe import LanProbeResult, load_bindings, probe_lan_status
from .roborock_lan_split import connected_split_port, send_lan_split
from .robot_room_draft import (
    prepare_assigned as prepare_robot_assignments,
    preview_detached_transfer,
    prepare_save as prepare_robot_draft, preview as preview_robot_draft,
    seed as seed_robot_draft, verified as verify_robot_draft,
)
from .room_layout import shape_rings
from .room_operations import check_publish, check_trace, describe, request_regions, resolve, review_edit, surface_edit
from .room_recovery import build_repaired_draft
from .settings import _coordinates_valid

_KEY = f"{DOMAIN}.room_editor"
_DRAFT_KEY = f"{DOMAIN}.robot_room_draft"
_LAN_RPC_KEY = f"{DOMAIN}.lan_rpc"
_DIAGNOSTIC_KEY = f"{DOMAIN}.native_diagnostics"
_WITNESS_STORE = f"{DOMAIN}.{WITNESS_KEY}"
LIVE_DIVIDE_ENABLED = False
_DIAGNOSTIC_SECONDS = 28
_NATIVE_REFRESH_SECONDS = 20
_LOGGER = logging.getLogger(__name__)


def setup_room_api(hass):
    hass.data[_KEY] = (Store(hass, 1, _KEY), Lock())
    hass.data[_DRAFT_KEY] = (Store(hass, 1, _DRAFT_KEY), Lock())
    hass.data[_LAN_RPC_KEY] = Lock()
    hass.data[_DIAGNOSTIC_KEY] = Lock()
    hass.data[_WITNESS_STORE] = Store(hass, 1, _WITNESS_STORE)
    # Retire the legacy tracing/adoption and native-publish WebSocket routes.
    websocket_api.async_register_command(hass, robot_room_draft)
    websocket_api.async_register_command(hass, native_map_diagnostics)
    websocket_api.async_register_command(hass, native_witness_divide)
    websocket_api.async_register_command(hass, save_repair_draft)
    websocket_api.async_register_command(hass, check_lan_session)
    websocket_api.async_register_command(hass, test_lan_rpc)


def _context(hass, connection):
    return _binding_context(hass, connection.user)


def _binding_context(hass, user):
    loaded = hass.data.get(DOMAIN)
    entry = hass.config_entries.async_get_entry(loaded.entry_id) if loaded else None
    if not entry:
        raise ValueError("Configure Vacuum Manager before opening the room editor.")
    reg = er.async_get(hass)
    vacuum_uid, image_uid = entry.data[VACUUM_UID], entry.data[MAP_UID]
    vacuum = reg.async_get_entity_id("vacuum", UPSTREAM, vacuum_uid)
    image = reg.async_get_entity_id("image", UPSTREAM, image_uid)
    selected = reg.async_get(vacuum) if vacuum else None
    entries = reg.entities.values()
    if not selected or not robovac_entries([selected]) or image not in {e.entity_id for e in map_entries(selected, entries)}:
        raise ValueError("The configured vacuum or its map image is no longer available.")
    if user is not None and not all(user.permissions.check_entity(eid, POLICY_READ) for eid in (vacuum, image)):
        raise ValueError("You cannot read the configured vacuum and map.")
    state = hass.states.get(image)
    if not state or state.state in ("unavailable", "unknown") or not state.attributes.get("entity_picture"):
        raise ValueError("Wait until the configured Roborock map image is available, then reload the editor.")
    active_id = discover(matching_device_entries(selected, entries), vacuum.partition(".")[2]).get("active_map")
    if active_id and user is not None and not user.permissions.check_entity(active_id, POLICY_READ):
        raise ValueError("You cannot read the vacuum’s active map selection.")
    active_state = hass.states.get(active_id) if active_id else None
    active = active_state.state if active_state and active_state.state not in ("unknown", "unavailable") else None
    expected = entry.options.get(EXPECTED_MAP)
    if expected and active_id and active != expected:
        raise ValueError("Select the configured map on the vacuum and reload the editor.")
    calibration = state.attributes.get("calibration_points")
    if not _coordinates_valid(calibration):
        calibration = entry.options.get(CALIBRATION)
    points = [[rec[side][axis] for side in ("map", "vacuum") for axis in ("x", "y")]
              for rec in calibration] if _coordinates_valid(calibration) else None
    # Only local, stable map identity goes into storage. Never store image URLs, tokens or image bytes.
    signature = hashlib.sha256(json.dumps([vacuum_uid, image_uid, active, points], separators=(",", ":")).encode()).hexdigest()
    return {"legacy_signature": signature, "map_entity": image, "active_map": active}, selected, image_uid


def _choices(hass):
    areas = {area.id: area for area in ar.async_get(hass).async_list_areas()}
    floors = {floor.floor_id: floor for floor in fr.async_get(hass).async_list_floors()}
    return areas, floors


def _area_catalog(areas, floors):
    return {"areas": [{"id": a.id, "name": a.name, "floor_id": a.floor_id} for a in areas.values()],
            "floors": [{"id": f.floor_id, "name": f.name} for f in floors.values()]}


def _result(hass, context, layout):
    if layout and BASELINE_KEY in layout:
        layout = {k: v for k, v in layout.items() if k != BASELINE_KEY}
    return {**context, "build_id": BUILD_ID, "layout": layout, **_area_catalog(*_choices(hass))}


def _upstream(hass, selected):
    config = hass.config_entries.async_get_entry(selected.config_entry_id) if selected.config_entry_id else None
    device = dr.async_get(hass).async_get(selected.device_id)
    if (not config or config.domain != UPSTREAM or not device
            or config.entry_id not in device.config_entries):
        raise ValueError("The configured Roborock device or configuration is no longer available.")
    runtime = getattr(config, "runtime_data", None)
    return runtime, device.identifiers


def _current(hass, selected, image_uid):
    return select_active_map(*_upstream(hass, selected), image_uid)


def _read(content):
    check_versions()
    return read_footprint(content)


def _source(hass, snapshot):
    flag, content = _current(hass, snapshot["selected"], snapshot["image_uid"])
    if flag != snapshot["flag"] or content is not snapshot["content"]:
        raise ValueError("The robot map updated during this edit. Retry or reload the room editor.")


async def _snapshot(hass, context, selected, image_uid):
    flag, content = _current(hass, selected, image_uid)
    fp = await hass.async_add_executor_job(_read, content)
    signature = hashlib.sha256(json.dumps([selected.config_entry_id, selected.unique_id, image_uid, flag, *fp.frame],
                                          separators=(",", ":")).encode()).hexdigest()
    result = {"selected": selected, "image_uid": image_uid, "flag": flag,
              "content": content, "footprint": fp, "context": {**context, "signature": signature}}
    _source(hass, result)
    return result


def _binding_valid(snapshot, old, msg):
    fp = snapshot["footprint"]
    ctx = snapshot["context"]
    if msg["signature"] != ctx["signature"] or msg["footprint"] != fp.identity:
        raise ValueError("The robot map or traversable footprint changed. Reload before continuing.")
    if msg["revision"] != old.get("revision", 0):
        raise ValueError("Someone published a newer layout. Reload before continuing.")
    if old and not _same_frame(snapshot, old) and not msg.get("replace_layout"):
        raise ValueError("The saved layout is bound to another map or transform. Start a replacement draft first.")


def _same_frame(snapshot, layout):
    ctx = snapshot["context"]
    signature = ctx["signature"] if layout.get("schema") in (2, 3) else ctx["legacy_signature"]
    return layout.get("signature") == signature and layout.get("size") == list(snapshot["footprint"].size)


def _saved_ids(layout):
    return frozenset(r["id"] for r in layout.get("regions", ()))


def _draft(fp, msg, areas, floors, retain_empty=()):
    action = msg["action"]
    regions, plans = request_regions(fp.size, msg["regions"], msg["new_rooms"], areas, floors,
                                     keep_unused_plans=action == "resolve")
    if action in ("analyze", "trace"):
        if action == "trace":
            check_trace(fp, regions, msg.get("first"))
        return describe(fp, regions, areas, plans, retain_empty=retain_empty)
    if action == "resolve":
        return resolve(fp, regions, plans, areas, msg.get("issue"), msg.get("target_region"),
                       msg.get("target_area"), msg.get("new_id"), retain_empty=retain_empty)
    if action in ("surface_find", "surface_apply"):
        manual = msg.get("surface_manual", False)
        if not manual and msg.get("surface_id") != fp.surface_id:
            raise ValueError("The surface scan changed. Refresh map before checking again.")
        if action == "surface_apply" and not msg.get("surface_hint"):
            raise ValueError("Select a surface alignment to apply.")
        return surface_edit(fp, regions, areas, plans, msg.get("surface_hint") if action == "surface_apply" else None,
                            retain_empty=retain_empty, picked=msg.get("surface_pick"),
                            mode=msg.get("surface_shape", "auto"), corners=msg.get("surface_corners", 1),
                            target=msg.get("surface_target"), manual=manual, points=msg.get("points", ()))
    if action in ("divide", "merge"):
        return review_edit(fp, regions, action, msg.get("first"), msg.get("other"), msg.get("points"))
    raise ValueError("Unknown room draft action.")


def _initial_view(fp, layout, stale, areas, floors):
    regions, plans = request_regions(fp.size, [] if stale or not layout else layout["regions"], [], areas, floors,
                                     allow_missing=True)
    coverage = describe(fp, regions, areas, plans, retain_empty=_saved_ids(layout or {}) if not stale else ())
    return {"size": list(fp.size), "identity": fp.identity, "unresolved": fp.unresolved,
            "scan": fp.scan, "unknown": fp.unknown, "surface_id": fp.surface_id,
            "image": b64encode(fp.png).decode("ascii"), "outline": shape_rings(fp.shape), **coverage}


def _publish_plan(fp, msg, areas, floors, retain_empty=()):
    regions, plans = request_regions(fp.size, msg["regions"], msg["new_rooms"], areas, floors)
    # Only previously published IDs can retain dormant outlines, and not if
    # a request tries to attach a not-yet-created Area to one of them.
    retain_empty = {r.id for r in regions if r.id in retain_empty and r.area_id in areas}
    intent, effective_ids = check_publish(fp, regions, retain_empty=retain_empty)
    used = {r["area_id"] for r in intent if r["id"] in effective_ids}
    return intent, {key: val for key, val in plans.items() if key in used}


def _send_error(connection, msg, error):
    if not isinstance(error, ValueError):
        # Upstream exceptions may contain device details or raw bytes; never
        # expose them in the editor or add them to HA's logs from this path.
        _LOGGER.warning("Room editor operation failed (%s)", type(error).__name__)
    connection.send_error(msg["id"], "invalid_layout", str(error) if isinstance(error, ValueError)
                          else "The room editor could not verify this operation. Check the Home Assistant log.")


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/room_layout/get"})
@websocket_api.require_admin
@websocket_api.async_response
async def get_room_layout(hass, connection, msg):
    store, lock = hass.data[_KEY]
    try:
        async with lock:
            layout = await store.async_load()
            context, selected, image_uid = _context(hass, connection)
            result = _result(hass, context, layout)
            try:
                snapshot = await _snapshot(hass, context, selected, image_uid)
                stale = bool(layout and not _same_frame(snapshot, layout))
                areas, floors = _choices(hass)
                view = await hass.async_add_executor_job(_initial_view, snapshot["footprint"], layout, stale, areas, floors)
                _source(hass, snapshot)
                result.update(snapshot["context"], source=view, stale=stale)
            except ValueError as err:
                result.update(source=None, source_error=str(err))
    except Exception as err:
        _send_error(connection, msg, err)
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/room_layout/native_links",
                                  vol.Optional("plan_boundaries", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
async def get_native_links(hass, connection, msg):
    store, lock = hass.data[_KEY]
    try:
        async with lock:
            layout = await store.async_load() or {}
            binding = _context(hass, connection)
            context, selected, image_uid = binding
            snap = await _snapshot(hass, context, selected, image_uid)
            fp = snap["footprint"]
            if not layout.get("regions"):
                status = "not_published"
            elif not _same_frame(snap, layout) or layout.get("footprint") != fp.identity:
                status = "map_changed"
            elif layout.get("native_sync") == "unconfirmed":
                status = "unconfirmed"
            elif layout.get("space_calibration") != snap["context"]["legacy_signature"]:
                status = "calibration_changed"
            else:
                status = "current"
            areas, floors = _choices(hass)
            result = await hass.async_add_executor_job(inspect_links, snap, layout, areas, floors, status,
                                                       msg.get("plan_boundaries", False))
            _source(hass, snap)
            result.update(footprint=fp.identity, signature=snap["context"]["signature"],
                          revision=layout.get("revision", 0), writer_available=callable(hass.data.get(WRITER_KEY)))
    except Exception as err:
        _send_error(connection, msg, err)
        return
    connection.send_result(msg["id"], result)


_COMMON = {
    vol.Required("signature"): str,
    vol.Required("footprint"): str,
    vol.Required("revision"): int,
    vol.Required("regions"): list,
    vol.Required("new_rooms"): list,
    vol.Optional("replace_layout", default=False): bool,
}


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/room_layout/draft",
    **_COMMON,
    vol.Required("action"): str,
    vol.Optional("issue"): str,
    vol.Optional("target_region"): str,
    vol.Optional("target_area"): str,
    vol.Optional("new_id"): str,
    vol.Optional("first"): str,
    vol.Optional("other"): str,
    vol.Optional("points"): list,
    vol.Optional("surface_id"): str,
    vol.Optional("surface_hint"): str,
    vol.Optional("surface_pick"): list,
    vol.Optional("surface_shape"): str,
    vol.Optional("surface_corners"): int,
    vol.Optional("surface_target"): str,
    vol.Optional("surface_manual"): bool,
    vol.Optional("native_segment"): int,
    vol.Optional("native_outline_key"): str,
    vol.Optional("division_choice"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def edit_room_layout(hass, connection, msg):
    store, lock = hass.data[_KEY]
    try:
        async with lock:
            old = await store.async_load() or {}
            context, selected, image_uid = _context(hass, connection)
            snapshot = await _snapshot(hass, context, selected, image_uid)
            _binding_valid(snapshot, old, msg)
            areas, floors = _choices(hass)
            retain_empty = _saved_ids(old) if old and _same_frame(snapshot, old) and not msg.get("replace_layout") else ()
            if msg['action'] == 'native_preview':
                def review():
                    regions, _ = request_regions(snapshot['footprint'].size, msg['regions'], msg['new_rooms'], areas, floors)
                    return preview_native(snapshot, regions)

                result = await hass.async_add_executor_job(review)
                result['writer_available'] = callable(hass.data.get(WRITER_KEY))
            elif msg['action'] in ('division_review', 'division_apply'):
                def reconcile():
                    return review_divisions(snapshot, msg, areas, floors, _native(snapshot), retain_empty)

                result = await hass.async_add_executor_job(reconcile)
            elif msg['action'] == 'native_adopt':
                result = await hass.async_add_executor_job(adopt_outline, snapshot, msg, areas, floors, retain_empty)
            else:
                result = await hass.async_add_executor_job(_draft, snapshot["footprint"], msg, areas, floors, retain_empty)
            _source(hass, snapshot)
    except Exception as err:
        _send_error(connection, msg, err)
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/room_layout/save", **_COMMON,
                                  vol.Optional("sync_native", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
async def save_room_layout(hass, connection, msg):
    store, lock = hass.data[_KEY]
    created = {}
    try:
        async with lock:
            old = await store.async_load() or {}
            context, selected, image_uid = _context(hass, connection)
            snapshot = await _snapshot(hass, context, selected, image_uid)
            _binding_valid(snapshot, old, msg)
            fp = snapshot["footprint"]
            areas, floors = _choices(hass)
            retain_empty = _saved_ids(old) if old and _same_frame(snapshot, old) and not msg.get("replace_layout") else ()
            regions, plans = await hass.async_add_executor_job(_publish_plan, fp, msg, areas, floors, retain_empty)
            latest_context, latest_device, latest_image_uid = _context(hass, connection)
            if (latest_context != context or latest_device != selected or latest_image_uid != image_uid):
                raise ValueError("The room editor's map binding changed before publishing. Reload first.")
            _source(hass, snapshot)
            if _choices(hass) != (areas, floors):
                raise ValueError("Areas or floors changed during review. Reload before publishing.")
            registry = ar.async_get(hass)
            for ref, fields in plans.items():
                created[ref] = registry.async_create(**fields).id
            for region in regions:
                region["area_id"] = created.get(region["area_id"], region["area_id"])
            layout = {"schema": 3, "signature": snapshot["context"]["signature"], "size": list(fp.size),
                      "footprint": fp.identity, "regions": regions, "revision": old.get("revision", 0) + 1,
                      "space_calibration": snapshot["context"]["legacy_signature"],
                      "native_sync": old.get("native_sync", "not_requested") if old.get("native_sync") == "unconfirmed" else "not_requested"}
            await store.async_save(layout)
            sync = await sync_after_publish(hass, store, layout, snapshot, connection, msg)
            if sync != layout["native_sync"]:
                updated = {**layout, "native_sync": sync}
                try:
                    await store.async_save(updated)
                except Exception:
                    _LOGGER.warning("The Space layout was saved but its native synchronization status could not be saved")
                else:
                    layout = updated
            result = _result(hass, snapshot["context"], layout)
    except Exception as err:
        if created:
            connection.send_error(msg["id"], "invalid_layout",
                                  "The layout was not confirmed. Some new Areas may have been created; reload before retrying.")
        else:
            _send_error(connection, msg, err)
        return
    connection.send_result(msg["id"], result)


def _from_draft(layout, saved):
    return bool(saved and layout.get('robot_draft_revision') == saved.get('revision') and
                layout.get('signature') == saved.get('signature') and layout.get('footprint') == saved.get('footprint'))


def _draft_geometry(regions):
    return [{**r, 'area_id': None} for r in regions]


async def _publish_robot_draft(hass, connection, msg, saved, snap, binding):
    """Publish only the saved, reviewed revision; never call a robot writer."""
    fp, ctx = snap['footprint'], snap['context']
    if not saved or saved.get('signature') != ctx['signature'] or saved.get('footprint') != fp.identity:
        raise ValueError('Save the draft against the current map before publishing.')
    store, lock = hass.data[_KEY]
    async with lock:
        old = await store.async_load() or {}
        if old.get('revision', 0) != msg.get('published_revision'):
            raise ValueError('Someone published a newer layout. Reload before publishing.')
        if _from_draft(old, saved):
            raise ValueError('This draft is already the published layout.')
        areas, floors = _choices(hass)
        regions, plans = await hass.async_add_executor_job(
            _check_robot_publish, fp, saved, areas, floors)
        if _context(hass, connection) != binding:
            raise ValueError('The room editor’s map binding changed. Reload before publishing.')
        _source(hass, snap)
        if _choices(hass) != (areas, floors):
            raise ValueError('Areas or floors changed during review. Reload before publishing.')
        created = {}
        try:
            if plans:
                registry = ar.async_get(hass)
                for ref, fields in plans.items():
                    created[ref] = registry.async_create(**fields).id
            for room in regions:
                room['area_id'] = created.get(room['area_id'], room['area_id'])
            layout = {'schema': 3, 'signature': ctx['signature'], 'size': list(fp.size),
                      'footprint': fp.identity, 'regions': regions, 'revision': old.get('revision', 0) + 1,
                      'space_calibration': ctx['legacy_signature'], 'robot_draft_revision': saved['revision'],
                      'native_sync': 'unconfirmed' if old.get('native_sync') == 'unconfirmed' else 'not_requested',
                      **{key: old[key] for key in (TEST_KEY, BASELINE_KEY) if key in old}}
            await store.async_save(layout)
        except Exception:
            if created:
                raise ValueError('Publish was not confirmed. Some new Areas may have been created. Reload and select any existing Areas before retrying.') from None
            raise
    return {'regions': regions, 'new_rooms': [], 'published_revision': layout['revision'],
            'published': True, 'native_sync': layout['native_sync'], TEST_KEY: layout.get(TEST_KEY),
            **_area_catalog(*_choices(hass))}


def _reported_room_names(records):
    """Names from Core's active-map room table, never inferred from segment IDs."""
    names, seen = {}, set()
    for room in records or ():
        key, name = getattr(room, 'segment_id', None), getattr(room, 'raw_name', None)
        if type(key) is not int:
            continue
        if key in seen:
            names.pop(key, None)
        elif isinstance(name, str) and name.strip() and len(name) <= 128:
            names[key] = name
        seen.add(key)
    return names


async def _fresh_native_review(hass, connection, msg, snap, binding, layout):
    # Use Core's normal read path. It does not send an edit or select a floor
    # once discovery is complete. The Divide write itself is direct LAN only.
    from .space_api import _coordinator, _refresh_map

    if not layout.get('regions'):
        raise ValueError('Publish a local layout before checking native sync.')
    if layout.get('revision') != msg.get('published_revision'):
        raise ValueError('The published layout changed. Reload before checking native sync.')
    await _refresh_map(hass, snap)
    fresh_binding = _context(hass, connection)
    if fresh_binding != binding:
        raise ValueError('The configured robot, active map, or calibration changed. Reload before checking sync.')
    fresh = await _snapshot(hass, *fresh_binding)
    if (fresh['flag'] != snap['flag'] or not _same_frame(fresh, layout)
            or layout.get('footprint') != fresh['footprint'].identity
            or layout.get('space_calibration') != fresh['context']['legacy_signature']):
        raise ValueError('The refreshed map or footprint no longer matches the published layout. No Divide was sent.')
    coord = _coordinator(hass, fresh['selected'])
    observed = _reported_room_names(getattr(coord.properties_api.home, 'current_rooms', ()))
    areas, floors = _choices(hass)

    def review():
        report = published_preflight(fresh, layout, areas, floors, observed)
        return report, divide_baseline(fresh, layout, areas, floors, report)

    report, baseline = await hass.async_add_executor_job(review)
    if _context(hass, connection) != binding or _choices(hass) != (areas, floors):
        raise ValueError('The binding or Area catalog changed during the sync check. Reload and try again.')
    _source(hass, fresh)
    report[TEST_KEY] = layout.get(TEST_KEY)
    report['divide_test_stamp'] = baseline.stamp if baseline else None
    return report, baseline, fresh, coord, areas, floors


async def _native_preflight(hass, connection, msg, snap, binding):
    store, lock = hass.data[_KEY]
    async with lock:
        layout = await store.async_load() or {}
        report, *_ = await _fresh_native_review(hass, connection, msg, snap, binding, layout)
    return report


def _docked(hass, selected):
    return getattr(hass.states.get(selected.entity_id), 'state', None) == 'docked'


async def _read_divide_result(hass, connection, fresh, baseline, dry, binding):
    from .space_api import _refresh_map

    # Read only; a save may not appear on the first refresh. Never issue a
    # second write, including if the write reply timed out or was refused.
    outcome = {'state': 'unavailable'}
    rank = {'unavailable': 0, 'unchanged': 1, 'unexpected': 2, 'footprint_changed': 3, 'split_observed': 4}
    snapshot = fresh
    for delay in (1, 3):
        await sleep(delay)
        try:
            if _context(hass, connection) != binding:
                return {'state': 'map_changed'}
            await _refresh_map(hass, snapshot)
            if _context(hass, connection) != binding:
                return {'state': 'map_changed'}
            snapshot = await _snapshot(hass, *binding)
            check = await hass.async_add_executor_job(verify_divide, fresh, snapshot, baseline, dry)
            _source(hass, snapshot)
            if _context(hass, connection) != binding:
                return {'state': 'map_changed'}
            if check['state'] in ('verified', 'map_changed'):
                return check
            # Preserve evidence of a changed partition. If a later read
            # conflicts, never let the earlier split observation clear sync.
            if rank[check['state']] >= rank[outcome['state']]:
                outcome = check
        except Exception:
            continue
    return outcome


async def _test_native_divide(hass, connection, msg, saved, snap, binding):
    if msg.get('build_id') != BUILD_ID or msg.get('confirmation') != CONFIRM:
        raise ValueError('Reload the editor and explicitly confirm the one-time Divide test. No Divide was sent.')
    store, lock = hass.data[_KEY]
    lan_lock = hass.data[_LAN_RPC_KEY]
    if lan_lock.locked():
        raise ValueError('Another LAN operation is running. No Divide was sent.')
    async with lan_lock, lock:
        layout = await store.async_load() or {}
        if layout.get(TEST_KEY):
            raise ValueError('This installation already recorded a Divide test. No second Divide will be sent.')
        if not _from_draft(layout, saved) or not _docked(hass, snap['selected']):
            raise ValueError('The current draft must be published and the vacuum docked. No Divide was sent.')
        report, baseline, fresh, coord, areas, floors = await _fresh_native_review(
            hass, connection, msg, snap, binding, layout)
        dry = report['split_dry_run']
        if baseline is None or msg.get('divide_test_stamp') != baseline.stamp:
            raise ValueError('The verified candidate changed or is unavailable. Run Check native sync again. No Divide was sent.')
        api = await hass.async_add_executor_job(load_bindings)
        device = coord.device
        session = connected_split_port(device, api)
        if session is None or (await probe_lan_status(device, api, require_docked=True)).state != 'matched':
            raise ValueError('The docked vacuum did not confirm direct LAN status. No Divide was sent.')

        def guard():
            if (_context(hass, connection) != binding or not _docked(hass, fresh['selected'])
                    or _choices(hass) != (areas, floors)
                    or select_v1_coordinator(*_upstream(hass, fresh['selected'])) is not coord
                    or coord.device is not device):
                return False
            _source(hass, fresh)
            return True

        evidence = await hass.async_add_executor_job(journal_baseline, fresh, baseline, dry)
        if not session[2]() or not guard():
            raise ValueError('The robot, map or direct session changed. No Divide was sent.')
        # Durably reserve the attempt before the socket call. A restart,
        # cancellation or lost browser reply cannot arm a duplicate send.
        pending = {BASELINE_KEY: evidence, 'native_sync': 'unconfirmed',
                   TEST_KEY: {'state': 'pending', 'published_revision': dry['published_revision'],
                              'segment': dry['segment']}}
        await store.async_save({**layout, **pending})
        result, attempts, request_id = await send_lan_split(session, api, dry, guard)
        if not attempts and result.status == 'not_sent':
            await store.async_save(layout)
            return {**asdict(result), 'send_attempts': 0, 'readback': {'state': 'not_needed'}}
        readback = await _read_divide_result(hass, connection, fresh, baseline, dry, binding)
        receipt = {**asdict(result), 'state': 'complete', 'send_attempts': attempts, 'request_id': request_id,
                   'published_revision': dry['published_revision'], 'segment': dry['segment'], 'readback': readback}
        resolved = (readback['state'] == 'verified' or
                    (result.status == 'refused' and not result.retry_ack_seen and readback['state'] == 'unchanged'))
        await store.async_save({**layout, BASELINE_KEY: evidence, TEST_KEY: receipt,
                                'native_sync': layout.get('native_sync', 'not_requested') if resolved else 'unconfirmed'})
        return receipt


async def _refresh_diagnostic_snapshot(hass, connection, binding):
    _, selected, _ = binding
    check_versions()
    coord = select_v1_coordinator(*_upstream(hass, selected))
    home = coord.properties_api.home
    before = dict(home.home_map_content or {})
    refreshed, warning = False, None
    if getattr(home, '_discovery_completed', False) is not True:
        warning = 'Core map discovery is not complete. No refresh was requested.'
    else:
        try:
            async with timeout(_NATIVE_REFRESH_SECONDS):
                # In the pinned HomeTrait, refresh() checks discovery state
                # before its first await. Call it directly: the coordinator's
                # update_map() invokes discovery, which can load other floors.
                await home.refresh()
        except TimeoutError:
            warning = 'Core did not complete an active-map refresh before the timeout.'
        except Exception:
            warning = 'Core could not refresh the active map or room table.'
        else:
            refreshed = True
    if _context(hass, connection) != binding or select_v1_coordinator(*_upstream(hass, selected)) is not coord:
        raise ValueError('The configured map or vacuum changed during diagnostics. No report was returned.')
    try:
        snap = await _snapshot(hass, *binding)
    except ValueError as err:
        if warning:
            raise ValueError(f'{warning} No confirmed active cached map was available: {err}') from None
        raise
    freshness = 'refreshed' if refreshed and snap['content'] is not before.get(snap['flag']) else 'cached'
    if freshness == 'cached' and warning is None:
        warning = 'Core returned no replacement active-map snapshot.'
    return snap, freshness, warning, coord


async def _witness_readback(hass, connection, before, run, binding, coord):
    evidence = {'state': 'unavailable'}
    # These are only reads. Stop at the first changed partition, even if it
    # is wrong; do not look for a later snapshot that might pass by chance.
    for delay in (1, 3):
        await sleep(delay)
        try:
            if _context(hass, connection) != binding:
                return {'state': 'map_changed'}
            after, freshness, _, current = await _refresh_diagnostic_snapshot(hass, connection, binding)
            if current is not coord or after['flag'] != before['flag']:
                return {'state': 'map_changed'}
            if freshness != 'refreshed' or after['content'] is before['content']:
                continue
            check = await hass.async_add_executor_job(verify_witness_divide, before, after, run)
            _source(hass, after)
            if _context(hass, connection) != binding:
                return {'state': 'map_changed'}
            if check['state'] not in ('unchanged', 'unavailable'):
                return check
            if check['state'] == 'unchanged' or evidence['state'] != 'unchanged':
                evidence = check
        except Exception:
            continue
    return evidence


async def _run_witness_divide(hass, connection, msg, saved, published, journal_store):
    dispatch = msg['action'] == 'send'
    if dispatch and (msg.get('confirmation') != WITNESS_CONFIRM or not msg.get('stamp')):
        raise ValueError('Review the cut and explicitly confirm one Divide. No Divide was sent.')
    binding = _context(hass, connection)
    snap, freshness, warning, coord = await _refresh_diagnostic_snapshot(hass, connection, binding)
    if freshness != 'refreshed':
        raise ValueError(f'A fresh native map is required. No Divide was sent. {warning or "Refresh and review again."}')
    if (msg['revision'] != saved.get('revision') or msg['signature'] != snap['context']['signature']
            or msg['footprint'] != snap['footprint'].identity):
        raise ValueError('The saved draft revision, map frame, or footprint changed. Reload. No Divide was sent.')
    areas, floors = _choices(hass)
    run = await hass.async_add_executor_job(prepare_witness_divide, snap, saved, published, areas,
                                            msg['zone'], msg['point'])
    device = coord.device

    def guard(*, docked=True):
        if (_context(hass, connection) != binding or docked and not _docked(hass, snap['selected'])
                or _choices(hass) != (areas, floors)
                or select_v1_coordinator(*_upstream(hass, snap['selected'])) is not coord
                or coord.device is not device):
            return False
        _source(hass, snap)
        return True

    if not dispatch:
        if not guard(docked=False):
            raise ValueError('The robot, map, or Area catalog changed. Review again.')
        return run.preview
    if msg['stamp'] != run.preview['stamp']:
        raise ValueError('The exact Divide or marked piece changed. Review again. No Divide was sent.')
    if not guard():
        raise ValueError('The robot must stay docked with the same map and Area assignments. No Divide was sent.')
    api = await hass.async_add_executor_job(load_bindings)
    session = connected_split_port(device, api)
    if not session or (await probe_lan_status(device, api, require_docked=True)).state != 'matched':
        raise ValueError('A docked vacuum did not confirm direct LAN status. No Divide was sent.')
    evidence = await hass.async_add_executor_job(witness_journal, snap, run)
    if not session[2]() or not guard():
        raise ValueError('The docked robot, map or LAN session changed. No Divide was sent.')
    summary = {key: run.preview[key] for key in ('draft_revision', 'segment', 'endpoints_mm', 'map_flag', 'map_index')}
    pending = {**summary, 'state': 'pending'}
    # Independent journal. Never overwrite the historical receipt, publish a
    # target, change Space Cleaning gates, or reserve any later planned step.
    await journal_store.async_save({'receipt': pending, 'baseline': evidence})
    result, attempts, request_id = await send_lan_split(session, api, run.dry, guard)
    if not attempts and result.status == 'not_sent':
        await journal_store.async_save({})
        return {**summary, **asdict(result), 'send_attempts': 0, 'readback': {'state': 'not_needed'}}
    readback = await _witness_readback(hass, connection, snap, run, binding, coord)
    receipt = {**summary, **asdict(result), 'state': 'complete', 'send_attempts': attempts,
               'request_id': request_id, 'readback': readback}
    await journal_store.async_save({'receipt': receipt, 'baseline': evidence})
    return receipt


@websocket_api.websocket_command({
    vol.Required('type'): f'{DOMAIN}/room_layout/native_witness_divide',
    vol.Required('build_id'): str,
    vol.Required('action'): str,
    vol.Required('revision'): int,
    vol.Required('signature'): str,
    vol.Required('footprint'): str,
    vol.Required('zone'): str,
    vol.Required('point'): list,
    vol.Optional('stamp'): str,
    vol.Optional('confirmation'): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def native_witness_divide(hass, connection, msg):
    if msg['build_id'] != BUILD_ID or msg['action'] not in ('preview', 'send'):
        connection.send_error(msg['id'], 'invalid_review', 'Reload the editor to review the first Divide. No Divide was sent.')
        return
    diagnostic_lock = hass.data[_DIAGNOSTIC_KEY]
    lan_lock = hass.data[_LAN_RPC_KEY]
    if diagnostic_lock.locked() or lan_lock.locked():
        connection.send_error(msg['id'], 'divide_busy', 'Wait for the current native or LAN operation. This request sent no Divide.')
        return
    draft_store, draft_lock = hass.data[_DRAFT_KEY]
    published_store, published_lock = hass.data[_KEY]
    journal_store = hass.data[_WITNESS_STORE]
    try:
        # The repair route also takes diagnostics before draft and published.
        async with diagnostic_lock, lan_lock, draft_lock, published_lock:
            if await journal_store.async_load():
                raise ValueError('A saved first-Divide attempt already exists. Reload the editor to inspect it; do not resend.')
            saved = await draft_store.async_load() or {}
            published = await published_store.async_load() or {}
            result = await _run_witness_divide(hass, connection, msg, saved, published, journal_store)
    except Exception as err:
        _send_error(connection, msg, err)
    else:
        connection.send_result(msg['id'], result)


async def _collect_native_diagnostics(hass, connection):
    binding = _context(hass, connection)
    snap, freshness, warning, coord = await _refresh_diagnostic_snapshot(hass, connection, binding)
    _, selected, _ = binding
    home = coord.properties_api.home
    records = tuple(getattr(home, 'current_rooms', None) or ())
    table_ids = {key for room in records if type(key := getattr(room, 'segment_id', None)) is int and 1 <= key <= 31}
    # Read local references without committing, modifying or rearming anything.
    draft_store, _ = hass.data[_DRAFT_KEY]
    published_store, _ = hass.data[_KEY]
    saved = await draft_store.async_load() or {}
    published = await published_store.async_load() or {}
    result = await hass.async_add_executor_job(describe_native_map, snap, saved, published,
        _reported_room_names(records), table_ids, *_choices(hass), freshness)
    if _context(hass, connection) != binding or select_v1_coordinator(*_upstream(hass, selected)) is not coord:
        raise ValueError('The configured map or vacuum changed during diagnostics. No report was returned.')
    _source(hass, snap)
    return {'build_id': BUILD_ID, 'freshness': freshness, 'warning': warning, **result}


@websocket_api.websocket_command({
    vol.Required('type'): f'{DOMAIN}/room_layout/native_map_diagnostics',
    vol.Required('build_id'): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def native_map_diagnostics(hass, connection, msg):
    """Read the configured active map, even if the HA draft/layout no longer matches."""
    if msg.get('build_id') != BUILD_ID:
        connection.send_error(msg['id'], 'build_mismatch',
                              'Room editor and backend builds do not match. Reload Home Assistant.')
        return
    lock = hass.data[_DIAGNOSTIC_KEY]
    if lock.locked():
        connection.send_error(msg['id'], 'diagnostics_busy', 'Native map diagnostics are already running.')
        return
    try:
        async with lock, timeout(_DIAGNOSTIC_SECONDS):
            result = await _collect_native_diagnostics(hass, connection)
    except TimeoutError:
        connection.send_error(msg['id'], 'diagnostics_timeout', 'Native map diagnostics timed out.')
    except Exception as err:
        _send_error(connection, msg, err)
    else:
        connection.send_result(msg['id'], result)


@websocket_api.websocket_command({
    vol.Required('type'): f'{DOMAIN}/room_layout/save_repair_draft',
    vol.Required('build_id'): str,
    vol.Required('stamp'): str,
    vol.Required('draft_revision'): int,
    vol.Required('published_revision'): int,
    vol.Required('choices'): list,
})
@websocket_api.require_admin
@websocket_api.async_response
async def save_repair_draft(hass, connection, msg):
    """Explicitly replace the local draft slot; do not publish or edit the robot."""
    if msg.get('build_id') != BUILD_ID:
        connection.send_error(msg['id'], 'build_mismatch',
                              'Room editor and backend builds do not match. Reload Home Assistant.')
        return
    diagnostic_lock = hass.data[_DIAGNOSTIC_KEY]
    if diagnostic_lock.locked():
        connection.send_error(msg['id'], 'diagnostics_busy', 'Another map read is already running.')
        return
    try:
        async with diagnostic_lock:
            binding = _context(hass, connection)
            async with timeout(_DIAGNOSTIC_SECONDS):
                snap, freshness, warning, coord = await _refresh_diagnostic_snapshot(hass, connection, binding)
            if freshness != 'refreshed':
                raise ValueError(f'No fresh map was confirmed. No draft was saved. {warning or "Read diagnostics again."}')
            draft_store, draft_lock = hass.data[_DRAFT_KEY]
            published_store, published_lock = hass.data[_KEY]
            # Use the same lock order as the normal draft publish path.
            async with draft_lock, published_lock:
                draft = await draft_store.async_load() or {}
                published = await published_store.async_load() or {}
                revision = draft.get('revision', 0)
                if revision != msg['draft_revision'] or published.get('revision') != msg['published_revision']:
                    raise ValueError('The saved draft or published layout changed. Read diagnostics again before replacing it.')
                areas, floors = _choices(hass)
                regions = await hass.async_add_executor_job(build_repaired_draft, snap, draft, published,
                                                            areas, floors, msg['stamp'], msg['choices'])
                if _context(hass, connection) != binding or select_v1_coordinator(*_upstream(hass, binding[1])) is not coord:
                    raise ValueError('The configured map changed during repair. Read diagnostics again.')
                _source(hass, snap)
                if _choices(hass) != (areas, floors):
                    raise ValueError('The Areas or floors changed during repair. Read diagnostics again.')
                await draft_store.async_save({'signature': snap['context']['signature'],
                                              'footprint': snap['footprint'].identity, 'revision': revision + 1,
                                              'regions': regions, 'new_rooms': [], 'published': False})
    except TimeoutError:
        connection.send_error(msg['id'], 'repair_timeout', 'The repair did not finish. Check the saved draft before retrying.')
    except Exception as err:
        _send_error(connection, msg, err)
    else:
        connection.send_result(msg['id'], {'draft_revision': revision + 1, 'published_revision': msg['published_revision']})


@websocket_api.websocket_command({vol.Required('type'): f'{DOMAIN}/room_layout/lan_session'})
@websocket_api.require_admin
@websocket_api.async_response
async def check_lan_session(hass, connection, msg):
    """Observe Core's current direct-session flag; never refresh, connect or send."""
    try:
        _, selected, _ = _context(hass, connection)
        check_versions()
        coord = select_v1_coordinator(*_upstream(hass, selected))
    except Exception as err:
        _send_error(connection, msg, err)
        return

    state = 'unavailable'
    try:
        # Core uses RoborockDevice.is_local_connected to distinguish its
        # direct session from MQTT. Do not use availability, cached map or
        # HA's historical _has_connected_locally flag as connectivity proof.
        direct = getattr(getattr(coord, 'device', None), 'is_local_connected', None)
        if type(direct) is bool:
            state = 'connected' if direct else 'not_connected'
    except Exception:
        # Do not reveal the underlying device/transport exception or address.
        pass
    connection.send_result(msg['id'], {'build_id': BUILD_ID, 'state': state})


@websocket_api.websocket_command({
    vol.Required('type'): f'{DOMAIN}/room_layout/lan_rpc',
    vol.Required('build_id'): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def test_lan_rpc(hass, connection, msg):
    """Manually run one read-only status probe on the configured vacuum."""
    if msg.get('build_id') != BUILD_ID:
        connection.send_error(msg['id'], 'build_mismatch',
                              'Room editor and backend builds do not match. Reload Home Assistant.')
        return
    try:
        _, selected, _ = _context(hass, connection)
        coord = select_v1_coordinator(*_upstream(hass, selected))
    except Exception as err:
        _send_error(connection, msg, err)
        return

    lock = hass.data[_LAN_RPC_KEY]
    if lock.locked():
        result = LanProbeResult('busy')
    else:
        async with lock:
            try:
                bindings = await hass.async_add_executor_job(load_bindings)
                # Re-resolve after executor work; do not send on a stale binding.
                _, current, _ = _context(hass, connection)
                if current != selected or select_v1_coordinator(*_upstream(hass, current)) is not coord:
                    result = LanProbeResult('not_sent')
                else:
                    result = await probe_lan_status(coord.device, bindings)
            except Exception as err:
                _LOGGER.warning('LAN status probe failed (%s)', type(err).__name__)
                connection.send_error(msg['id'], 'lan_probe_failed',
                                      'The LAN probe could not return a result. No retry was attempted.')
                return
    connection.send_result(msg['id'], {'build_id': BUILD_ID, **asdict(result)})


def _check_robot_publish(fp, saved, areas, floors):
    return prepare_robot_assignments(fp, saved['regions'], saved.get('new_rooms', []), areas, floors, publishing=True)


@websocket_api.websocket_command({
    vol.Required('type'): f'{DOMAIN}/room_layout/robot_draft',
    vol.Required('action'): str,
    vol.Optional('signature'): str,
    vol.Optional('footprint'): str,
    vol.Optional('revision'): int,
    vol.Optional('published_revision'): int,
    vol.Optional('build_id'): str,
    vol.Optional('confirmation'): str,
    vol.Optional('divide_test_stamp'): str,
    vol.Optional('regions'): list,
    vol.Optional('new_rooms'): list,
    vol.Optional('first'): str,
    vol.Optional('other'): str,
    vol.Optional('points'): list,
    vol.Optional('new_id'): str,
    vol.Optional('point'): list,
})
@websocket_api.require_admin
@websocket_api.async_response
async def robot_room_draft(hass, connection, msg):
    """Edit a private draft, then explicitly publish a checked revision in HA only."""
    if msg['action'] == 'native_divide_test' and not LIVE_DIVIDE_ENABLED:
        connection.send_error(msg['id'], 'divide_paused',
                              'Live Divide is paused in this release. No Divide was sent.')
        return
    store, lock = hass.data[_DRAFT_KEY]
    try:
        async with lock:
            saved = await store.async_load() or {}
            binding = _context(hass, connection)
            context, selected, image_uid = binding
            snap = await _snapshot(hass, context, selected, image_uid)
            fp = snap['footprint']
            signature = snap['context']['signature']
            revision = saved.get('revision', 0)
            action = msg['action']
            if action == 'get':
                stale = bool(saved and (saved.get('signature') != signature or saved.get('footprint') != fp.identity))
                published_store, _ = hass.data[_KEY]
                published_layout = await published_store.async_load() or {}
                published = not stale and _from_draft(published_layout, saved)
                regions, new_rooms = [], []
                if saved and not stale:
                    regions = (published_layout if published else saved)['regions']
                    new_rooms = [] if published else saved.get('new_rooms', [])
                    await hass.async_add_executor_job(verify_robot_draft, fp, _draft_geometry(regions))
                journal_store = hass.data.get(_WITNESS_STORE)
                journal = (await journal_store.async_load() or {}) if journal_store else {}
                result = {WITNESS_KEY: journal.get('receipt'), 'build_id': BUILD_ID, 'map_entity': context['map_entity'], 'signature': signature,
                          'revision': revision, 'stale': stale, 'regions': regions, 'new_rooms': new_rooms,
                          'published_revision': published_layout.get('revision', 0), 'published': published,
                          TEST_KEY: published_layout.get(TEST_KEY),
                          'live_divide_enabled': LIVE_DIVIDE_ENABLED,
                          'source': {'size': list(fp.size), 'identity': fp.identity, 'unresolved': fp.unresolved,
                                     'outline': shape_rings(fp.shape),
                                     'image': b64encode(fp.png).decode('ascii')}}
            else:
                if msg.get('signature') != signature or msg.get('footprint') != fp.identity:
                    raise ValueError('The robot map or traversable floor changed. Reload the map before continuing.')
                if msg.get('revision') != revision:
                    raise ValueError('Another editor saved a newer robot-map draft. Reload before continuing.')
                if action == 'start':
                    result = {'regions': await hass.async_add_executor_job(seed_robot_draft, snap)}
                elif action == 'areas':
                    result = _area_catalog(*_choices(hass))
                elif action in ('divide', 'merge'):
                    def propose():
                        native = _native(snap) if action == 'divide' and not fp.unresolved else None
                        return preview_robot_draft(fp, msg.get('regions'), action, msg.get('first'),
                                                   msg.get('other'), msg.get('points'), msg.get('new_id'), native=native)

                    result = await hass.async_add_executor_job(propose)
                elif action == 'assign_detached':
                    result = await hass.async_add_executor_job(
                        preview_detached_transfer, snap, msg.get('regions'), msg.get('first'), msg.get('point'))
                elif action == 'save':
                    raw, new_rooms = msg.get('regions'), msg.get('new_rooms', [])
                    if new_rooms or isinstance(raw, list) and any(isinstance(r, dict) and r.get('area_id') is not None for r in raw):
                        regions, plans = await hass.async_add_executor_job(
                            prepare_robot_assignments, fp, raw, new_rooms, *_choices(hass))
                        new_rooms = [{'id': key, **fields} for key, fields in plans.items()]
                    else:
                        regions = await hass.async_add_executor_job(prepare_robot_draft, fp, raw)
                    if _context(hass, connection) != binding:
                        raise ValueError('The room editor’s map binding changed. Reload before saving.')
                    result = {'signature': signature, 'footprint': fp.identity, 'revision': revision + 1,
                              'regions': regions, 'new_rooms': new_rooms, 'published': False}
                elif action == 'publish':
                    result = await _publish_robot_draft(hass, connection, msg, saved, snap, binding)
                elif action == 'native_preflight':
                    result = await _native_preflight(hass, connection, msg, snap, binding)
                elif action == 'native_divide_test':
                    result = await _test_native_divide(hass, connection, msg, saved, snap, binding)
                else:
                    raise ValueError('Unknown robot-map draft operation.')
            if action not in ('publish', 'native_preflight', 'native_divide_test'):
                _source(hass, snap)
            if action == 'save':
                await store.async_save(result)
    except Exception as err:
        _send_error(connection, msg, err)
        return
    connection.send_result(msg['id'], result)

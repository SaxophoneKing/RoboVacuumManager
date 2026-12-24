"""Administrator-only editor API. This module never dispatches vacuum commands."""
from asyncio import Lock
import hashlib
import json
import logging

import probatio as vol

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.helpers import area_registry as ar, entity_registry as er, floor_registry as fr
from homeassistant.helpers.storage import Store

from ._release import BUILD_ID
from .const import CALIBRATION, DOMAIN, EXPECTED_MAP, MAP_UID, UPSTREAM, VACUUM_UID
from .discovery import discover, map_entries, matching_device_entries, robovac_entries
from .room_layout import validate_layout
from .settings import _coordinates_valid

_KEY = f"{DOMAIN}.room_editor"
_LOGGER = logging.getLogger(__name__)


def setup_room_api(hass):
    hass.data[_KEY] = (Store(hass, 1, _KEY), Lock())
    websocket_api.async_register_command(hass, get_room_layout)
    websocket_api.async_register_command(hass, save_room_layout)


def _context(hass, connection):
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
    if not all(connection.user.permissions.check_entity(eid, POLICY_READ) for eid in (vacuum, image)):
        raise ValueError("You cannot read the configured vacuum and map.")
    state = hass.states.get(image)
    if not state or state.state in ("unavailable", "unknown") or not state.attributes.get("entity_picture"):
        raise ValueError("Wait until the configured Roborock map image is available, then reload the editor.")
    active_id = discover(matching_device_entries(selected, entries), vacuum.partition(".")[2]).get("active_map")
    if active_id and not connection.user.permissions.check_entity(active_id, POLICY_READ):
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
    return {"signature": signature, "map_entity": image, "active_map": active}


def _choices(hass):
    areas = {area.id: area for area in ar.async_get(hass).async_list_areas()}
    floors = {floor.floor_id: floor for floor in fr.async_get(hass).async_list_floors()}
    return areas, floors


def _result(hass, context, layout):
    areas, floors = _choices(hass)
    return {**context, "build_id": BUILD_ID, "layout": layout,
            "areas": [{"id": a.id, "name": a.name, "floor_id": a.floor_id} for a in areas.values()],
            "floors": [{"id": f.floor_id, "name": f.name} for f in floors.values()]}


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/room_layout/get"})
@websocket_api.require_admin
@websocket_api.async_response
async def get_room_layout(hass, connection, msg):
    store, lock = hass.data[_KEY]
    try:
        async with lock:
            layout = await store.async_load()
            result = _result(hass, _context(hass, connection), layout)
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_layout", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/room_layout/save",
    vol.Required("signature"): str,
    vol.Required("revision"): int,
    vol.Required("size"): list,
    vol.Required("regions"): list,
    vol.Required("new_rooms"): list,
    vol.Optional("replace_layout", default=False): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
async def save_room_layout(hass, connection, msg):
    store, lock = hass.data[_KEY]
    created = {}
    try:
        async with lock:
            old = await store.async_load() or {}
            context = _context(hass, connection)
            if msg["signature"] != context["signature"]:
                raise ValueError("The map binding or calibration changed. Reload the editor before saving.")
            revision = old.get("revision", 0)
            if msg["revision"] != revision:
                raise ValueError("Someone saved a newer layout. Reload the editor before saving again.")
            if old and (old.get("signature") != context["signature"] or old.get("size") != msg["size"]) and not msg["replace_layout"]:
                raise ValueError("The saved layout belongs to a different map or image size. Start a replacement outline first.")
            areas, floors = _choices(hass)
            regions, plans = validate_layout(msg["size"], msg["regions"], msg["new_rooms"], areas, floors)
            registry = ar.async_get(hass)
            for ref, fields in plans.items():
                created[ref] = registry.async_create(**fields).id
            for region in regions:
                region["area_id"] = created.get(region["area_id"], region["area_id"])
            layout = {"signature": context["signature"], "size": msg["size"],
                      "regions": regions, "revision": revision + 1}
            await store.async_save(layout)
            result = _result(hass, context, layout)
    except Exception as err:
        if not isinstance(err, ValueError):
            _LOGGER.exception("Could not save Vacuum Manager room layout")
        message = str(err) if isinstance(err, ValueError) else "Vacuum Manager could not save the layout. Check the HA log."
        if created:
            message += " Some new Areas may have been created; reload before retrying. Existing Areas were not removed."
        connection.send_error(msg["id"], "invalid_layout", message)
        return
    connection.send_result(msg["id"], result)

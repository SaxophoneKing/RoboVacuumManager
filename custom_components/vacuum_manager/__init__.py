"""Local companion to Home Assistant's configured Roborock integration."""
from pathlib import Path

import probatio as vol

from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from ._release import BUILD_ID, VERSION
from .const import (CALIBRATION, DOMAIN, EXPECTED_MAP, MAP_HEIGHT, MAP_UID, MAP_WIDTH,
                    PREVIEW, SINGLE_MAP, UPSTREAM, VACUUM_UID)
from .discovery import discover, map_entries, matching_device_entries, robovac_entries

from .room_api import setup_room_api
from .space_api import setup_spaces
from .space_voice import setup_voice

PANEL_PATH = "vacuum-manager-rooms"
PANEL_ROUTE = f"/vacuum_manager/assets/{VERSION}/{BUILD_ID}/vacuum-manager-rooms.js"
CARD_ROUTE = f"/vacuum_manager/assets/{VERSION}/{BUILD_ID}/vacuum-manager-card.js"


async def async_setup(hass, config):
    """Serve only JavaScript assets; map and device data stay behind HA access checks."""
    www = Path(__file__).parent / "www"
    paths = [(CARD_ROUTE, www / "vacuum-manager-card.js"), (PANEL_ROUTE, www / "vacuum-manager-rooms.js")]
    if not await hass.async_add_executor_job(lambda: all(path.is_file() for _, path in paths)):
        return False
    await hass.http.async_register_static_paths([StaticPathConfig(url, str(path), True) for url, path in paths])
    setup_room_api(hass)
    setup_spaces(hass)
    websocket_api.async_register_command(hass, websocket_info)
    return True


async def async_setup_entry(hass, entry):
    if VACUUM_UID not in entry.data or MAP_UID not in entry.data:
        raise ConfigEntryError("Missing device or map binding. Add Vacuum Manager with a valid Roborock device and map.")
    await panel_custom.async_register_panel(
        hass, webcomponent_name="vacuum-manager-room-editor", frontend_url_path=PANEL_PATH,
        sidebar_title=None, sidebar_icon=None, module_url=PANEL_ROUTE, require_admin=True,
    )
    frontend.add_extra_js_url(hass, CARD_ROUTE)
    hass.data[DOMAIN] = entry
    await setup_voice(hass)
    return True


async def async_unload_entry(hass, entry):
    if hass.data.get(DOMAIN) is entry:
        hass.data.pop(DOMAIN)
        frontend.async_remove_panel(hass, PANEL_PATH)
        frontend.remove_extra_js_url(hass, CARD_ROUTE)
    return True


@websocket_api.websocket_command({vol.Required("type"): "vacuum_manager/info"})
@callback
def websocket_info(hass, connection, msg):
    """Resolve current entity IDs using local registry bindings, not source defaults."""
    loaded = hass.data.get(DOMAIN)
    entry = hass.config_entries.async_get_entry(loaded.entry_id) if loaded else None
    msg_id = msg["id"]
    if not entry:
        connection.send_error(msg_id, "not_configured", "Add Vacuum Manager in Devices & services.")
        return
    reg = er.async_get(hass)
    entity = reg.async_get_entity_id("vacuum", UPSTREAM, entry.data[VACUUM_UID])
    image = reg.async_get_entity_id("image", UPSTREAM, entry.data[MAP_UID])
    selected = reg.async_get(entity) if entity else None
    if not selected or not robovac_entries([selected]) or not image:
        connection.send_error(msg_id, "unavailable", "The configured Roborock vacuum or image is no longer registered.")
        return
    can = connection.user.permissions.check_entity
    if not all(can(eid, POLICY_READ) for eid in (entity, image)):
        connection.send_error(msg_id, "unauthorized", "Vacuum or map access is not available.")
        return
    all_entries = reg.entities.values()
    maps = map_entries(selected, all_entries)
    if image not in {e.entity_id for e in maps}:
        connection.send_error(msg_id, "unavailable", "The configured map is no longer an enabled image of this vacuum.")
        return
    hints = discover(matching_device_entries(selected, all_entries), entity.partition(".")[2])
    hidden_active = bool(hints.get("active_map") and not can(hints["active_map"], POLICY_READ))
    visible = {k: v for k, v in hints.items() if can(v, POLICY_READ)}
    options = entry.options
    device = dr.async_get(hass).async_get(selected.device_id)
    connection.send_result(msg_id, {
        "version": VERSION, "build_id": BUILD_ID, "entity": entity, "map_entity": image,
        "device": {"name": device.name_by_user or device.name, "model": device.model} if device else {},
        "entities": visible, "map_count": len(maps), "active_map_unreadable": hidden_active,
        "can_control": can(entity, POLICY_CONTROL),
        "settings": {
            "preview_only": options.get(PREVIEW, True),
            "calibration": options.get(CALIBRATION, []),
            "expected_size": [options.get(MAP_WIDTH), options.get(MAP_HEIGHT)],
            "expected_map": options.get(EXPECTED_MAP),
            "single_map": options.get(SINGLE_MAP, False),
        },
    })

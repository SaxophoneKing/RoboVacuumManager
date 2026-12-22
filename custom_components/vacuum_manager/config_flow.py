"""Discover the already configured device and store only local bindings."""
import json

import probatio as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er, selector

from .const import (CALIBRATION, DOMAIN, EXPECTED_MAP, MAP_HEIGHT, MAP_UID, MAP_WIDTH,
                    PREVIEW, SINGLE_MAP, VACUUM_UID)
from .discovery import map_entries, robovac_entries
from .settings import parse_options


def _picker(entries, states):
    def label(entry):
        state = states.get(entry.entity_id)
        name = state.name if state else (entry.name or entry.original_name or entry.entity_id)
        return f"{name} ({entry.entity_id})" if name != entry.entity_id else name
    choices = sorted((selector.SelectOptionDict(value=e.entity_id, label=label(e)) for e in entries),
                     key=lambda e: e["label"].casefold())
    return selector.SelectSelector(selector.SelectSelectorConfig(options=choices, mode=selector.SelectSelectorMode.DROPDOWN))


class VacuumManagerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Bind one registered Roborock vacuum and its image for this instance."""

    VERSION = 1
    _vacuum_id = None

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        registry = er.async_get(self.hass)
        choices = robovac_entries(registry.entities.values())
        if not choices:
            return self.async_abort(reason="no_vacuum")
        errors = {}
        if user_input is not None:
            picked = next((e for e in choices if e.entity_id == user_input["vacuum"]), None)
            if picked:
                self._vacuum_id = picked.entity_id
                return await self.async_step_map()
            errors["base"] = "invalid_choice"
        default = {"default": choices[0].entity_id} if len(choices) == 1 else {}
        return self.async_show_form(step_id="user", data_schema=vol.Schema({
            vol.Required("vacuum", **default): _picker(choices, self.hass.states)
        }), errors=errors)

    async def async_step_map(self, user_input=None) -> ConfigFlowResult:
        registry = er.async_get(self.hass)
        vacuum = registry.async_get(self._vacuum_id) if self._vacuum_id else None
        if not vacuum or not robovac_entries([vacuum]):
            return self.async_abort(reason="no_vacuum")
        choices = map_entries(vacuum, registry.entities.values())
        if not choices:
            return self.async_abort(reason="no_map")
        errors = {}
        if user_input is not None:
            picked = next((e for e in choices if e.entity_id == user_input["map_image"]), None)
            if picked:
                return self.async_create_entry(title="Vacuum Manager", data={
                    VACUUM_UID: vacuum.unique_id, MAP_UID: picked.unique_id,
                })
            errors["base"] = "invalid_choice"
        default = {"default": choices[0].entity_id} if len(choices) == 1 else {}
        return self.async_show_form(step_id="map", data_schema=vol.Schema({
            vol.Required("map_image", **default): _picker(choices, self.hass.states)
        }), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return VacuumManagerOptions()


class VacuumManagerOptions(OptionsFlow):
    """Keep calibration and any motion opt-in in Home Assistant only."""

    async def async_step_init(self, user_input=None):
        options = self.config_entry.options
        errors = {}
        if user_input is not None:
            normalized, errors = parse_options(user_input)
            if not errors:
                return self.async_create_entry(title="", data=normalized)
        suggested = {PREVIEW: options.get(PREVIEW, True), SINGLE_MAP: options.get(SINGLE_MAP, False),
                     EXPECTED_MAP: options.get(EXPECTED_MAP, ""),
                     MAP_WIDTH: str(options.get(MAP_WIDTH, "")), MAP_HEIGHT: str(options.get(MAP_HEIGHT, "")),
                     CALIBRATION: json.dumps(options[CALIBRATION], indent=2) if options.get(CALIBRATION) else ""}
        schema = vol.Schema({
            vol.Required(PREVIEW, default=True): selector.BooleanSelector(),
            vol.Optional(SINGLE_MAP, default=False): selector.BooleanSelector(),
            vol.Optional(EXPECTED_MAP): selector.TextSelector(),
            vol.Optional(MAP_WIDTH): selector.TextSelector(),
            vol.Optional(MAP_HEIGHT): selector.TextSelector(),
            vol.Optional(CALIBRATION): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
        })
        return self.async_show_form(step_id="init", data_schema=self.add_suggested_values_to_schema(
            schema, user_input if user_input is not None else suggested), errors=errors)

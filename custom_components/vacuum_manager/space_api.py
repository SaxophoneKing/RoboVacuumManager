"""One execution path for the card, automations, and local Assist."""
from asyncio import timeout
from time import monotonic

import probatio as vol

from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components import websocket_api
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, PREVIEW
from .discovery import discover, matching_device_entries, normalize
from .room_api import _KEY, _binding_context, _choices, _current, _same_frame, _snapshot, _source, _upstream
from .space_plan import (MAX_SELECTION, MODES, area_catalog, effective_spaces,
                         make_plan, native_shapes, resolve_names, space_view)

_ALLOWED = ('idle', 'docked')
_RECENT = f'{DOMAIN}.space_dispatch'
_MODE_KEYS = {
    'vacuum': {'vacuum', 'vacuum_only'},
    'mop': {'mop', 'mop_only'},
    'clean': {'vacuum_and_mop', 'vacuum_mop', 'vac_mop', 'vac_and_mop'},
}
_SPACE_DATA = {
    vol.Required('spaces'): vol.All([str], vol.Length(min=1, max=MAX_SELECTION)),
    vol.Required('mode'): vol.In(MODES),
    vol.Optional('passes', default=1): vol.All(int, vol.Range(min=1, max=3)),
    vol.Optional('dry_run', default=False): bool,
    vol.Optional('revision'): int,
}


def setup_spaces(hass):
    websocket_api.async_register_command(hass, list_spaces)
    websocket_api.async_register_command(hass, run_spaces)

    async def clean_spaces(call):
        user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if call.context.user_id and (user is None or not user.is_active):
            raise ServiceValidationError('No active Home Assistant user for this request.')
        data = dict(call.data)
        return await execute_spaces(hass, user, call.context, data.pop('spaces'), **data)

    hass.services.async_register(DOMAIN, 'clean_spaces', clean_spaces, schema=vol.Schema(_SPACE_DATA),
                                 supports_response=SupportsResponse.OPTIONAL)


async def _loaded(hass, store, user):
    layout = await store.async_load() or {}
    if not layout.get('regions'):
        raise ValueError('Publish a layout in Vacuum Manager Settings first.')
    ctx, selected, uid = _binding_context(hass, user)
    snap = await _snapshot(hass, ctx, selected, uid)
    fp = snap['footprint']
    if not _same_frame(snap, layout) or layout.get('footprint') != fp.identity:
        raise ValueError('The saved Spaces do not match the active robot map and footprint. Review and publish the layout again.')
    if layout.get('space_calibration', ctx['legacy_signature']) != ctx['legacy_signature']:
        raise ValueError('Map calibration or map selection changed since publication. Review and publish the layout again.')
    return layout, snap


def _assert_current(hass, user, snap):
    ctx, selected, uid = _binding_context(hass, user)
    if (selected != snap['selected'] or uid != snap['image_uid']
            or any(ctx[k] != snap['context'][k] for k in ctx)):
        raise ValueError('Vacuum, map, or calibration changed before dispatch.')
    _source(hass, snap)


def _permission(user, entity):
    if user is not None and not user.permissions.check_entity(entity, POLICY_CONTROL):
        raise ValueError('You do not have control permission for the required vacuum or mode setting.')


def _idle(hass, entity):
    state = hass.states.get(entity)
    if not state or state.state not in _ALLOWED:
        raise ValueError('Wait for the vacuum to be idle or docked before starting a Space job.')


def _coordinator(hass, selected):
    runtime, identifiers = _upstream(hass, selected)
    matches = [c for c in getattr(runtime, 'v1', ()) if ('roborock', c.duid) in identifiers]
    if len(matches) != 1 or not callable(getattr(matches[0], 'update_map', None)):
        raise ValueError('The active Roborock map cannot be freshly verified.')
    return matches[0]


async def _refresh_map(hass, snap):
    coord = _coordinator(hass, snap['selected'])
    before = coord.last_home_update
    if getattr(coord.properties_api.home, '_discovery_completed', False) is not True:
        raise ValueError('Wait for Roborock map discovery to finish; Vacuum Manager will not switch floors.')
    try:
        async with timeout(20):
            await coord.update_map()
    except Exception:
        raise ValueError('Roborock did not confirm a new map read. No Space command was sent.') from None
    flag, refreshed = _current(hass, snap['selected'], snap['image_uid'])
    if (coord.last_home_update is None or (before and coord.last_home_update <= before)
            or flag != snap['flag'] or refreshed is snap['content']):
        raise ValueError('Roborock did not confirm a new map read. No Space command was sent.')


def _modes(hass, selected):
    entity = selected.entity_id
    device_entries = matching_device_entries(selected, er.async_get(hass).entities.values())
    select = discover(device_entries, entity.partition('.')[2]).get('cleaning_mode')
    state = hass.states.get(select) if select else None
    actual = (state.attributes.get('options') or ()) if state and state.state not in ('unknown', 'unavailable') else ()
    modes = {}
    for key, names in _MODE_KEYS.items():
        matches = [option for option in actual if isinstance(option, str) and normalize(option) in names]
        if len(matches) == 1:
            modes[key] = matches[0]
    return select, state, modes


def _geometry(snap, layout, areas, floors):
    fp = snap['footprint']
    return effective_spaces(fp, layout, areas, floors), native_shapes(fp, snap['content'])


def _service(hass, domain, action):
    if not hass.services.has_service(domain, action):
        raise ValueError(f'The required Home Assistant action {domain}.{action} is unavailable.')


async def execute_spaces(hass, user, context, spaces, mode, passes=1, dry_run=False, revision=None, *, voice=False):
    try:
        return await _execute(hass, user, context, spaces, mode, passes, dry_run, revision, voice)
    except ValueError as err:
        raise ServiceValidationError(str(err)) from None


async def _execute(hass, user, context, spaces, mode, passes, dry_run, revision, voice):
    store, lock = hass.data[_KEY]
    if mode not in MODES or type(passes) is not int or not 1 <= passes <= 3:
        raise ValueError('Choose vacuum, mop, or clean, and one to three passes.')
    async with lock:
        layout, snap = await _loaded(hass, store, user)
        selected = snap['selected']
        entity = selected.entity_id
        if voice and not async_should_expose(hass, 'conversation', entity):
            raise ValueError('Expose the configured vacuum to Assist before using Space voice commands.')
        if revision is not None and revision != layout['revision']:
            raise ValueError('The layout was republished. Reload the Spaces list and select again.')
        if layout.get('native_sync') == 'unconfirmed':
            raise ValueError('A robot map edit is unconfirmed. Review native sync before cleaning.')
        preview = dry_run or hass.data[DOMAIN].options.get(PREVIEW, True)
        if not preview:
            if not layout.get('space_calibration'):
                raise ValueError('Review and republish the saved layout once to enable live Space cleaning.')
            _permission(user, entity)
            _idle(hass, entity)
            if monotonic() - hass.data.get(_RECENT, {}).get(entity, -1000) < 20:
                raise ValueError('A Space command was just sent. Check the robot before retrying.')
            await _refresh_map(hass, snap)
            layout, snap = await _loaded(hass, store, user)
            if selected != snap['selected']:
                raise ValueError('The configured vacuum changed. Nothing was sent.')
        areas, floors = _choices(hass)
        catalog = area_catalog(layout, areas)
        shapes, native = await hass.async_add_executor_job(_geometry, snap, layout, areas, floors)
        if voice:
            spaces = resolve_names(spaces, {key: catalog[key] for key in shapes})
        fp = snap['footprint']
        plan = await hass.async_add_executor_job(make_plan, shapes, native, spaces, fp, passes)
        select, state, modes = _modes(hass, selected)
        if not preview and mode not in modes:
            raise ValueError('The robot does not expose a verifiable setting for this cleaning mode. No cleaning started.')
        result = {**plan, 'mode': mode, 'mode_option': modes.get(mode), 'mode_available': mode in modes,
                  'spaces': [catalog[k][0] for k in plan['space_ids']], 'dry_run': preview}
        _assert_current(hass, user, snap)
        if preview or hass.data[DOMAIN].options.get(PREVIEW, True):
            return {**result, 'dry_run': True}
        _permission(user, select)
        _idle(hass, entity)
        _service(hass, 'vacuum', 'send_command')
        if state.state != modes[mode]:
            _service(hass, 'select', 'select_option')
            try:
                async with timeout(15):
                    await hass.services.async_call('select', 'select_option', {'entity_id': select, 'option': modes[mode]},
                                                   blocking=True, context=context)
            except Exception:
                raise ValueError('The robot did not confirm the mode change. No cleaning command was sent; its settings may have changed.') from None
        current_select, current_state, current_modes = _modes(hass, selected)
        if current_select != select or not current_state or current_state.state != modes[mode] or current_modes.get(mode) != modes[mode]:
            raise ValueError('The requested mode could not be verified. No cleaning command was sent.')
        _assert_current(hass, user, snap)
        _idle(hass, entity)
        if voice and not async_should_expose(hass, 'conversation', entity):
            raise ValueError('The vacuum is no longer exposed to Assist.')
        if hass.data[DOMAIN].options.get(PREVIEW, True):
            raise ValueError('Preview only is enabled. No cleaning command was sent.')
        _permission(user, entity)
        hass.data.setdefault(_RECENT, {})[entity] = monotonic()
        try:
            async with timeout(20):
                await hass.services.async_call('vacuum', 'send_command',
                                               {'entity_id': entity, 'command': plan['command'], 'params': plan['params']},
                                               blocking=True, context=context)
        except Exception:
            raise ValueError('The robot did not confirm the cleaning request. Check its status before retrying; no fallback was sent.') from None
        return result


def _fail(connection, msg, err):
    connection.send_error(msg['id'], 'space_request_failed', str(err) if isinstance(err, (ValueError, HomeAssistantError))
                          else 'Vacuum Manager could not verify the Space request.')


@websocket_api.websocket_command({vol.Required('type'): f'{DOMAIN}/spaces/list'})
@websocket_api.async_response
async def list_spaces(hass, connection, msg):
    store, lock = hass.data[_KEY]
    try:
        async with lock:
            layout, snap = await _loaded(hass, store, connection.user)
            areas, floors = _choices(hass)
            shapes = await hass.async_add_executor_job(effective_spaces, snap['footprint'], layout, areas, floors)
            spaces = await hass.async_add_executor_job(space_view, shapes, area_catalog(layout, areas))
            _assert_current(hass, connection.user, snap)
            _, _, modes = _modes(hass, snap['selected'])
            result = {'spaces': spaces, 'size': layout['size'], 'revision': layout['revision'],
                      'modes': list(modes), 'native_sync': layout.get('native_sync', 'not_requested')}
    except Exception as err:
        _fail(connection, msg, err)
        return
    connection.send_result(msg['id'], result)


@websocket_api.websocket_command({vol.Required('type'): f'{DOMAIN}/spaces/run', **_SPACE_DATA})
@websocket_api.async_response
async def run_spaces(hass, connection, msg):
    try:
        args = {key: msg[key] for key in ('mode', 'passes', 'dry_run', 'revision') if key in msg}
        result = await execute_spaces(hass, connection.user, connection.context(msg), msg['spaces'], **args)
    except Exception as err:
        _fail(connection, msg, err)
        return
    connection.send_result(msg['id'], result)

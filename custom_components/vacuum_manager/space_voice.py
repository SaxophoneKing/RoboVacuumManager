"""English Home Assistant Assist grammar; resolves names/aliases at request time."""
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent

from .const import DOMAIN
from .space_api import execute_spaces

_LOGGER = logging.getLogger(__name__)
INTENTS = {'VacuumManagerVacuumSpace': ('vacuum', 'Vacuuming'),
           'VacuumManagerMopSpace': ('mop', 'Mopping'),
           'VacuumManagerCleanSpace': ('clean', 'Vacuuming and mopping')}
GRAMMAR = ("# Installed by Vacuum Manager. Space names and aliases are not written here.\n"
           "language: en\nlists:\n  vacuum_manager_space:\n    wildcard: true\nintents:\n"
           + ''.join(f'  {name}:\n    data:\n      - sentences:\n          - "{mode} the {{vacuum_manager_space}}"\n'
                     for name, (mode, _) in INTENTS.items()))


def install_grammar(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError('The Vacuum Manager Assist filename is a symlink.')
    if path.exists():
        if path.stat().st_size != len(GRAMMAR.encode('utf-8')) or path.read_text(encoding='utf-8') != GRAMMAR:
            raise ValueError('The Vacuum Manager Assist filename already contains a different file.')
        return False
    # Publish a complete file or nothing, and never replace someone else's file.
    with NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', prefix='.vacuum_manager_') as tmp:
        tmp.write(GRAMMAR)
        tmp.flush()
        os.link(tmp.name, path)
    return True


class SpaceIntent(intent.IntentHandler):
    def __init__(self, intent_type, mode, verb):
        self.intent_type = intent_type
        self.mode = mode
        self.verb = verb

    async def async_handle(self, intent_obj):
        hass = intent_obj.hass
        response = intent_obj.create_response()
        if DOMAIN not in hass.data:
            response.async_set_speech('Vacuum Manager is not configured.')
            return response
        try:
            context = intent_obj.context
            user = await hass.auth.async_get_user(context.user_id) if context.user_id else None
            if context.user_id and (user is None or not user.is_active):
                raise HomeAssistantError('You do not have access to the configured vacuum.')
            name = intent_obj.slots.get('vacuum_manager_space', {}).get('value')
            result = await execute_spaces(hass, user, context, name, self.mode, voice=True)
        except HomeAssistantError as err:
            response.async_set_speech(str(err))
        except Exception:
            response.async_set_speech('Vacuum Manager could not verify that Space request.')
        else:
            names = ' and '.join(result['spaces'])
            route = 'robot rooms' if result['route'] == 'native_segments' else 'zones'
            if result['dry_run']:
                suffix = '' if result['mode_available'] else ' The robot mode is not available for a live run.'
                speech = f'Preview only: {self.verb.lower()} {names} using {route}. No cleaning started.{suffix}'
            else:
                speech = f'{self.verb} {names}.'
            response.async_set_speech(speech)
        return response


async def setup_voice(hass):
    for name, (mode, verb) in INTENTS.items():
        intent.async_register(hass, SpaceIntent(name, mode, verb))
    path = hass.config.path('custom_sentences', 'en', 'vacuum_manager_spaces.yaml')
    try:
        await hass.async_add_executor_job(install_grammar, path)
        if hass.services.has_service('conversation', 'reload'):
            await hass.services.async_call('conversation', 'reload', {'language': 'en'}, blocking=True)
    except (OSError, ValueError, HomeAssistantError) as err:
        _LOGGER.warning('Could not register the English Vacuum Manager Assist sentences (%s). Check custom_sentences/en/vacuum_manager_spaces.yaml.', type(err).__name__)

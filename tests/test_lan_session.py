"""Direct-session diagnostics never call the robot or access any layout store."""
from types import SimpleNamespace as S
import unittest
from unittest.mock import patch

from test_room_publish_api import api


class LanSessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.hass = object()  # No hass.data, service registry, config or executor.
        self.device = S(is_local_connected=True, local_key='never reveal', ip='never reveal')
        self.other = S(duid='other', device=S(is_local_connected=True))
        self.bound = S(duid='fixture', device=self.device, _has_connected_locally=True,
                       last_update_success=True, update_map=self.unexpected)
        self.runtime = S(v1=[self.other, self.bound])
        self.errors, self.results = [], []
        self.user, self.selected = object(), object()
        self.connection = S(user=self.user, send_result=lambda *args: self.results.append(args),
                            send_error=lambda *args: self.errors.append(args))
        self.binding = self.enterContext(patch.object(api, '_context', return_value=({}, self.selected, 'map')))
        self.versions = self.enterContext(patch.object(api, 'check_versions'))
        self.upstream = self.enterContext(patch.object(api, '_upstream',
                                         return_value=(self.runtime, {('roborock', 'fixture')})))
        self.enterContext(patch.object(api, '_snapshot', side_effect=self.unexpected))
        self.enterContext(patch.object(api, 'sync_after_publish', side_effect=self.unexpected))

    def unexpected(self, *_):
        self.fail('An unexpected operation was attempted.')

    async def check(self):
        await api.check_lan_session(self.hass, self.connection, {'id': 19})

    async def test_uses_bound_v1_device_and_current_not_historical_state(self):
        await self.check()
        self.binding.assert_called_once_with(self.hass, self.connection)
        self.upstream.assert_called_once_with(self.hass, self.selected)
        self.device.is_local_connected = False
        await self.check()
        self.assertEqual(self.results, [(19, {'build_id': api.BUILD_ID, 'state': status})
                                       for status in ('connected', 'not_connected')])
        self.assertFalse(self.errors)

    async def test_unknown_state_is_not_confused_with_disconnected_or_connected(self):
        self.device.is_local_connected = 1
        await self.check()
        del self.bound.device
        await self.check()
        self.assertEqual([result['state'] for _, result in self.results], ['unavailable', 'unavailable'])
        self.assertFalse(self.errors)

    async def test_upstream_property_exception_is_not_exposed(self):
        class BrokenDevice:
            @property
            def is_local_connected(self):
                raise ValueError('must not leak upstream details')

        self.bound.device = BrokenDevice()
        await self.check()
        self.assertEqual(self.results, [(19, {'build_id': api.BUILD_ID, 'state': 'unavailable'})])
        self.assertFalse(self.errors)

    async def test_missing_or_ambiguous_binding_is_rejected(self):
        for entries in ([self.other], [self.bound, self.bound]):
            self.runtime.v1 = entries
            await self.check()
        self.assertEqual(len(self.errors), 2)
        self.assertTrue(all('No unique Roborock V1 coordinator' in row[-1] for row in self.errors))
        self.assertFalse(self.results)

    async def test_context_denial_or_mismatched_versions_stop_before_device_lookup(self):
        self.binding.side_effect = ValueError('Map read not permitted.')
        await self.check()
        self.versions.assert_not_called()
        self.binding.side_effect = None
        self.versions.side_effect = ValueError('Unsupported installed version.')
        await self.check()
        self.upstream.assert_not_called()
        self.assertEqual([row[-1] for row in self.errors], ['Map read not permitted.', 'Unsupported installed version.'])
        self.assertFalse(self.results)

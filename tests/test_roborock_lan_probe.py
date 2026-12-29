"""Exercise the read-only adapter and its admin route without any sockets."""
import asyncio
from enum import StrEnum
import json
from types import SimpleNamespace as S
import unittest
from unittest.mock import patch

from test_room_publish_api import api
from vm_adapter_test import roborock_lan_probe as lan


class Protocol(StrEnum):
    L01 = 'L01'
    V1 = '1.0'


class Device:
    def __init__(self, owner):
        self._channel = owner


class V1Channel:
    def __init__(self, local):
        self._local_channel = local

    @property
    def rpc_channel(self):
        raise AssertionError('Must not use the combined LAN/MQTT RPC channel')

    async def subscribe(self, _callback):
        raise AssertionError('Must not subscribe via the connection-owning channel')


class LocalChannel:
    def __init__(self):
        self.protocol_version = Protocol.L01
        self.is_connected = True
        self.core_listener = lambda _frame: None
        self.listeners = [self.core_listener]
        self.calls = []
        self.before_send = lambda: None
        self.on_send = lambda _message: None
        self.sent = asyncio.Event()

    async def subscribe(self, callback):
        self.calls.append(('subscribe', None))
        self.listeners.append(callback)
        self.before_send()

        def remove():
            self.calls.append(('unsubscribe', None))
            self.listeners.remove(callback)

        return remove

    async def publish(self, message):
        self.calls.append(('publish', message))
        self.on_send(message)
        self.sent.set()

    def emit(self, frame):
        for listener in tuple(self.listeners):
            listener(frame)

    def close(self):
        raise AssertionError('Must not close the Home Assistant socket')

    async def connect(self):
        raise AssertionError('Must not create or reopen a socket')


class Request:
    def __init__(self, method, *, params, request_id):
        self.method = method
        self.params = params
        self.request_id = request_id

    def encode_message(self, protocol, *, version):
        return S(method=self.method, params=self.params, id=self.request_id, protocol=protocol, version=version)


def decode(frame):
    if not frame.payload:
        return S(request_id=frame.seq, api_error=None, data={})
    body = json.loads(frame.payload)
    return S(request_id=body['id'], api_error=body.get('error'), data=body['result'])


def response(request_id, status, *, error=None):
    return S(payload=json.dumps({'id': request_id, 'result': status, 'error': error}).encode())


BINDINGS = lan.Bindings(Device, V1Channel, LocalChannel, Request, 4, tuple(Protocol), decode)


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.local = LocalChannel()
        self.owner = V1Channel(self.local)
        self.device = Device(self.owner)
        self.enterContext(patch.object(lan, '_IDS', iter(range(50, 60))))

    async def run_probe(self, *, timeout=0.025, bindings=BINDINGS):
        return await lan.probe_lan_status(self.device, bindings, timeout=timeout)

    def assert_clean_one_send(self):
        self.assertEqual([call[0] for call in self.local.calls], ['subscribe', 'publish', 'unsubscribe'])
        self.assertEqual(self.local.listeners, [self.local.core_listener])

    async def test_one_status_send_ignores_unrelated_and_nonterminal_replies(self):
        def on_send(message):
            self.assertEqual(vars(message), dict(method='get_status', params=None, id=50, protocol=4, version=Protocol.L01))
            self.local.emit(S(payload=b'', seq=50))
            self.local.emit(S(payload=b'invalid'))
            self.local.emit(response(51, {'state': 8, 'battery': 100}))
            self.local.emit(response('50', {'state': 8, 'battery': 100}))
            self.local.emit(response(50, ['retry']))
            self.local.emit(response(50, [{'state': 8, 'battery': 100}]))
            self.local.emit(response(50, {'state': 8, 'battery': 100}))  # a duplicate cannot complete twice

        self.local.on_send = on_send
        self.assertEqual(await self.run_probe(), lan.LanProbeResult('matched', 1, 50, 50))
        self.assert_clean_one_send()

    async def test_only_matching_nonempty_valid_status_can_pass(self):
        for continued, state in ((False, 'timeout'), (True, 'invalid_reply')):
            self.local.calls.clear()
            def on_send(message):
                self.local.emit(S(payload=b'', seq=message.id))
                self.local.emit(response(message.id + 100, {'state': 8, 'battery': 100}))
                if continued:
                    self.local.emit(response(message.id, {'state': True, 'battery': 100}))
                    self.local.emit(response(message.id, {'state': 8, 'battery': 101}))
                    self.local.emit(response(message.id, {'state': 8, 'battery': 100}, error={'code': -1}))
                    self.local.emit(response(message.id, ['ok']))
            self.local.on_send = on_send
            result = await self.run_probe()
            self.assertEqual(result.state, state)
            self.assertIsNone(result.reply_id)
            self.assertEqual(result.send_attempts, 1)
            self.assert_clean_one_send()

    async def test_disconnect_or_transport_replacement_never_retries(self):
        replacement = LocalChannel()
        def on_send(message):
            self.owner._local_channel = replacement
            self.local.emit(response(message.id, {'state': 8, 'battery': 100}))
        self.local.on_send = on_send
        self.assertEqual(await self.run_probe(), lan.LanProbeResult('disconnected', 1, 50))
        self.assertEqual(replacement.calls, [])
        self.assert_clean_one_send()

    async def test_disconnect_between_subscribe_and_send_is_no_send(self):
        self.local.before_send = lambda: setattr(self.local, 'is_connected', False)
        self.assertEqual(await self.run_probe(), lan.LanProbeResult('not_connected'))
        self.assertEqual([code for code, _ in self.local.calls], ['subscribe', 'unsubscribe'])
        self.assertEqual(self.local.listeners, [self.local.core_listener])

    async def test_send_failure_is_not_retried_or_leaked(self):
        def fail(_message):
            raise ValueError('example sensitive raw data')
        self.local.on_send = fail
        self.assertEqual(await self.run_probe(), lan.LanProbeResult('send_failed', 1, 50))
        self.assert_clean_one_send()

    async def test_cancellation_cleans_up_only_probe_listener(self):
        task = asyncio.create_task(self.run_probe(timeout=2))
        await self.local.sent.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assert_clean_one_send()

    async def test_unavailable_unsupported_and_unknown_protocol_never_subscribe(self):
        self.assertEqual(await self.run_probe(bindings=None), lan.LanProbeResult('unsupported'))
        self.local.protocol_version = 'L01'  # correct-looking string, not the pinned enum
        self.assertEqual(await self.run_probe(), lan.LanProbeResult('unsupported'))
        self.owner._local_channel = None
        self.assertEqual(await self.run_probe(), lan.LanProbeResult('not_connected'))
        self.owner._local_channel = S(is_connected=True)
        self.assertEqual(await self.run_probe(), lan.LanProbeResult('unsupported'))
        self.assertEqual(self.local.calls, [])

    def test_pin_rejects_unreviewed_version_before_import(self):
        lan.load_bindings.cache_clear()
        self.addCleanup(lan.load_bindings.cache_clear)
        with patch.object(lan, 'version', return_value='7.26.2') as version:
            self.assertIsNone(lan.load_bindings())
        version.assert_called_once_with('python-roborock')


class AdminRouteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.lock = asyncio.Lock()
        self.hass = S(data={api._LAN_RPC_KEY: self.lock}, async_add_executor_job=self._executor)
        self.results, self.errors = [], []
        self.connection = S(send_result=lambda *args: self.results.append(args),
                            send_error=lambda *args: self.errors.append(args))
        self.selected, self.device = object(), object()
        self.bound = S(duid='bound', device=self.device)
        self.runtime = S(v1=[S(duid='other', device=object()), self.bound])
        self.context = self.enterContext(patch.object(api, '_context', return_value=({}, self.selected, 'map')))
        self.upstream = self.enterContext(patch.object(api, '_upstream', return_value=(self.runtime, {('roborock', 'bound')})))
        self.loader = self.enterContext(patch.object(api, 'load_bindings', return_value=BINDINGS))
        self.probe = self.enterContext(patch.object(api, 'probe_lan_status', return_value=lan.LanProbeResult('matched', 1, 50, 50)))

    async def _executor(self, job):
        return job()

    async def check(self, build=None):
        await api.test_lan_rpc(self.hass, self.connection, {'id': 20, 'build_id': build or api.BUILD_ID})

    async def test_pass_returns_only_compact_matching_id_evidence_from_bound_device(self):
        await self.check()
        self.probe.assert_awaited_once_with(self.device, BINDINGS)
        self.assertEqual(self.results, [(20, {'build_id': api.BUILD_ID, 'state': 'matched',
                                             'send_attempts': 1, 'request_id': 50, 'reply_id': 50})])
        self.assertFalse(self.errors)

    async def test_stale_build_fails_before_binding_or_probe(self):
        await self.check('old')
        self.context.assert_not_called()
        self.loader.assert_not_called()
        self.probe.assert_not_awaited()
        self.assertEqual(self.errors[0][1], 'build_mismatch')

    async def test_busy_does_not_queue_or_send(self):
        async with self.lock:
            await self.check()
        self.probe.assert_not_awaited()
        self.assertEqual(self.results[0][1]['state'], 'busy')
        self.assertEqual(self.results[0][1]['send_attempts'], 0)

    async def test_rebinding_while_loading_adapter_stops_before_send(self):
        self.context.side_effect = [({}, self.selected, 'map'), ({}, object(), 'map')]
        await self.check()
        self.probe.assert_not_awaited()
        self.assertEqual(self.results[0][1]['state'], 'not_sent')

    async def test_denied_binding_never_loads_or_sends(self):
        self.context.side_effect = ValueError('The configured vacuum cannot be read.')
        await self.check()
        self.loader.assert_not_called()
        self.probe.assert_not_awaited()
        self.assertEqual(self.errors[0][2], 'The configured vacuum cannot be read.')

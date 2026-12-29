"""Verify the single write adapter with an in-process fake Core-owned socket."""
import json
from types import SimpleNamespace as S
import unittest

from test_roborock_lan_probe import BINDINGS, Device, LocalChannel, V1Channel, response
from vm_adapter_test import roborock_lan_split as lan
from vm_adapter_test.roborock_lan_probe import probe_lan_status


DRY = {'status': 'ready', 'sent': False, 'segment': 3, 'endpoints_mm': [[50, 60], [70, 80]],
       'payload': {'method': 'split_segment', 'params': {'data': [3, 50, 60, 70, 80], 'need_retry': 1}}}


def rpc(request_id, **body):
    return S(payload=json.dumps({'dps': {'102': json.dumps({'id': request_id, **body})}}).encode())


class LanSplitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.local = LocalChannel()
        self.local._transport = object()
        self.device = Device(V1Channel(self.local))
        self.session = lan.connected_split_port(self.device, BINDINGS)
        self.assertIsNotNone(self.session)

    async def send(self, guard=lambda: True):
        result = await lan.send_lan_split(self.session, BINDINGS, DRY, guard, timeout=0.03)
        self.assertEqual(self.local.listeners, [self.local.core_listener])
        return result

    async def test_one_publish_retry_ack_and_terminal_id(self):
        def receive(wire):
            self.assertEqual((wire.method, wire.params), ('split_segment', DRY['payload']['params']))
            self.local.emit(S(payload=b'garbage'))
            self.local.emit(rpc(wire.id + 1, result=['ok']))
            self.local.emit(rpc(wire.id, result=['retry']))
            self.local.emit(rpc(wire.id, result=['ok']))

        self.local.on_send = receive
        result, attempts, rid = await self.send()
        self.assertEqual((result.status, result.retry_ack_seen, attempts), ('accepted', True, 1))
        self.assertEqual([(call, getattr(wire, 'id', None)) for call, wire in self.local.calls],
                         [('subscribe', None), ('publish', rid), ('unsubscribe', None)])

    async def test_unfinished_retry_is_unknown_and_is_not_replayed(self):
        self.local.on_send = lambda wire: self.local.emit(rpc(wire.id, result=['retry']))
        result, attempts, _ = await self.send()
        self.assertEqual((result.status, result.reason, result.retry_ack_seen, attempts), ('unknown', 'timeout', True, 1))
        self.assertEqual([call for call, _ in self.local.calls].count('publish'), 1)

    async def test_terminal_error_retains_numeric_code_only(self):
        self.local.on_send = lambda wire: self.local.emit(rpc(wire.id, error={'code': -10007, 'message': 'private'}))
        result, attempts, _ = await self.send()
        self.assertEqual((result.status, result.error_code, attempts), ('refused', -10007, 1))
        self.assertNotIn('private', repr(result))

    async def test_transport_replaced_after_subscribe_aborts_without_publish(self):
        self.local.before_send = lambda: setattr(self.local, '_transport', object())
        result, attempts, rid = await self.send()
        self.assertEqual((result.status, attempts, rid), ('not_sent', 0, None))
        self.assertNotIn('publish', [call for call, _ in self.local.calls])

    async def test_guard_denial_aborts_after_subscribe_without_publish(self):
        result, attempts, rid = await self.send(lambda: False)
        self.assertEqual((result.status, attempts, rid), ('not_sent', 0, None))
        self.assertNotIn('publish', [call for call, _ in self.local.calls])

    async def test_status_gate_requires_docked_live_reply(self):
        for wire_state, in_cleaning, expected in ((8, 0, 'matched'), (100, 0, 'matched'), (8, 1, 'not_docked'), (5, 0, 'not_docked')):
            self.local.on_send = lambda wire: self.local.emit(response(
                wire.id, {'state': wire_state, 'battery': 100, 'in_cleaning': in_cleaning}))
            result = await probe_lan_status(self.device, BINDINGS, require_docked=True)
            self.assertEqual(result.state, expected)

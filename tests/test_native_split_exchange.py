"""Exercise the divide contract with decoded synthetic replies, no real port."""
import asyncio
from importlib import import_module
from types import SimpleNamespace as S
import unittest

from shapely.geometry import box

from test_native_first_edit import fixture as geometry_fixture, review


exchange = import_module('vm_adapter_test.native_split_exchange')

RPC_ID = 77


def fixture():
    return {'status': 'ready', 'sent': False, 'map_flag': 1, 'map_index': 111, 'published_revision': 7,
            'segment': 3, 'endpoints_mm': [[1600, 5050], [1600, 4950]],
            'payload': {'method': 'split_segment', 'params': {'data': [3, 1600, 5050, 1600, 4950], 'need_retry': 1}}}


class FakeLocalPort:
    def __init__(self, *, on_send=None, on_subscribe=None):
        self.on_send = on_send
        self.on_subscribe = on_subscribe
        self.reply = self.disconnect = None
        self.requests = []
        self.sent = asyncio.Event()
        self.subscriptions = self.cleanups = 0

    def subscribe(self, on_reply, on_disconnect):
        if self.on_subscribe:
            self.on_subscribe(on_reply, on_disconnect)
        self.subscriptions += 1
        self.reply, self.disconnect = on_reply, on_disconnect

        def unsubscribe():
            self.cleanups += 1
            self.reply = self.disconnect = None

        return unsubscribe

    async def send_once(self, request):
        self.requests.append(request)
        self.sent.set()
        if self.on_send:
            await self.on_send(self)

    def emit(self, result, rpc_id=RPC_ID):
        self.reply({'id': rpc_id, 'result': result})


class NativeSplitExchangeTests(unittest.IsolatedAsyncioTestCase):
    async def run_exchange(self, port, *, preflight=None, request_id=RPC_ID, timeout=0.5):
        return await exchange.exchange_native_split(port, fixture() if preflight is None else preflight,
                                                    request_id=request_id, timeout=timeout)

    def assert_cleaned(self, port, *, sends=1):
        self.assertEqual((len(port.requests), port.subscriptions, port.cleanups), (sends, 1, 1))
        self.assertIsNone(port.reply)
        self.assertIsNone(port.disconnect)

    async def test_retry_keeps_exchange_pending_and_success_uses_same_id(self):
        port = FakeLocalPort()
        preflight = fixture()
        task = asyncio.create_task(self.run_exchange(port, preflight=preflight))
        try:
            await asyncio.wait_for(port.sent.wait(), 0.5)
            port.emit(['ok'], RPC_ID + 1)
            port.emit(['retry'])
            port.emit('retry')
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            port.emit(['ok'])
            result = await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(port.requests, [{'id': RPC_ID, **preflight['payload']}])
        self.assertEqual(preflight, fixture())
        self.assertEqual((result.status, result.reason, result.retry_ack_seen), ('accepted', 'terminal_ok', True))
        self.assertTrue(result.needs_map_readback)
        self.assert_cleaned(port)

    async def test_uses_wrapped_endpoints_from_real_dry_run_on_synthetic_grid(self):
        encoder = import_module('vm_adapter_test.native_split_dry_run')
        owners = {'a': box(0, 0, 8.016, 24), 'b': box(8.016, 0, 24, 24)}
        args = geometry_fixture(owners, {3: box(0, 0, 24, 24)})
        _, native, footprint, _ = args
        footprint.size = (160, 160)
        snap = {'flag': 0, 'footprint': footprint, 'content': S(map_data=S(additional_parameters={}))}
        preflight = encoder.split_dry_run(snap, {'revision': 9}, review.first_edit_review(*args), native)
        self.assertEqual(preflight['verification'], 'grid')

        async def on_send(port):
            port.emit(['retry'])
            port.emit(['ok'])
        port = FakeLocalPort(on_send=on_send)
        result = await self.run_exchange(port, preflight=preflight)
        self.assertEqual(port.requests, [{'id': RPC_ID, 'method': 'split_segment',
                         'params': {'data': [3, 1600, 3950, 1600, 3650], 'need_retry': 1}}])
        self.assertEqual((result.status, result.retry_ack_seen), ('accepted', True))
        self.assert_cleaned(port)

    async def test_immediate_reply_inside_send_is_not_lost(self):
        async def on_send(port):
            port.emit('ok')
            port.emit(['retry'])  # terminal state cannot be changed by a late ack
        port = FakeLocalPort(on_send=on_send)
        result = await self.run_exchange(port)
        self.assertEqual((result.status, result.retry_ack_seen), ('accepted', False))
        self.assert_cleaned(port)

    async def test_same_id_error_after_retry_is_a_refusal(self):
        async def on_send(port):
            port.emit(['retry'])
            port.reply({'id': RPC_ID, 'error': {'code': -1000, 'message': 'synthetic refusal'}})
        port = FakeLocalPort(on_send=on_send)
        result = await self.run_exchange(port)
        self.assertEqual((result.status, result.reason, result.retry_ack_seen, result.error_code),
                         ('refused', 'terminal_error', True, -1000))
        self.assertFalse(result.needs_map_readback)
        self.assert_cleaned(port)

    async def test_ack_only_ends_as_unknown_without_another_send(self):
        async def on_send(port):
            port.emit(['retry'])
        port = FakeLocalPort(on_send=on_send)
        result = await self.run_exchange(port, timeout=0.03)
        self.assertEqual((result.status, result.reason, result.retry_ack_seen), ('unknown', 'timeout', True))
        self.assertTrue(result.needs_map_readback)
        self.assert_cleaned(port)

    async def test_wrong_ids_and_ambiguous_replies_do_not_confirm(self):
        async def on_send(port):
            port.reply(None)
            port.emit(['retry'], RPC_ID + 1)
            port.emit(['ok'], str(RPC_ID))
            port.emit(['ok'], float(RPC_ID))
            port.reply({'id': RPC_ID + 1, 'error': {'code': -1000}})
            port.emit(['ok', 'retry'])
            port.reply({'id': RPC_ID, 'result': ['ok'], 'error': {'code': -1000}})
            port.reply({'id': RPC_ID, 'error': {'code': True}})
        port = FakeLocalPort(on_send=on_send)
        result = await self.run_exchange(port, timeout=0.03)
        self.assertEqual((result.status, result.reason, result.retry_ack_seen), ('unknown', 'timeout', False))
        self.assert_cleaned(port)

    async def test_matching_reply_seen_while_subscribing_does_not_confirm(self):
        def on_subscribe(on_reply, _):
            on_reply({'id': RPC_ID, 'result': ['ok']})
        port = FakeLocalPort(on_subscribe=on_subscribe)
        result = await self.run_exchange(port, timeout=0.03)
        self.assertEqual((result.status, result.reason), ('unknown', 'timeout'))
        self.assert_cleaned(port)

    async def test_timeout_also_covers_send_not_returning(self):
        async def on_send(port):
            port.emit(['retry'])
            await asyncio.Future()
        port = FakeLocalPort(on_send=on_send)
        result = await self.run_exchange(port, timeout=0.03)
        self.assertEqual((result.status, result.reason, result.retry_ack_seen), ('unknown', 'timeout', True))
        self.assert_cleaned(port)

    async def test_send_exception_is_unknown_and_does_not_resend(self):
        async def on_send(_):
            raise ConnectionResetError('synthetic local failure')
        port = FakeLocalPort(on_send=on_send)
        result = await self.run_exchange(port)
        self.assertEqual((result.status, result.reason), ('unknown', 'send_failed'))
        self.assert_cleaned(port)

    async def test_disconnect_after_retry_is_unknown(self):
        async def on_send(port):
            port.emit(['retry'])
            port.disconnect()
            port.emit(['ok'])
        port = FakeLocalPort(on_send=on_send)
        result = await self.run_exchange(port)
        self.assertEqual((result.status, result.reason, result.retry_ack_seen), ('unknown', 'disconnected', True))
        self.assert_cleaned(port)

    async def test_disconnect_during_subscription_prevents_dispatch(self):
        port = FakeLocalPort(on_subscribe=lambda _, disconnect: disconnect())
        result = await self.run_exchange(port)
        self.assertEqual((result.status, result.reason), ('not_sent', 'disconnected'))
        self.assert_cleaned(port, sends=0)

    async def test_failed_subscription_prevents_dispatch(self):
        def on_subscribe(*_):
            raise ConnectionError('synthetic subscribe failure')
        port = FakeLocalPort(on_subscribe=on_subscribe)
        result = await self.run_exchange(port)
        self.assertEqual((result.status, result.reason), ('not_sent', 'subscribe_failed'))
        self.assertEqual(port.requests, [])
        self.assertIsNone(port.reply)

    async def test_cancellation_propagates_and_releases_listener(self):
        port = FakeLocalPort()
        task = asyncio.create_task(self.run_exchange(port))
        try:
            await asyncio.wait_for(port.sent.wait(), 0.5)
            port.emit(['retry'])
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assert_cleaned(port)

    async def test_invalid_inputs_never_subscribe_or_send(self):
        bad_method = fixture()
        bad_method['payload']['method'] = 'merge_segment'
        bad_wrapper = fixture()
        bad_wrapper['payload']['params']['need_retry'] = True
        bad_endpoints = fixture()
        bad_endpoints['payload']['params']['data'][1] += 1
        port = FakeLocalPort()
        for kwargs in ({'preflight': {'status': 'unavailable', 'sent': False}},
                       {'preflight': bad_method}, {'preflight': bad_wrapper}, {'preflight': bad_endpoints},
                       {'request_id': True}, {'timeout': float('inf')}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                await self.run_exchange(port, **kwargs)
        self.assertEqual((len(port.requests), port.subscriptions, port.cleanups), (0, 0, 0))

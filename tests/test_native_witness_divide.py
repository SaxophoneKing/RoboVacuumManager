"""Exercise the first Divide with raw V1 grids and a stubbed LAN boundary."""
from asyncio import CancelledError, Lock
from types import SimpleNamespace as S
import unittest
from unittest.mock import AsyncMock, patch

from shapely.geometry import box

from test_roborock_coverage_adapter import adapter, content, ops
from test_room_publish_api import Store, api
from vm_adapter_test.native_split_exchange import SplitExchangeResult
from vm_adapter_test.native_witness_divide import prepare_witness_divide, verify_witness_divide


def snapshot(first=6, second=6, piece=(6, 6, 6, 6), other=7, split_x=5):
    rows = [[0] * 16 for _ in range(10)]
    for row in rows[:3]:
        row[:10] = [first*8+7]*split_x + [second*8+7]*(10-split_x)
        row[12:15] = [other*8+7]*3
    rows[6][6:10] = [(key*8+7) if key else 0 for key in piece]
    c = content(16, 10, bytes(code for row in reversed(rows) for code in row))
    c.map_data.rooms = {k: S() for k in (3, 6, 7, 8, 9)}
    return {'flag': 0, 'context': {'signature': 'frame', 'legacy_signature': 'calibration'},
            'content': c, 'footprint': adapter.read_footprint(c), 'selected': 'robot'}


def fixture():
    before = snapshot()
    shapes = (box(0, 0, 20, 12), box(20, 0, 40, 12).union(box(24, 24, 40, 28)), box(48, 0, 60, 12))
    areas = {k: S(name=k.title(), id=k, floor_id=None) for k in ('dining', 'kitchen', 'office')}
    saved = {'revision': 8, 'signature': 'frame', 'footprint': before['footprint'].identity,
             'regions': [ops.serialize_region(ops.Region(k, k, shape)) for k, shape in zip(areas, shapes, strict=True)]}
    published = {'revision': 11, 'native_sync': 'unconfirmed', 'native_divide_test': {
        'state': 'complete', 'status': 'accepted', 'segment': 3, 'send_attempts': 1,
        'readback': {'state': 'map_changed'}}}
    return before, saved, published, areas


class WitnessGeometryTests(unittest.TestCase):
    def setUp(self):
        self.before, self.saved, self.published, self.areas = fixture()
        self.run = self.prepare()

    def prepare(self, zone='kitchen', point=(28, 26)):
        return prepare_witness_divide(self.before, self.saved, self.published, self.areas, zone, list(point))

    def test_review_uses_saved_partition_and_rounded_first_step(self):
        self.assertEqual(self.run.preview['segment'], 6)
        self.assertEqual(set(self.run.preview['room_names']), {'Kitchen', 'Dining'})
        self.assertEqual(self.run.preview['marked_owner'], 'Kitchen')
        self.assertEqual(self.run.preview['detached_pieces'], 1)
        self.assertTrue(self.run.piece.equals(box(24, 24, 40, 28)))
        self.assertEqual(self.run.dry['payload'], {'method': 'split_segment', 'params': {'need_retry': 1,
            'data': [6, *self.run.preview['endpoints_mm'][0], *self.run.preview['endpoints_mm'][1]]}})
        self.assertEqual(self.prepare().baseline.stamp, self.run.baseline.stamp)
        self.assertNotEqual(self.prepare(point=(29, 26)).baseline.stamp, self.run.baseline.stamp)

    def test_point_and_whole_saved_owner_required(self):
        for zone, point, error in [('dining', (28, 26), 'does not own'), ('kitchen', (28, 4), 'detached piece'),
                                  ('kitchen', (24, 26), 'detached piece'), ('office', (28, 26), 'first-step output')]:
            with self.subTest(zone=zone, point=point), self.assertRaisesRegex(ValueError, error):
                self.prepare(zone=zone, point=point)
        self.saved['footprint'] = 'stale'
        with self.assertRaisesRegex(ValueError, 'frame and footprint'):
            self.prepare()

    def test_old_same_segment_or_other_unresolved_write_blocks(self):
        self.published['native_divide_test']['segment'] = 6
        with self.assertRaisesRegex(ValueError, 'same segment'):
            self.prepare()
        self.published['native_divide_test'].update(segment=3, status='unknown')
        with self.assertRaisesRegex(ValueError, 'unresolved native write'):
            self.prepare()

    def test_readback_uses_actual_ids_and_whole_piece(self):
        after = snapshot(first=9, second=6)
        result = verify_witness_divide(self.before, after, self.run)
        self.assertEqual(result['state'], 'verified')
        self.assertEqual({r['name']: r['segment'] for r in result['output_rooms']}, {'Dining': 9, 'Kitchen': 6})
        self.assertEqual(result['marked_piece'], {'state': 'verified', 'segment': 6, 'expected_room': 'Kitchen'})
        # The ACK is irrelevant here: swapping the island alone must fail.
        moved = verify_witness_divide(self.before, snapshot(first=9, second=6, piece=(9,)*4), self.run)
        self.assertEqual(moved['state'], 'split_observed')
        self.assertEqual(moved['marked_piece']['state'], 'wrong_output')
        torn = verify_witness_divide(self.before, snapshot(first=9, second=6, piece=(9, 9, 6, 6)), self.run)
        self.assertEqual(torn['marked_piece']['state'], 'split_or_unassigned')

    def test_same_frame_footprint_drift_is_not_full_confirmation(self):
        after = snapshot(first=9, second=6, piece=(0, 6, 6, 6))
        result = verify_witness_divide(self.before, after, self.run)
        self.assertEqual(result['state'], 'split_observed')
        self.assertEqual(result['marked_piece']['state'], 'missing_or_unassigned')
        self.assertEqual(verify_witness_divide(self.before, {**after, 'flag': 1}, self.run), {'state': 'map_changed'})
        shifted = verify_witness_divide(self.before, snapshot(first=9, second=6, split_x=4), self.run)
        self.assertEqual(shifted['state'], 'split_observed')
        self.assertEqual(shifted['cells_changed'], 3)


class WitnessRouteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.before, saved, published, self.areas = fixture()
        self.saved, self.published, self.journal = Store(saved), Store(published), Store(None)
        self.binding = ({'map_entity': 'image.robot'}, 'robot', 'image')
        self.coord = S(device=object())
        self.transport = (object(), object(), lambda: True)
        self.hass = S(async_add_executor_job=self.job, data={api._DRAFT_KEY: (self.saved, Lock()),
            api._KEY: (self.published, Lock()), api._DIAGNOSTIC_KEY: Lock(), api._LAN_RPC_KEY: Lock(),
            api._WITNESS_STORE: self.journal})
        self.result, self.errors = [], []
        self.conn = S(send_result=lambda _, r: self.result.append(r), send_error=lambda *args: self.errors.append(args[-1]))
        self.msg = dict(id=1, build_id=api.BUILD_ID, revision=saved['revision'], signature='frame',
                        footprint=self.before['footprint'].identity, zone='kitchen', point=[28, 26])
        for key, val in [('_context', self.binding), ('_upstream', (None, None)), ('select_v1_coordinator', self.coord),
                         ('_source', None), ('_choices', (self.areas, {})), ('_docked', True),
                         ('load_bindings', object()), ('connected_split_port', self.transport),
                         ('probe_lan_status', S(state='matched')), ('sleep', None)]:
            setattr(self, key, self.enterContext(patch.object(api, key, return_value=val)))
        self.refresh = self.enterContext(patch.object(api, '_refresh_diagnostic_snapshot', new_callable=AsyncMock))
        self.refresh.return_value = (self.before, 'refreshed', None, self.coord)
        self.send = self.enterContext(patch.object(api, 'send_lan_split', new_callable=AsyncMock))

    async def job(self, fn, *args):
        return fn(*args)

    async def call(self, action, **fields):
        await api.native_witness_divide(self.hass, self.conn, {**self.msg, 'action': action, **fields})

    async def review(self):
        await self.call('preview')
        self.assertFalse(self.errors)
        self.assertFalse(self.journal.writes or self.saved.writes or self.published.writes)
        self.send.assert_not_awaited()
        self.probe_lan_status.assert_not_awaited()
        return dict(stamp=self.result[-1]['stamp'], confirmation=api.WITNESS_CONFIRM)

    async def test_durable_journal_before_send_one_send_and_fresh_readback_even_without_ack(self):
        fields = await self.review()
        after = snapshot(first=9, second=6)
        self.refresh.side_effect = [(self.before, 'refreshed', None, self.coord), (after, 'refreshed', None, self.coord)]

        async def send(session, bindings, dry, guard):
            self.assertEqual(self.journal.old['receipt']['state'], 'pending')
            self.assertIn('native_wkb', self.journal.old['baseline'])
            self.assertIn('piece_wkb', self.journal.old['baseline'])
            self.assertTrue(guard())
            self.assertIs(session, self.transport)
            self.assertEqual(dry['payload']['params']['data'][0], 6)
            return SplitExchangeResult('unknown', 'timeout', True), 1, 51

        self.send.side_effect = send
        await self.call('send', **fields)
        self.assertFalse(self.errors)
        self.assertEqual(self.result[-1]['readback']['state'], 'verified')
        self.assertEqual(self.result[-1]['status'], 'unknown')
        self.assertFalse(self.saved.writes or self.published.writes)
        self.assertEqual(self.journal.old['receipt'], self.result[-1])
        await self.call('send', **fields)
        self.assertIn('already exists', self.errors[-1])
        self.send.assert_awaited_once()

    async def test_no_confirmation_stale_map_draft_stamp_or_undocked_no_write(self):
        fields = await self.review()
        for changed in ({'confirmation': ''}, {'build_id': 'stale'}, {'revision': 9}, {'stamp': 'stale'}):
            with self.subTest(changed=changed):
                await self.call('send', **{**fields, **changed})
        self._docked.return_value = False
        await self.call('send', **fields)
        self._docked.return_value = True
        self.refresh.return_value = (self.before, 'cached', 'test', self.coord)
        await self.call('send', **fields)
        self.assertEqual(len(self.errors), 6)
        self.assertFalse(self.journal.writes or self.published.writes or self.saved.writes)
        self.send.assert_not_awaited()

    async def test_cancel_after_reservation_locks_out_future_requests(self):
        fields = await self.review()
        self.send.side_effect = CancelledError
        with self.assertRaises(CancelledError):
            await self.call('send', **fields)
        self.assertEqual(self.journal.old['receipt']['state'], 'pending')
        await self.call('send', **fields)
        self.assertIn('already exists', self.errors[-1])
        self.send.assert_awaited_once()

    async def test_conclusive_wrong_piece_stops_further_reads(self):
        fields = await self.review()
        wrong = snapshot(first=9, second=6, piece=(9,)*4)
        self.refresh.side_effect = [(self.before, 'refreshed', None, self.coord), (wrong, 'refreshed', None, self.coord)]
        self.send.return_value = SplitExchangeResult('accepted', 'terminal_ok'), 1, 8
        await self.call('send', **fields)
        self.assertEqual(self.refresh.await_count, 3)  # review + prewrite + one postwrite
        self.assertEqual(self.result[-1]['readback']['marked_piece']['state'], 'wrong_output')
        self.send.assert_awaited_once()

    async def test_accepted_terminal_reply_cannot_verify_an_unchanged_cache(self):
        fields = await self.review()
        self.send.return_value = SplitExchangeResult('accepted', 'terminal_ok'), 1, 8
        self.refresh.side_effect = [(self.before, 'refreshed', None, self.coord),
                                    (self.before, 'cached', 'no replacement', self.coord),
                                    (self.before, 'refreshed', None, self.coord)]
        await self.call('send', **fields)
        self.assertEqual(self.result[-1]['readback'], {'state': 'unavailable'})
        self.send.assert_awaited_once()

    async def test_proven_pre_dispatch_stop_records_zero_and_does_not_read_back(self):
        fields = await self.review()
        self.send.return_value = SplitExchangeResult('not_sent', 'binding_or_session_changed'), 0, None
        await self.call('send', **fields)
        self.assertEqual(self.result[-1]['send_attempts'], 0)
        self.assertEqual(self.journal.old, {})
        self.assertEqual(self.refresh.await_count, 2)
        self.send.assert_awaited_once()

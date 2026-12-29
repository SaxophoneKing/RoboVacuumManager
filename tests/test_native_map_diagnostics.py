"""Test the diagnostic handler and real V1 geometry without hardware or HA writes."""
from asyncio import Lock, sleep
from copy import deepcopy
from types import SimpleNamespace as S
import unittest
from unittest.mock import AsyncMock, patch

from shapely.geometry import box

from test_room_publish_api import Store, api
from test_roborock_coverage_adapter import content, fixture_cache


class NativeMapDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # ID 4 has a detached 1-cell piece at x=0, in the intended Kitchen.
        previous = content(5, 1, bytes([31] * 5))
        self.current = content(5, 1, bytes([39, 1, 31, 39, 39]))
        self.current.map_data.rooms = {3: S(name='Parser-only name'), 4: S(name='Parser-only name')}
        self.runtime, self.ids, uid = fixture_cache(previous)
        self.coordinator = self.runtime.v1[0]
        self.home = self.coordinator.properties_api.home
        self.home._discovery_completed = True
        self.home.refresh = AsyncMock(side_effect=self.refresh)
        self.coordinator.update_map = AsyncMock(side_effect=AssertionError('Discovery-capable path called'))
        self.home.current_rooms = [S(segment_id=4, raw_name='Dining'), S(segment_id=8, raw_name='Table only')]
        selected = S(config_entry_id='config-fixture', unique_id='device-fixture')
        self.binding = ({'map_entity': 'image.fixture', 'legacy_signature': 'calibration'}, selected, uid)
        self.enterContext(patch.object(api, '_context', return_value=self.binding))
        self.enterContext(patch.object(api, '_upstream', return_value=(self.runtime, self.ids)))
        self.enterContext(patch.object(api, 'check_versions'))
        self.areas = {k.lower(): S(name=k) for k in ('Kitchen', 'Dining')}
        self.enterContext(patch.object(api, '_choices', return_value=(self.areas, {})))
        self.send = self.enterContext(patch.object(api, 'send_lan_split', new_callable=AsyncMock))
        self.draft, self.published = Store(None), Store(None)
        self.hass = S(data={api._KEY: (self.published, Lock()), api._DRAFT_KEY: (self.draft, Lock()),
                           api._DIAGNOSTIC_KEY: Lock()}, async_add_executor_job=self.job)
        self.errors, self.results = [], []
        self.conn = S(send_error=lambda *args: self.errors.append(args), send_result=lambda _, r: self.results.append(r))

    async def refresh(self):
        self.home.home_map_content[0] = self.current
        self.coordinator.properties_api.map_content.raw_api_response = self.current.raw_api_response

    async def job(self, work, *args):
        return work(*args)

    async def read(self, build=api.BUILD_ID):
        await api.native_map_diagnostics(self.hass, self.conn, {'id': 5, 'build_id': build})

    async def test_after_write_footprint_differs_but_reports_detached_piece_and_keeps_stores(self):
        original = await api._snapshot(self.hass, *self.binding)
        before_fp = original['footprint']
        self.draft.old = {'signature': original['context']['signature'], 'footprint': before_fp.identity, 'revision': 3}
        self.published.old = {**self.draft.old, 'revision': 9, 'schema': 3, 'size': [20, 4],
                              'space_calibration': 'calibration', 'native_sync': 'unconfirmed',
                              api.TEST_KEY: {'state': 'complete', 'status': 'accepted', 'segment': 3,
                                             'send_attempts': 1, 'retry_ack_seen': True,
                                             'readback': {'state': 'map_changed'}},
                              'regions': [{'id': key, 'area_id': key, 'polygons': api.shape_rings(shape)}
                                          for key, shape in [('kitchen', box(0,0,12,4)), ('dining', box(12,0,20,4))]]}
        before_stores = deepcopy((self.draft.old, self.published.old))
        await self.read()
        self.assertFalse(self.errors)
        report, = self.results
        self.assertEqual(report['freshness'], 'refreshed')
        self.assertEqual((report['active_flag'], report['map_index']), (0, 111))
        checks = report['comparison']
        self.assertEqual((checks['draft_frame'], checks['draft_footprint'], checks['published_frame'],
                          checks['published_footprint']), ('match', 'differs', 'match', 'differs'))
        self.assertEqual(report['overlap_status'], 'compared')
        ids = {r['id']: r for r in report['segments']}
        self.assertEqual(sorted(ids), [3,4,8])
        self.assertIsNone(ids[3]['name'])
        self.assertEqual(ids[4]['name'], 'Dining')
        self.assertEqual(ids[4]['component_count'], 2)
        self.assertEqual(ids[4]['small_pieces'][0], {'area_px2': 16, 'bounds': [0, 0, 4, 4],
                                                     'published_overlaps': [{'area_name': 'Kitchen', 'px2': 16}]})
        self.assertIsNone(ids[8]['area_px2'])
        self.assertEqual(report['divide_receipt']['readback'], 'map_changed')
        self.assertTrue(report['divide_receipt']['unconfirmed'])
        self.assertEqual((self.draft.old, self.published.old), before_stores)
        self.assertFalse(self.draft.writes or self.published.writes)
        self.home.refresh.assert_awaited_once()
        self.coordinator.update_map.assert_not_awaited()
        self.send.assert_not_awaited()

    async def test_changed_frame_skips_area_overlay_but_still_reports_native_ids(self):
        self.published.old = {'schema': 3, 'signature': 'another frame', 'regions': ['not decoded'], 'revision': 9}
        await self.read()
        report, = self.results
        self.assertEqual(report['comparison']['published_frame'], 'differs')
        self.assertEqual(report['overlap_status'], 'frame_not_verified')
        self.assertEqual([r['id'] for r in report['segments']], [3,4,8])

    async def test_no_saved_layout_or_discovery_still_reports_verified_cache(self):
        self.home._discovery_completed = False
        await self.read()
        report, = self.results
        self.assertEqual(report['freshness'], 'cached')
        self.assertIsNone(report['comparison']['draft_revision'])
        self.assertIn('No refresh was requested', report['warning'])
        self.home.refresh.assert_not_awaited()

    async def test_refresh_timeout_distinguishes_cache_from_no_result(self):
        async def slow():
            await sleep(60)
        self.home.refresh.side_effect = slow
        with patch.object(api, '_NATIVE_REFRESH_SECONDS', .01):
            await self.read()
            self.assertEqual(self.results[-1]['freshness'], 'cached')
            self.assertIn('timeout', self.results[-1]['warning'])
            self.coordinator.last_update_success = False
            await self.read()
        self.assertIn('No confirmed active cached map', self.errors[-1][-1])
        self.assertEqual(len(self.results), 1)

    async def test_read_deadline_and_stale_client_return_explicit_errors(self):
        await self.read('old build')
        self.assertEqual(self.errors[-1][1], 'build_mismatch')
        self.home.refresh.assert_not_awaited()
        async def slow():
            await sleep(60)
        self.home.refresh.side_effect = slow
        with patch.object(api, '_DIAGNOSTIC_SECONDS', .01):
            await self.read()
        self.assertEqual(self.errors[-1][1], 'diagnostics_timeout')
        self.assertFalse(self.hass.data[api._DIAGNOSTIC_KEY].locked())

    async def test_no_replacement_snapshot_is_labeled_cached(self):
        self.home.refresh.side_effect = None
        await self.read()
        report, = self.results
        self.assertEqual(report['freshness'], 'cached')
        self.assertIn('no replacement', report['warning'])

    async def test_concurrent_diagnostic_is_refused_without_a_second_read(self):
        async with self.hass.data[api._DIAGNOSTIC_KEY]:
            await self.read()
        self.assertEqual(self.errors[-1][1], 'diagnostics_busy')
        self.home.refresh.assert_not_awaited()

    async def test_live_divide_is_rejected_before_any_room_store_or_map_access(self):
        with patch.object(api, '_context', side_effect=AssertionError('Map should not be read')) as resolve:
            await api.robot_room_draft(S(data={}), self.conn, {'id': 2, 'action': 'native_divide_test'})
        resolve.assert_not_called()
        self.assertEqual(self.errors[-1][1], 'divide_paused')
        self.send.assert_not_awaited()

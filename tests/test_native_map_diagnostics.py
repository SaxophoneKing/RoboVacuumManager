"""Test the diagnostic handler and real V1 geometry without hardware or HA writes."""
from asyncio import Lock, sleep
from base64 import b64decode
from copy import deepcopy
from types import SimpleNamespace as S
import unittest
from unittest.mock import AsyncMock, patch

from shapely.geometry import box

from test_room_publish_api import Store, api
from vm_adapter_test.room_layout import shape_of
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

    def region(self, key, area, x0, x1):
        return {'id': key, 'area_id': area, 'polygons': api.shape_rings(box(x0, 0, x1, 4))}

    async def test_after_write_footprint_differs_but_reports_detached_piece_and_keeps_stores(self):
        original = await api._snapshot(self.hass, *self.binding)
        before_fp = original['footprint']
        self.draft.old = {'signature': original['context']['signature'], 'footprint': before_fp.identity, 'revision': 3,
                          'new_rooms': [{'id': 'planned', 'name': 'Hall', 'floor_id': None}],
                          'regions': [self.region('k', 'kitchen', 0, 10), self.region('p', 'planned', 9, 11),
                                      self.region('m', 'removed', 9.5, 10.5), self.region('u', None, 16, 20)]}
        self.published.old = {**{k: self.draft.old[k] for k in ('signature', 'footprint')},
                              'revision': 9, 'schema': 3, 'size': [20, 4],
                              'space_calibration': 'calibration', 'native_sync': 'unconfirmed',
                              api.TEST_KEY: {'state': 'complete', 'status': 'accepted', 'segment': 3,
                                             'send_attempts': 1, 'retry_ack_seen': True,
                                             'readback': {'state': 'map_changed'}},
                              'regions': [self.region('k', 'kitchen', 0, 12), self.region('d', 'dining', 12, 20)]}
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
        preview = report['recovery']
        self.assertEqual(b64decode(preview['image']), self.current.image_content)
        refs = preview['references']
        draft, published = refs['draft'], refs['published']
        self.assertEqual((draft['state'], published['state']), ('ready', 'ready'))
        self.assertEqual((draft['revision'], published['revision']), (3, 9))
        self.assertEqual([(r['assignment'], r['name']) for r in draft['rooms']],
                         [('area', 'Kitchen'), ('pending', 'Hall'), ('missing', 'removed'), ('unassigned', None)])
        self.assertEqual([r['name'] for r in published['rooms']], ['Kitchen', 'Dining'])
        self.assertEqual(draft['rooms'][0]['polygons'], self.draft.old['regions'][0]['polygons'])
        for key, expected in [('gaps', box(11, 0, 16, 4)), ('overlaps', box(9, 0, 10.5, 4)),
                              ('outside', box(4, 0, 8, 4))]:
            mask = draft[key]
            self.assertEqual(mask['px2'], expected.area)
            self.assertTrue(shape_of({'polygons': mask['polygons']}, [20, 4])[0].equals(expected))
        self.assertEqual(published['gaps'], {'px2': 0, 'polygons': []})
        self.assertEqual(published['overlaps'], {'px2': 0, 'polygons': []})
        repair = published['repair']
        self.assertEqual(repair['state'], 'ready')
        self.assertEqual(repair['gaps'], [])
        self.assertTrue(shape_of(repair['rooms'][0], [20, 4])[0].equals(box(0, 0, 4, 4).union(box(8, 0, 12, 4))))
        self.assertNotIn('repair', draft)
        choices = preview['native_intersections']['choices']
        kitchen = next(row for row in choices if row['segment'] == 4 and row['area_name'] == 'Kitchen')
        self.assertEqual(kitchen['px2'], 16)
        self.assertTrue(shape_of({'polygons': kitchen['polygons']}, [20, 4])[0].equals(box(0, 0, 4, 4)))
        await api.robot_room_draft(self.hass, self.conn, {'id': 6, 'action': 'get'})
        editable = self.results[-1]
        self.assertTrue(editable['stale'])
        self.assertEqual(editable['regions'], [])  # Recovery data is never loaded as an editable draft.
        self.assertEqual(editable[api.TEST_KEY]['readback']['state'], 'map_changed')
        self.assertFalse(editable['live_divide_enabled'])
        self.assertEqual((self.draft.old, self.published.old), before_stores)
        self.assertFalse(self.draft.writes or self.published.writes)
        self.home.refresh.assert_awaited_once()
        self.coordinator.update_map.assert_not_awaited()
        self.send.assert_not_awaited()

    async def test_main_piece_crossing_uses_current_layout_not_historical_receipt(self):
        self.current = content(5, 1, bytes([31, 31, 55, 55, 55]))
        self.current.map_data.rooms = {3: S(), 6: S()}
        self.home.current_rooms = [S(segment_id=3, raw_name='Kitchen'), S(segment_id=6, raw_name='Dining')]
        fp = await api._snapshot(self.hass, *self.binding)
        self.published.old = {'schema': 3, 'revision': 10, 'size': [20, 4],
                              'signature': fp['context']['signature'], 'footprint': fp['footprint'].identity,
                              'space_calibration': 'calibration', 'native_sync': 'unconfirmed',
                              api.TEST_KEY: {'state': 'complete', 'status': 'accepted', 'segment': 3,
                                             'published_revision': 9, 'readback': {'state': 'map_changed'}},
                              'regions': [self.region('k', 'kitchen', 0, 10), self.region('d', 'dining', 10, 20)]}
        stored = deepcopy(self.published.old)
        await self.read()
        report, = self.results
        receipt = report['divide_receipt']
        self.assertEqual((receipt['published_revision'], receipt['readback'], receipt['baseline_recorded']),
                         (9, 'map_changed', False))
        self.assertEqual(report['comparison']['published_revision'], 10)
        overlay = report['recovery']['native_intersections']
        crossing = overlay['choices'][0]
        self.assertEqual((crossing['segment'], crossing['area_name'], crossing['larger_overlap_area'], crossing['px2']),
                         (6, 'Kitchen', 'Dining', 8))
        self.assertTrue(shape_of({'polygons': overlay['outlines']['6']}, [20, 4])[0].equals(box(8, 0, 20, 4)))
        self.assertTrue(shape_of({'polygons': crossing['polygons']}, [20, 4])[0].equals(box(8, 0, 10, 4)))
        self.assertEqual(self.published.old, stored)
        self.assertFalse(self.published.writes or self.draft.writes)
        self.send.assert_not_awaited()

    async def test_sequence_previews_published_and_draft_independently_on_the_same_fresh_read(self):
        self.current = content(5, 1, bytes([31, 31, 55, 55, 55]))
        self.current.map_data.rooms = {3: S(), 6: S()}
        self.home.current_rooms = [S(segment_id=3), S(segment_id=6)]
        before = await api._snapshot(self.hass, *self.binding)
        signature = before['context']['signature']
        # The published border needs a native correction, while the unassigned
        # draft already aligns. Geometry can be compared despite footprint drift.
        self.published.old = {'schema': 3, 'revision': 11, 'size': [20, 4], 'signature': signature,
                              'footprint': 'older fingerprint', 'space_calibration': 'calibration',
                              'native_sync': 'unconfirmed', api.TEST_KEY: {'status': 'accepted',
                                  'readback': {'state': 'map_changed'}, 'published_revision': 9},
                              'regions': [self.region('k', 'kitchen', 0, 12), self.region('d', 'dining', 12, 20)]}
        self.draft.old = {'revision': 5, 'signature': signature, 'footprint': 'older fingerprint',
                          'regions': [self.region('a', None, 0, 8), self.region('b', None, 8, 20)]}
        stored = deepcopy((self.draft.old, self.published.old))
        await self.read()
        report, = self.results
        refs = report['recovery']['references']
        self.assertEqual((refs['published']['footprint'], refs['draft']['footprint']), ('differs', 'differs'))
        published = refs['published']['sequence']
        self.assertEqual((published['state'], refs['draft']['sequence']['state']), ('planned', 'matches'))
        self.assertEqual([step['kind'] for step in published['steps']], ['divide', 'merge'])
        self.assertEqual(published['steps'][0]['inputs'], ['N6'])
        self.assertEqual(published['steps'][1]['primary'], 'N3')
        self.assertTrue(report['divide_receipt']['unconfirmed'])
        self.assertEqual(report['divide_receipt']['readback'], 'map_changed')
        self.assertEqual((self.draft.old, self.published.old), stored)
        self.assertFalse(self.published.writes or self.draft.writes)
        self.send.assert_not_awaited()
        await self.read()  # fixture returns the same content object on re-read
        self.assertEqual(self.results[-1]['recovery']['references']['published']['sequence']['state'],
                         'needs_fresh_map')

    async def test_changed_frame_skips_area_overlay_but_still_reports_native_ids(self):
        self.published.old = {'schema': 3, 'signature': 'another frame', 'regions': ['not decoded'], 'revision': 9}
        await self.read()
        report, = self.results
        self.assertEqual(report['comparison']['published_frame'], 'differs')
        self.assertEqual(report['overlap_status'], 'frame_not_verified')
        published = report['recovery']['references']['published']
        self.assertEqual(published['state'], 'frame_not_verified')
        self.assertNotIn('repair', published)
        self.assertIsNone(report['recovery']['image'])
        self.assertEqual([r['id'] for r in report['segments']], [3,4,8])

    async def test_each_reference_is_gated_independently_on_its_binding(self):
        before = await api._snapshot(self.hass, *self.binding)
        signature = before['context']['signature']
        self.draft.old = {'signature': signature, 'revision': 3, 'regions': [self.region('k', 'kitchen', 0, 20)]}
        self.published.old = {**self.draft.old, 'schema': 3, 'size': [20, 4], 'space_calibration': 'changed'}
        await self.read()
        self.assertFalse(self.errors)
        preview = self.results[-1]['recovery']
        refs = preview['references']
        self.assertEqual(refs['draft']['state'], 'ready')
        self.assertEqual(refs['published']['state'], 'frame_not_verified')
        self.assertNotIn('rooms', refs['published'])
        self.assertEqual(preview['native_intersections']['choices'], [])
        self.assertIsNotNone(preview['image'])

    async def test_bad_saved_geometry_does_not_hide_diagnostics(self):
        original = await api._snapshot(self.hass, *self.binding)
        self.draft.old = {'signature': original['context']['signature'], 'revision': 3, 'regions': [self.region('k', 'kitchen', 0, 21)]}
        await self.read()
        self.assertFalse(self.errors)
        report, = self.results
        self.assertEqual(report['recovery']['references']['draft']['state'], 'unavailable')
        self.assertIsNone(report['recovery']['image'])
        self.assertTrue(report['segments'])

    async def test_no_saved_layout_or_discovery_still_reports_verified_cache(self):
        self.home._discovery_completed = False
        await self.read()
        report, = self.results
        self.assertEqual(report['freshness'], 'cached')
        self.assertIsNone(report['comparison']['draft_revision'])
        self.assertIn('No refresh was requested', report['warning'])
        self.home.refresh.assert_not_awaited()

    async def test_repair_only_on_fresh_classified_snapshot(self):
        original = await api._snapshot(self.hass, *self.binding)
        self.published.old = {'schema': 3, 'revision': 10, 'size': [20, 4],
                              'signature': original['context']['signature'],
                              'footprint': original['footprint'].identity, 'space_calibration': 'calibration',
                              'regions': [self.region('k', 'kitchen', 0, 20)]}
        self.home._discovery_completed = False
        await self.read()
        cached = self.results[-1]
        self.assertEqual(cached['freshness'], 'cached')
        self.assertEqual(cached['recovery']['references']['published']['repair'], {'state': 'needs_fresh_map'})
        self.home._discovery_completed = True
        self.current = content(5, 1, bytes([39, 7, 3, 39, 39]))
        await self.read()
        report = self.results[-1]
        self.assertEqual(report['freshness'], 'refreshed')
        self.assertEqual((report['scan_cells'], report['unknown_cells']), (1, 1))
        ref = report['recovery']['references']['published']
        self.assertEqual(ref['state'], 'ready')  # The original diagnostic remains visible.
        self.assertEqual(ref['repair'], {'state': 'unclassified_floor'})
        self.assertFalse(self.draft.writes or self.published.writes)
        self.send.assert_not_awaited()

    async def review_repair(self, *, regions=None):
        initial = await api._snapshot(self.hass, *self.binding)
        rooms = regions or [self.region('k', 'kitchen', 1, 6), self.region('d', 'dining', 10, 16)]
        self.draft.old = {'signature': initial['context']['signature'], 'revision': 4,
                          'footprint': initial['footprint'].identity, 'regions': rooms, 'new_rooms': []}
        self.published.old = {**self.draft.old, 'schema': 3, 'revision': 10, 'size': [20, 4],
                              'space_calibration': 'calibration', 'robot_draft_revision': 4,
                              'native_sync': 'unconfirmed', api.TEST_KEY: {'status': 'accepted',
                                  'published_revision': 9, 'readback': {'state': 'map_changed'}}}
        self.set_repair_floor()
        await self.read()
        self.assertFalse(self.errors)
        return self.results[-1]['recovery']['references']['published']['repair']

    def set_repair_floor(self, raw=(31, 31, 31, 1, 31), seq=24):
        self.current = content(5, 1, bytes(raw))
        self.current.map_data.additional_parameters['map_sequence'] = seq
        raw_map = self.current.raw_api_response
        self.current.raw_api_response = raw_map[:16] + seq.to_bytes(4, 'little') + raw_map[20:]

    async def commit_repair(self, plan, choices=None, **overrides):
        await api.save_repair_draft(self.hass, self.conn, {
            'id': 6, 'build_id': api.BUILD_ID, 'stamp': plan['save'].get('stamp', 'invalid'),
            'draft_revision': 4, 'published_revision': 10,
            'choices': [[1, 1], [2, 0]] if choices is None else choices, **overrides})

    async def test_repair_saves_only_draft_with_ambiguous_and_isolated_choices(self):
        plan = await self.review_repair()
        self.assertEqual([gap['rooms'] for gap in plan['gaps']], [[0], [0, 1], []])
        self.assertEqual(plan['save']['draft_revision'], 4)
        self.assertFalse(self.draft.writes or self.published.writes)
        published = deepcopy(self.published.old)
        self.set_repair_floor(seq=25)  # Fresh content and new sequence, same geometry.
        await self.commit_repair(plan)
        self.assertFalse(self.errors)
        self.assertEqual(self.results[-1], {'draft_revision': 5, 'published_revision': 10})
        self.assertEqual(len(self.draft.writes), 1)
        self.assertEqual(self.published.old, published)
        self.assertFalse(self.published.writes)
        draft = self.draft.old
        self.assertEqual([(row['id'], row['area_id']) for row in draft['regions']], [('k', 'kitchen'), ('d', 'dining')])
        self.assertTrue(shape_of(draft['regions'][0], [20, 4])[0].equals(box(0, 0, 6, 4).union(box(16, 0, 20, 4))))
        self.assertTrue(shape_of(draft['regions'][1], [20, 4])[0].equals(box(6, 0, 12, 4)))
        self.assertFalse(draft['new_rooms'])
        await api.robot_room_draft(self.hass, self.conn, {'id': 7, 'action': 'get'})
        restored = self.results[-1]
        self.assertEqual((restored['revision'], restored['published_revision'], restored['stale'], restored['published']),
                         (5, 10, False, False))
        self.assertEqual(restored[api.TEST_KEY], published[api.TEST_KEY])
        self.assertFalse(restored['live_divide_enabled'])
        self.home.refresh.assert_awaited()
        self.assertEqual(self.home.refresh.await_count, 2)
        self.coordinator.update_map.assert_not_awaited()
        self.send.assert_not_awaited()
        self.set_repair_floor(seq=26)
        await self.commit_repair(plan)  # Replay cannot overwrite draft 5.
        self.assertIn('saved draft or published layout changed', self.errors[-1][-1])
        self.assertEqual(len(self.draft.writes), 1)

    async def test_repair_refuses_a_floor_patch_that_moved_without_changing_floor_area(self):
        plan = await self.review_repair()
        self.set_repair_floor(raw=(31, 31, 31, 31, 1), seq=25)
        before = deepcopy((self.draft.old, self.published.old))
        await self.commit_repair(plan)
        self.assertIn('floor, saved references, or Area names changed', self.errors[-1][-1])
        self.assertEqual((self.draft.old, self.published.old), before)
        self.assertFalse(self.draft.writes or self.published.writes)
        self.send.assert_not_awaited()

    async def test_repair_requires_every_choice_and_rejects_duplicate_or_unrelated_candidates(self):
        plan = await self.review_repair()
        for choices, message in (([[1, 1]], 'Assign every remaining gap'),
                                 ([[1, 1], [1, 0]], 'repeated'),
                                 ([[0, 1], [1, 1], [2, 0]], 'Only a listed room'),
                                 ([[1, 2], [2, 0]], 'Invalid'),
                                 ([[1, True], [2, 0]], 'Invalid')):
            with self.subTest(choices=choices):
                self.set_repair_floor()
                await self.commit_repair(plan, choices=choices)
                self.assertIn(message, self.errors[-1][-1])
                self.assertFalse(self.draft.writes or self.published.writes)
        self.send.assert_not_awaited()

    async def test_repair_rejects_stale_saved_references_area_names_and_cached_reads(self):
        plan = await self.review_repair()
        self.published.old['revision'] = 11
        self.set_repair_floor()
        await self.commit_repair(plan)
        self.assertIn('saved draft or published layout changed', self.errors[-1][-1])
        self.published.old['revision'] = 10
        self.areas['dining'] = S(name='Dining renamed')
        self.set_repair_floor()
        await self.commit_repair(plan)
        self.assertIn('Area names changed', self.errors[-1][-1])
        self.home.refresh.side_effect = None
        await self.commit_repair(plan)
        self.assertIn('No fresh map was confirmed', self.errors[-1][-1])
        self.assertFalse(self.draft.writes or self.published.writes)
        self.send.assert_not_awaited()

    async def test_repair_refuses_when_a_new_cached_map_arrives_during_validation(self):
        plan = await self.review_repair()
        self.set_repair_floor()

        async def job(work, *args):
            result = work(*args)
            if work is api.build_repaired_draft:
                self.set_repair_floor(raw=(31, 31, 31, 31, 1), seq=26)
                await self.refresh()
            return result

        self.hass.async_add_executor_job = job
        await self.commit_repair(plan)
        self.assertIn('map updated during this edit', self.errors[-1][-1])
        self.assertFalse(self.draft.writes or self.published.writes)
        self.send.assert_not_awaited()

    async def test_repair_overlaps_or_missing_areas_remain_preview_only(self):
        for first, blocker, error in ((self.region('k', 'kitchen', 0, 11), 'overlap', 'overlapping outlines'),
                                     (self.region('k', 'deleted', 0, 6), 'area', 'existing Home Assistant Area')):
            with self.subTest(blocker=blocker):
                plan = await self.review_repair(regions=[first, self.region('d', 'dining', 10, 16)])
                self.assertEqual(plan['save'], {'blocked': blocker})
                self.set_repair_floor()
                await self.commit_repair(plan)
                self.assertIn(error, self.errors.pop()[-1])
                self.assertFalse(self.draft.writes or self.published.writes)
        self.send.assert_not_awaited()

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

"""Offline native-workspace geometry, source guards and storage isolation."""
from asyncio import Lock
from base64 import b64decode
from copy import deepcopy
from dataclasses import replace
from importlib import import_module
from types import SimpleNamespace as S
import sys
import unittest
from unittest.mock import AsyncMock, patch

from shapely import from_wkb, union_all
from shapely.geometry import LineString, box

from test_room_publish_api import Store, api
from test_roborock_coverage_adapter import adapter, content

robot = import_module('vm_adapter_test.robot_room_draft')
planner = import_module('vm_adapter_test.native_sequence_plan')


def raw(key, shape):
    return {'id': key, 'area_id': None, 'polygons': robot.serialize_region(robot.Region(key, None, shape))['polygons']}


def fp(shape, surface=None):
    return S(shape=shape, size=(120, 100), frame=(4,), unresolved=0, surface=surface)


def selected(preview, choice='drawn'):
    return next(o['changes'] for o in preview['choices'] if o['id'] == choice)


class RobotDraftTests(unittest.TestCase):
    def test_seed_uses_robot_labels_and_preserves_unlabeled_traversable_floor(self):
        c = content(5, 1, bytes([15, 15, 23, 255, 1]))
        c.map_data.rooms = {1: S(name='Do not copy me'), 2: S(name='Also not copied')}
        f = adapter.read_footprint(c)
        seeded = robot.seed({'footprint': f, 'content': c})
        self.assertEqual([r['id'] for r in seeded], ['robot-1', 'robot-2', 'robot-unlabeled'])
        self.assertTrue(all(r['area_id'] is None for r in seeded))
        ownership = robot.verified(f, seeded)
        self.assertTrue(ownership['robot-1'].equals(box(0, 0, 8, 4)))
        self.assertTrue(ownership['robot-2'].equals(box(8, 0, 12, 4)))
        self.assertTrue(ownership['robot-unlabeled'].equals(box(12, 0, 16, 4)))

    def test_repeat_divides_span_holes_and_detached_islands_without_moving_neighbor(self):
        bedroom = box(88, 0, 120, 84)
        fragment = box(68, 90, 72, 96)
        big = box(0, 0, 88, 84).difference(box(31, 21, 49, 52)).union(fragment)
        f = fp(big.union(bedroom))
        neighbor = raw('bedroom', bedroom)
        first = selected(robot.preview(f, [raw('a', big), neighbor], 'divide', 'a', points=[[37, 0], [41, 84]], new_id='b'))
        self.assertEqual(len(first), 2)
        first_shapes = robot.verified(f, first + [neighbor])
        self.assertTrue(first_shapes['bedroom'].equals(bedroom))
        self.assertTrue(any(s.covers(fragment) for k, s in first_shapes.items() if k != 'bedroom'))
        second = selected(robot.preview(f, first + [neighbor], 'divide', 'a', points=[[0, 40], [41, 40]], new_id='c'))
        shapes = robot.verified(f, second + [first[1], neighbor])
        self.assertTrue(shapes['bedroom'].equals(bedroom))
        self.assertTrue(union_all(list(shapes.values())).equals(f.shape))
        self.assertEqual(len(shapes), 4)

    def test_short_line_does_not_cut_remote_arm_or_island(self):
        u = union_all([box(0, 0, 68, 20), box(0, 20, 20, 80), box(48, 20, 68, 80)])
        island = box(88, 30, 96, 62)
        f = fp(u.union(island))
        source = [raw('a', f.shape)]
        cuts = selected(robot.preview(f, source, 'divide', 'a', points=[[0, 45], [20, 45]], new_id='b'))
        parts = robot.verified(f, cuts)
        self.assertTrue(any(s.covers(box(48, 20, 68, 80)) for s in parts.values()))
        self.assertTrue(any(s.covers(island) for s in parts.values()))
        with self.assertRaisesRegex(ValueError, 'edge to edge'):
            robot.preview(f, source, 'divide', 'a', points=[[7, 45], [13, 45]], new_id='b')

    def test_split_across_wall_gap_and_merge_without_inventing_floor(self):
        a, b = box(0, 0, 15, 32), box(21, 0, 56, 32)
        f = fp(a.union(b))
        cut = selected(robot.preview(f, [raw('a', f.shape)], 'divide', 'a', points=[[18, 0], [18, 32]], new_id='b'))
        p = robot.preview(f, cut, 'merge', 'a', 'b')
        self.assertTrue(p['separate_pieces'])
        merged = robot.verified(f, selected(p, 'merge'))['a']
        self.assertTrue(merged.equals(f.shape))
        self.assertFalse(merged.intersects(box(16, 0, 20, 32)))

    def test_hallway_recipe_splits_two_wrong_zones_then_merges_the_hall_parts(self):
        nursery = box(0, 0, 24, 32)
        entry = box(48, 24, 84, 45)
        left_hall, right_hall = box(0, 32, 48, 45), box(48, 45, 84, 60).union(box(48, 30, 56, 45))
        initial = [raw('native-4', nursery.union(left_hall)),
                   raw('native-5', entry.difference(right_hall).union(right_hall)),
                   raw('bed', box(84, 24, 120, 45))]
        floor = fp(union_all([nursery, entry, left_hall, right_hall, box(84, 24, 120, 45)]))
        first = selected(robot.preview(floor, initial, 'divide', 'native-4', points=[[0, 32], [48, 32]], new_id='left'))
        second = selected(robot.preview(floor, first + initial[1:], 'divide', 'native-5', points=[[48, 45], [84, 45]], new_id='right'))
        out = first + second + initial[2:]
        shapes = robot.verified(floor, out)
        left = next(k for k,s in shapes.items() if s.equals(left_hall))
        right = next(k for k,s in shapes.items() if s.equals(box(48, 45, 84, 60)))
        merge = selected(robot.preview(floor, out, 'merge', left, right), 'merge')
        shapes = robot.verified(floor, [r for r in out if r['id'] not in (left, right)] + merge)
        self.assertTrue(shapes[left].equals(left_hall.union(box(48, 45, 84, 60))))
        self.assertTrue(shapes['bed'].equals(box(84, 24, 120, 45)))

    def test_manual_divide_ignores_carpet_but_keeps_the_verified_robot_divider(self):
        f = fp(box(0, 0, 70, 64), LineString([(25, 0), (25, 28), (26, 28), (26, 64)]))
        native = {1: box(0, 0, 30, 64), 2: box(30, 0, 70, 64)}
        out = robot.preview(f, [raw('a', f.shape)], 'divide', 'a', points=[[28, 0], [28, 64]], new_id='b', native=native)
        self.assertEqual([o['id'] for o in out['choices']], ['drawn', 'robot'])
        for o in out['choices']:
            parts = robot.verified(f, o['changes'])
            self.assertEqual(len(parts), 2)
        exact = robot.verified(f, selected(out, 'robot'))
        self.assertTrue(any(s.equals(native[1]) for s in exact.values()))
        drawn = robot.verified(f, selected(out))
        self.assertTrue(any(s.equals(box(0, 0, 28, 64)) for s in drawn.values()))

    def test_complete_piece_is_transferred_from_all_local_owners_and_can_unblock_a_divide(self):
        dining, kitchen = box(0, 0, 20, 12), box(20, 0, 40, 12)
        left, right = box(24, 24, 32, 28), box(32, 24, 40, 28)
        piece = left.union(right)
        neighbor = box(48, 0, 60, 12)
        floor = S(size=(64, 40), frame=(30, 40, 16, 10, 4), unresolved=0,
                  shape=union_all([dining, kitchen, piece, neighbor]))
        native = {6: union_all([dining, kitchen, piece]), 7: neighbor}
        raw_draft = [raw('dining', dining.union(left)), raw('kitchen', kitchen.union(right)), raw('other', neighbor)]
        old = deepcopy(raw_draft)
        before = planner.simulate_sequence(floor, native, list(robot.verified(floor, raw_draft).values()))
        self.assertFalse(before['steps'])
        self.assertIn('detached_owner_unresolved', [c['reason'] for c in before['blockers'][0]['checks']])
        with patch.object(robot, '_native', return_value=native):
            preview = robot.preview_detached_transfer({'footprint': floor}, raw_draft, 'kitchen', [27, 26])
        self.assertEqual(raw_draft, old)
        self.assertEqual(preview['segment'], 6)
        self.assertTrue(robot.shape_of({'polygons': preview['piece']}, floor.size)[0].equals(piece))
        changes = selected(preview, 'detached')
        self.assertEqual([r['id'] for r in changes], ['dining', 'kitchen'])
        updated = robot.verified(floor, changes + [raw_draft[2]])
        self.assertTrue(updated['kitchen'].equals(kitchen.union(piece)))
        self.assertTrue(updated['dining'].equals(dining))
        self.assertTrue(updated['other'].equals(neighbor))
        after = planner.simulate_sequence(floor, native, list(updated.values()))
        self.assertEqual(after['state'], 'planned')
        step, = after['steps']
        self.assertEqual((step['kind'], step['inputs'], step['detached_pieces']), ('divide', ['N6'], 1))
        self.assertEqual(len(after['final']), 3)

    def test_transfer_rejects_bad_clicks_main_components_empty_zones_and_no_op(self):
        core, patch_floor = box(0, 0, 40, 12), box(8, 20, 16, 24)
        f = fp(core.union(patch_floor))
        snap = {'footprint': f}
        layout = [raw('main', core), raw('isolated', patch_floor)]
        with patch.object(robot, '_native', return_value={6: f.shape}):
            for click, error in (([8, 22], 'away from its edge'), ([24, 30], 'verified native'),
                                 ([8, 4], 'main component'), ([float('nan'), 5], 'inside the detached'),
                                 ([True, 22], 'inside the detached'), ([9, 22], 'empty a draft zone')):
                with self.subTest(click=click), self.assertRaisesRegex(ValueError, error):
                    robot.preview_detached_transfer(snap, layout, 'main', click)
            with self.assertRaisesRegex(ValueError, 'already owns'):
                robot.preview_detached_transfer(snap, layout, 'isolated', [9, 22])
            with self.assertRaisesRegex(ValueError, 'destination zone'):
                robot.preview_detached_transfer(snap, layout, 'unknown', [9, 22])

    def test_bad_input_outside_floor_overlap_void_area_and_nan_are_rejected(self):
        f = fp(box(0, 0, 80, 80).difference(box(10, 10, 11, 11)))
        for invalid in [[raw('whole', box(0, 0, 80, 80))],
                        [raw('whole', f.shape), raw('extra', box(30, 30, 40, 40))],
                        [raw('part', box(15, 15, 40, 40))]]:
            with self.assertRaisesRegex(ValueError, 'exactly once'):
                robot.verified(f, invalid)
        with self.assertRaisesRegex(ValueError, 'not Area'):
            robot.verified(f, [{**raw('whole', f.shape), 'area_id': 'kitchen'}])
        with self.assertRaisesRegex(ValueError, 'two points'):
            robot.preview(f, [raw('whole', f.shape)], 'divide', 'whole', points=[[float('nan'), 0], [20, 80]], new_id='b')


class RobotDraftApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.content = content(4, 2, bytes([15, 15, 23, 23]*2))
        self.content.map_data.rooms = {1: S(name='old'), 2: S(name='also old')}
        self.floor = adapter.read_footprint(self.content)
        self.snap = {'footprint': self.floor, 'content': self.content, 'context': {'signature': 'active'}}
        self.published = Store({'revision': 44, 'regions': [{'area_id': 'old'}]})
        self.private = Store(None)
        self.hass = S(data={api._KEY: (self.published, Lock()), api._DRAFT_KEY: (self.private, Lock())},
                      async_add_executor_job=self.job)
        self.results, self.errors = [], []
        self.connection = S(send_error=lambda *x: self.errors.append(x[-1]), send_result=lambda _, v: self.results.append(v))
        self.enterContext(patch.object(api, '_context', return_value=({'map_entity': 'image.fixture'}, None, None)))
        self.enterContext(patch.object(api, '_snapshot', side_effect=self.snapshot))
        self.source = self.enterContext(patch.object(api, '_source'))
        self.enterContext(patch.object(api, '_choices', side_effect=AssertionError('Area query in geometry workspace')))
        self.enterContext(patch.object(api, 'sync_after_publish', side_effect=AssertionError('Robot write in geometry workspace')))

    async def snapshot(self, *_):
        return self.snap

    async def job(self, func, *args):
        return func(*args)

    async def command(self, action, **kwargs):
        await api.robot_room_draft(self.hass, self.connection, {'action': action, 'id': 1, **{'signature': 'active', 'footprint': self.floor.identity, 'revision': 0, **kwargs}})

    async def test_seed_preview_save_reopen_keep_published_and_areas_unchanged(self):
        await self.command('get')
        self.assertEqual(self.results[-1]['regions'], [])
        await self.command('start')
        regions = self.results[-1]['regions']
        await self.command('divide', regions=regions, first='robot-1', points=[[0, 4], [8, 4]], new_id='new')
        areas_free = selected(self.results[-1]) + [regions[1]]
        self.assertFalse(self.private.writes)
        await self.command('save', regions=areas_free)
        self.assertEqual(self.private.old['revision'], 1)
        await self.command('get')
        reopened = robot.verified(self.floor, self.results[-1]['regions'])
        before = robot.verified(self.floor, areas_free)
        self.assertEqual(list(reopened), list(before))
        self.assertTrue(all(reopened[k].equals(before[k]) for k in before))
        self.assertFalse(self.published.writes)
        self.assertEqual(self.published.old['revision'], 44)
        self.assertFalse(self.errors)
        self.assertEqual(self.source.call_count, 5)

    async def test_detached_override_is_preview_only_until_save_and_survives_reload(self):
        c = content(6, 3, bytes([0, 0, 0, 0, 0, 55] + [0] * 6 + [55, 55, 55, 55, 55, 23]))
        c.map_data.rooms = {6: S(name='Dining'), 2: S(name='Kitchen')}
        self.floor = adapter.read_footprint(c)
        self.snap.update(footprint=self.floor, content=c)
        await self.command('start')
        original = self.results[-1]['regions']
        args = {'regions': original, 'first': 'robot-2', 'point': [22, 10]}
        await self.command('assign_detached', revision=1, **args)
        self.assertIn('newer', self.errors[-1])
        await self.command('assign_detached', **args)
        proposal = self.results[-1]
        self.assertEqual(proposal['segment'], 6)
        self.assertFalse(self.private.writes)
        await self.command('save', regions=selected(proposal, 'detached'))
        await self.command('get')
        saved = robot.verified(self.floor, self.results[-1]['regions'])
        self.assertTrue(saved['robot-2'].covers(box(20, 8, 24, 12)))
        self.assertFalse(saved['robot-6'].intersects(box(21, 9, 23, 11)))
        self.assertFalse(self.published.writes)

    async def test_stale_restore_invalid_save_and_concurrent_save_do_not_overwrite_draft(self):
        await self.command('start')
        regions = self.results[-1]['regions']
        await self.command('save', regions=regions)
        original = deepcopy(self.private.old)
        await self.command('save', regions=regions)
        self.assertIn('newer', self.errors[-1])
        await self.command('save', revision=1, regions=regions[:1])
        self.assertIn('exactly once', self.errors[-1])
        self.snap['footprint'] = replace(self.floor, identity='changed')
        await self.command('get')
        self.assertTrue(self.results[-1]['stale'])
        self.assertEqual(self.results[-1]['regions'], [])
        await self.command('save', revision=1, regions=regions)
        self.assertIn('changed', self.errors[-1])
        self.assertEqual(self.private.old, original)
        self.assertEqual(len(self.private.writes), 1)

    async def test_snapshot_change_after_geometry_evaluation_does_not_write(self):
        await self.command('start')
        self.source.side_effect = ValueError('Map changed during request')
        await self.command('save', regions=self.results[-1]['regions'])
        self.assertIn('changed', self.errors[-1])
        self.assertEqual(self.private.writes, [])


class LocalAreaPublishTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.content = content(4, 2, bytes([15, 15, 23, 23]*2))
        self.content.map_data.rooms = {1: S(name='Robot label'), 2: S(name='Other robot label')}
        self.fp = adapter.read_footprint(self.content)
        self.snap = {'footprint': self.fp, 'content': self.content,
                     'context': {'signature': 'frame', 'legacy_signature': 'calibration'}}
        self.floor = S(floor_id='ground', name='Ground')
        self.area = S(id='kitchen', name='Kitchen', floor_id='ground', aliases={'galley'})
        self.areas, self.floors = {self.area.id: self.area}, {self.floor.floor_id: self.floor}
        self.published = Store({'revision': 6, 'regions': [{'area_id': 'do-not-inherit'}]})
        self.private = Store(None)
        self.results, self.errors, self.creations = [], [], []
        self.connection = S(send_error=lambda *x: self.errors.append(x[-1]), send_result=lambda _, v: self.results.append(v))
        self.hass = S(data={api._KEY: (self.published, Lock()), api._DRAFT_KEY: (self.private, Lock())},
                      async_add_executor_job=self.job)
        self.enterContext(patch.object(api, '_context', return_value=({'map_entity': 'image.fixture'}, None, None)))
        self.snapshot = self.enterContext(patch.object(api, '_snapshot', return_value=self.snap))
        self.source = self.enterContext(patch.object(api, '_source'))
        self.enterContext(patch.object(api, '_choices', side_effect=lambda *_: (dict(self.areas), dict(self.floors))))
        self.enterContext(patch.object(api.ar, 'async_get', return_value=S(async_create=self.create), create=True))
        self.enterContext(patch.object(api, 'sync_after_publish', side_effect=AssertionError('Called a robot writer')))

    async def job(self, func, *args):
        return func(*args)

    def create(self, **fields):
        self.creations.append(fields)
        area = S(id='nursery', aliases=set(), **fields)
        self.areas[area.id] = area
        return area

    async def command(self, action, **extra):
        await api.robot_room_draft(self.hass, self.connection, {
            'id': 1, 'action': action, 'signature': 'frame', 'footprint': self.fp.identity,
            'revision': 0, 'published_revision': 6, **extra})

    async def _assigned(self, *, with_plan=True):
        await self.command('start')
        regions = self.results[-1]['regions']
        self.assertTrue(all(r['area_id'] is None for r in regions))
        regions = [{**regions[0],'area_id':'kitchen'}, {**regions[1],'area_id':'new-room' if with_plan else 'kitchen'}]
        plans = [{'id':'new-room','name':'Nursery','floor_id':'ground'}] if with_plan else []
        return regions, plans

    async def test_save_is_local_draft_only_and_publish_creates_planned_area_once(self):
        await self.command('get')
        self.assertEqual(self.results[-1]['regions'], [])
        self.assertEqual(self.results[-1]['published_revision'], 6)
        await self.command('areas')
        self.assertEqual(self.results[-1]['areas'], [{'id':'kitchen','name':'Kitchen','floor_id':'ground'}])
        regions, plans = await self._assigned()
        await self.command('save', regions=regions, new_rooms=plans)
        saved = deepcopy(self.private.old)
        self.assertEqual(self.published.old['revision'], 6)
        self.assertFalse(self.creations)
        await self.command('get')
        self.assertEqual(self.results[-1]['new_rooms'], plans)
        self.assertEqual(self.results[-1]['regions'][1]['area_id'], 'new-room')
        # A publish call cannot substitute unsaved or incomplete geometry.
        await self.command('publish', revision=1, regions=regions[:1])
        self.assertEqual(self.errors, [])
        self.assertEqual(self.published.old['revision'], 7)
        self.assertEqual(self.private.old, saved)
        self.assertEqual(self.published.old['space_calibration'], 'calibration')
        self.assertEqual(self.creations, [{'name':'Nursery','floor_id':'ground'}])
        self.assertEqual([r['area_id'] for r in self.published.old['regions']], ['kitchen','nursery'])
        self.assertEqual(self.area.aliases, {'galley'})
        self.assertEqual(self.published.old['native_sync'], 'not_requested')
        await self.command('get')
        self.assertTrue(self.results[-1]['published'])
        self.assertEqual(self.results[-1]['regions'][1]['area_id'], 'nursery')
        self.assertEqual(self.results[-1]['new_rooms'], [])
        await self.command('publish', revision=1, published_revision=7)
        self.assertIn('already', self.errors[-1])
        self.assertEqual(len(self.creations), 1)
        await self.command('start', revision=1)
        self.assertTrue(all(r['area_id'] is None for r in self.results[-1]['regions']))

    async def test_unassigned_and_removed_area_block_publish(self):
        regions, plans = await self._assigned()
        await self.command('save', regions=[{**regions[0], 'area_id': None}, regions[1]], new_rooms=plans)
        await self.command('publish', revision=1)
        self.assertIn('every room', self.errors[-1])
        await self.command('save', revision=1, regions=regions, new_rooms=plans)
        del self.areas['kitchen']
        await self.command('publish', revision=2)
        self.assertIn('no longer exists', self.errors[-1])
        self.assertFalse(self.creations)
        self.assertFalse(self.published.writes)

    async def test_stale_saved_revision_published_revision_and_footprint_block_writes(self):
        regions, plans = await self._assigned()
        await self.command('publish')
        self.assertIn('Save the draft', self.errors[-1])
        await self.command('save', regions=regions, new_rooms=plans)
        await self.command('publish')
        self.assertIn('newer robot-map draft', self.errors[-1])
        await self.command('publish', revision=1, published_revision=5)
        self.assertIn('newer layout', self.errors[-1])
        self.snap['footprint'] = replace(self.fp, identity='changed')
        await self.command('publish', revision=1, footprint='changed')
        self.assertIn('Save the draft', self.errors[-1])
        self.assertFalse(self.creations)
        self.assertFalse(self.published.writes)

    async def test_publish_rechecks_exact_coverage_even_if_draft_store_contains_bad_shapes(self):
        regions, plans = await self._assigned()
        await self.command('save', regions=regions, new_rooms=plans)
        original = deepcopy(self.private.old)
        for invalid in (regions[:1], [regions[0], {**regions[0], 'id':'overlap'}]):
            self.private.old = {**original, 'regions': invalid}
            await self.command('publish', revision=1)
            self.assertIn('exactly once', self.errors[-1])
        self.private.old = original
        self.source.side_effect = ValueError('Map changed during request')
        await self.command('publish', revision=1)
        self.assertIn('changed', self.errors[-1])
        self.assertFalse(self.creations)
        self.assertFalse(self.published.writes)

    async def test_same_area_can_name_multiple_nonoverlapping_rooms(self):
        regions, plans = await self._assigned(with_plan=False)
        await self.command('save', regions=regions, new_rooms=plans)
        await self.command('publish', revision=1)
        self.assertEqual(self.errors, [])
        self.assertEqual([r['area_id'] for r in self.published.old['regions']], ['kitchen','kitchen'])
        self.assertFalse(self.creations)

    def test_setup_registers_native_seeded_room_workflow_and_lan_checks(self):
        registered = []
        with patch.object(api, 'Store', lambda *args: Store(None)), patch.object(
                api.websocket_api, 'async_register_command', lambda _, handler: registered.append(handler), create=True):
            api.setup_room_api(self.hass)
        self.assertEqual(registered, [api.robot_room_draft, api.native_map_diagnostics, api.native_witness_divide, api.save_repair_draft,
                                      api.check_lan_session, api.test_lan_rpc])

    async def _publish_for_preflight(self, *, merge=False):
        from test_space_cleaning import api as space_api

        self.snap.update(flag=1, selected=None)
        regions, plans = await self._assigned(with_plan=not merge)
        await self.command('save', regions=regions, new_rooms=plans)
        await self.command('publish', revision=1)
        self.enterContext(patch.dict(sys.modules, {'vm_adapter_test.space_api': space_api}))
        self.refresh = self.enterContext(patch.object(space_api, '_refresh_map'))
        self.enterContext(patch.object(space_api, '_coordinator', return_value=S(properties_api=S(home=S(
            current_rooms=[S(segment_id=1, raw_name='Old room'), S(segment_id=2, raw_name='Nursery')])))))
        self.published.writes.clear()
        self.private.writes.clear()
        self.writer = AsyncMock(side_effect=AssertionError('Preflight must not call the writer'))
        self.enterContext(patch.dict(self.hass.data, {api.WRITER_KEY: self.writer}))
        self.addCleanup(self.writer.assert_not_awaited)

    async def test_preflight_reads_fresh_boundaries_and_reports_names_without_writing(self):
        await self._publish_for_preflight()
        await self.command('native_preflight', revision=1, published_revision=7, regions=[])
        self.refresh.assert_awaited_once()
        self.assertFalse(self.errors)
        result = self.results[-1]
        self.assertEqual(result['status'], 'matches')
        self.assertEqual(result['area_matches'], [
            {'area_name':'Kitchen', 'segments':[1], 'current_name':'Old room'},
            {'area_name':'Nursery', 'segments':[2], 'current_name':'Nursery'}])
        self.assertFalse(result['steps'])
        self.assertIsNone(result['first_edit']['candidate'])
        self.assertEqual([s['segment'] for s in result['first_edit']['segments'] if s['protected']], [1, 2])
        self.assertFalse(self.published.writes or self.private.writes)

    async def test_preflight_verifies_geometry_but_not_a_write_for_one_exact_merge(self):
        await self._publish_for_preflight(merge=True)
        await self.command('native_preflight', revision=1, published_revision=7)
        self.assertFalse(self.errors)
        result = self.results[-1]
        self.assertTrue(result['one_edit_candidate'])
        self.assertEqual(result['first_edit']['candidate']['segments'], [1, 2])
        self.assertEqual(result['first_edit']['candidate']['completed'], ['Kitchen'])
        self.assertEqual(result['steps'][0]['kind'], 'merge')
        self.assertEqual(result['area_matches'], [{'area_name':'Kitchen', 'segments':[1,2], 'current_name':None}])
        self.assertFalse(self.published.writes or self.private.writes)

    async def test_preflight_blocks_changed_revision_and_different_fresh_footprint(self):
        await self._publish_for_preflight(merge=True)
        await self.command('native_preflight', revision=1, published_revision=6)
        self.assertIn('published layout changed', self.errors[-1])
        self.refresh.assert_not_awaited()

        async def update(*_):
            self.snap['footprint'] = replace(self.fp, identity='changed')

        self.refresh.side_effect = update
        await self.command('native_preflight', revision=1, published_revision=7)
        self.assertIn('no longer matches the published layout', self.errors[-1])
        self.assertFalse(self.published.writes or self.private.writes)

    def test_preflight_drops_duplicate_and_unreported_room_names(self):
        self.assertEqual(api._reported_room_names([S(segment_id=1, raw_name='A'), S(segment_id=1, raw_name='A'),
                                                   S(segment_id=2, raw_name=None), S(segment_id=3, raw_name='B')]), {3:'B'})

    async def test_native_divide_dry_run_uses_fresh_map_and_does_not_contact_writer(self):
        await self._publish_for_preflight()
        combined = content(4, 2, bytes([31]*8))
        combined.map_data.rooms = {3: S(name='Combined fixture segment')}
        live = adapter.read_footprint(combined)
        self.assertEqual(live.identity, self.fp.identity)
        self.snap.update(content=combined, footprint=live)
        await self.command('native_preflight', revision=1, published_revision=7)
        self.assertFalse(self.errors)
        self.refresh.assert_awaited_once()
        self.writer.assert_not_awaited()
        self.assertFalse(self.published.writes or self.private.writes)
        dry = self.results[-1]['split_dry_run']
        self.assertEqual((dry['status'], dry['sent']), ('ready', False))
        self.assertEqual((dry['map_flag'], dry['map_index'], dry['published_revision'], dry['segment']), (1,111,7,3))
        # Fixture V1 map left=30, top=100, height=2, 4px per 50mm.
        self.assertEqual(dry['endpoints_mm'], [[1600,5050],[1600,4950]])
        self.assertEqual(dry['payload'], {'method':'split_segment',
                                          'params':{'data':[3,1600,5050,1600,4950], 'need_retry':1}})

    async def _prepare_divide_test(self):
        # Exercise the archived write machinery only in the offline fixture.
        self.enterContext(patch.object(api, 'LIVE_DIVIDE_ENABLED', True))
        await self.test_native_divide_dry_run_uses_fresh_map_and_does_not_contact_writer()
        report = self.results[-1]
        self.assertEqual(len(report['divide_test_stamp']), 64)
        self.hass.data[api._LAN_RPC_KEY] = Lock()
        self.snap['selected'] = S(entity_id='vacuum.fixture')
        self.hass.states = S(get=lambda _: S(state='docked'))
        self.coord = S(device=object())
        self.enterContext(patch.object(api, 'load_bindings', return_value=object()))
        original = api._fresh_native_review

        async def review(*args):
            values = await original(*args)
            return (*values[:3], self.coord, *values[4:])

        self.enterContext(patch.object(api, '_fresh_native_review', side_effect=review))
        self.enterContext(patch.object(api, '_upstream', return_value=(None, ())))
        self.enterContext(patch.object(api, 'select_v1_coordinator', return_value=self.coord))
        self.enterContext(patch.object(api, 'connected_split_port', return_value=(None, None, lambda: True)))
        self.probe = self.enterContext(patch.object(api, 'probe_lan_status', return_value=S(state='matched')))
        self.send = self.enterContext(patch.object(api, 'send_lan_split'))
        self.enterContext(patch.object(api, 'sleep', return_value=None))
        return dict(revision=1, published_revision=7, build_id=api.BUILD_ID, confirmation=api.CONFIRM,
                    divide_test_stamp=report['divide_test_stamp'])

    async def test_live_divide_journals_first_and_verifies_map_without_terminal_reply(self):
        from vm_adapter_test.native_split_exchange import SplitExchangeResult

        msg = await self._prepare_divide_test()
        before = deepcopy(self.published.old)
        before_snap = self.snap.copy()

        async def send(_session, _api, dry, guard):
            self.assertTrue(guard())
            self.assertEqual(dry['segment'], 3)
            self.assertEqual(self.published.old['native_sync'], 'unconfirmed')
            self.assertEqual(self.published.old[api.TEST_KEY]['state'], 'pending')
            local = self.published.old[api.BASELINE_KEY]
            self.assertEqual((local['map_index'], local['map_flag'], local['target_segment']), (111, 1, 3))
            self.assertTrue(from_wkb(b64decode(local['native_wkb']['3'])).equals(self.fp.shape))
            self.assertEqual(len(local['expected_wkb']), 2)
            async def readback(*_):
                self.snapshot.return_value = {**before_snap, 'content': self.content}
            self.refresh.side_effect = readback
            return SplitExchangeResult('unknown', 'timeout', True), 1, 12

        self.send.side_effect = send
        await self.command('native_divide_test', **msg)
        self.assertFalse(self.errors)
        receipt = self.results[-1]
        self.assertEqual((receipt['status'], receipt['retry_ack_seen'], receipt['send_attempts']), ('unknown', True, 1))
        self.assertEqual(receipt['readback'], {'state': 'verified', 'segments': [1, 2], 'cells_compared': 8})
        self.assertNotIn(api.BASELINE_KEY, receipt)
        self.assertIn(api.BASELINE_KEY, self.published.old)
        self.assertEqual({k: v for k, v in self.published.old.items() if k not in (api.TEST_KEY, api.BASELINE_KEY)}, before)
        await self.command('get')
        self.assertNotIn(api.BASELINE_KEY, self.results[-1])
        self.assertFalse(self.private.writes)
        # A new lock (as on restart) does not reset the durable receipt.
        self.hass.data[api._LAN_RPC_KEY] = Lock()
        await self.command('native_divide_test', **msg)
        self.assertIn('already recorded', self.errors[-1])
        self.send.assert_awaited_once()

    async def test_stale_or_unconfirmed_request_never_dispatches(self):
        msg = await self._prepare_divide_test()
        for patch_fields in ({'confirmation': ''}, {'build_id': 'old'}, {'divide_test_stamp': 'stale'}):
            await self.command('native_divide_test', **{**msg, **patch_fields})
        self.assertEqual(len(self.errors), 3)
        self.probe.assert_not_awaited()
        self.probe.return_value = S(state='not_docked')
        await self.command('native_divide_test', **msg)
        self.assertIn('did not confirm direct LAN status', self.errors[-1])
        self.send.assert_not_awaited()
        self.assertFalse(self.published.writes or self.private.writes)

    async def test_terminal_ok_without_changed_map_remains_unconfirmed(self):
        from vm_adapter_test.native_split_exchange import SplitExchangeResult

        msg = await self._prepare_divide_test()
        self.send.return_value = SplitExchangeResult('accepted', 'terminal_ok'), 1, 34
        await self.command('native_divide_test', **msg)
        self.assertFalse(self.errors)
        self.assertEqual(self.results[-1]['readback'], {'state': 'unchanged'})
        self.assertEqual(self.published.old['native_sync'], 'unconfirmed')
        self.send.assert_awaited_once()

    async def test_wrong_boundary_with_two_native_ids_remains_unconfirmed(self):
        from vm_adapter_test.native_split_exchange import SplitExchangeResult

        msg = await self._prepare_divide_test()
        wrong = content(4, 2, bytes([15, 23, 23, 23]*2))
        wrong.map_data.rooms = self.content.map_data.rooms
        before = self.snap.copy()

        async def send(*_):
            async def readback(*_):
                self.snapshot.return_value = {**before, 'content': wrong}
            self.refresh.side_effect = readback
            return SplitExchangeResult('accepted', 'terminal_ok'), 1, 41

        self.send.side_effect = send
        await self.command('native_divide_test', **msg)
        self.assertFalse(self.errors)
        self.assertEqual(self.results[-1]['readback'], {'state': 'split_observed', 'segments': [1, 2],
            'boundary': 'changed', 'cells_compared': 8, 'cells_changed': 2,
            'comparison_scope': 'full_target', 'footprint': 'matches'})
        self.assertEqual(self.published.old['native_sync'], 'unconfirmed')

    async def test_geometry_journal_limit_does_not_dispatch_or_modify_layout(self):
        msg = await self._prepare_divide_test()
        original = deepcopy(self.published.old)
        with patch.dict(api.journal_baseline.__globals__, {'_MAX_BASELINE_BYTES': 10}):
            await self.command('native_divide_test', **msg)
        self.assertIn('geometry exceeds the journal limit', self.errors[-1])
        self.send.assert_not_awaited()
        self.assertEqual(self.published.old, original)
        self.assertFalse(self.published.writes)

    async def test_actual_non_dispatch_restores_prior_layout_without_charging_attempt(self):
        from vm_adapter_test.native_split_exchange import SplitExchangeResult

        msg = await self._prepare_divide_test()
        before = deepcopy(self.published.old)
        self.send.return_value = SplitExchangeResult('not_sent', 'binding_or_session_changed'), 0, None
        await self.command('native_divide_test', **msg)
        self.assertFalse(self.errors)
        self.assertEqual(self.results[-1]['send_attempts'], 0)
        self.assertEqual(self.published.old, before)

    async def test_native_dry_run_is_unavailable_for_a_merge_preview(self):
        await self._publish_for_preflight(merge=True)
        await self.command('native_preflight', revision=1, published_revision=7)
        self.assertFalse(self.errors)
        self.assertEqual(self.results[-1]['first_edit']['candidate']['kind'], 'merge')
        dry = self.results[-1]['split_dry_run']
        self.assertEqual((dry['status'],dry['sent']), ('unavailable',False))
        self.assertNotIn('payload',dry)

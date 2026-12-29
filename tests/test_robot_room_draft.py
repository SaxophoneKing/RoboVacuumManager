"""Offline native-workspace geometry, source guards and storage isolation."""
from asyncio import Lock
from copy import deepcopy
from dataclasses import replace
from importlib import import_module
from types import SimpleNamespace as S
import unittest
from unittest.mock import patch

from shapely import union_all
from shapely.geometry import LineString, box

from test_room_publish_api import Store, api
from test_roborock_coverage_adapter import adapter, content

robot = import_module('vm_adapter_test.robot_room_draft')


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

    def test_optional_carpet_and_original_robot_divider_are_separate_valid_choices(self):
        f = fp(box(0, 0, 70, 64), LineString([(25, 0), (25, 28), (26, 28), (26, 64)]))
        native = {1: box(0, 0, 30, 64), 2: box(30, 0, 70, 64)}
        out = robot.preview(f, [raw('a', f.shape)], 'divide', 'a', points=[[28, 0], [28, 64]], new_id='b', native=native)
        self.assertEqual([o['id'] for o in out['choices']], ['drawn', 'surface', 'robot'])
        for o in out['choices']:
            parts = robot.verified(f, o['changes'])
            self.assertEqual(len(parts), 2)
        exact = robot.verified(f, selected(out, 'robot'))
        self.assertTrue(any(s.equals(native[1]) for s in exact.values()))
        drawn = robot.verified(f, selected(out))
        self.assertTrue(any(s.equals(box(0, 0, 28, 64)) for s in drawn.values()))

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

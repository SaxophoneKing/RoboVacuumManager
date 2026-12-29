"""Check native geometry, area identity and snapshot guards without a real robot."""
from asyncio import Lock
from copy import deepcopy
from types import SimpleNamespace as S
import importlib
import unittest
from unittest.mock import AsyncMock, patch

from test_room_publish_api import Store, api, trace
from test_roborock_coverage_adapter import adapter, content


shape_of = importlib.import_module('vm_adapter_test.room_layout').shape_of


class NativeAreaLinksTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        c = content(4, 1, bytes([15, 15, 23, 31]))
        c.map_data.rooms = {1: object(), 2: object(), 3: object()}
        self.fp = adapter.read_footprint(c)
        self.snap = {'flag': 1, 'image_uid': 'map', 'selected': object(), 'content': c, 'footprint': self.fp,
                     'context': {'signature': 'same-map', 'legacy_signature': 'cal'}}
        self.layout = {'schema': 3, 'signature': 'same-map', 'footprint': self.fp.identity, 'space_calibration': 'cal',
                       'size': list(self.fp.size), 'revision': 4, 'regions': [trace('r1', 'k', 0, 8), trace('r2', 'd', 8, 16)]}
        self.store = Store(self.layout)
        self.areas = {'k': S(name='Kitchen', aliases={'Galley', 'Back room'}),
                      'd': S(name='Dining', aliases={'Back room'})}
        self.results = []
        self.errors = []
        self.hass = S(data={api._KEY: (self.store, Lock())}, async_add_executor_job=self.job)
        self.conn = S(send_result=lambda _, result: self.results.append(result),
                      send_error=lambda *err: self.errors.append(err))
        self.enterContext(patch.multiple(api, _choices=lambda _: (self.areas, {}),
                                        _context=lambda *_: ({}, None, None),
                                        _snapshot=AsyncMock(return_value=self.snap), _source=lambda *_: None))

    @staticmethod
    async def job(func, *args):
        return func(*args)

    async def inspect(self, plan=False):
        await api.get_native_links(self.hass, self.conn, {'id': 1, 'plan_boundaries': plan})
        self.assertFalse(self.errors)
        self.assertFalse(self.store.writes)
        return self.results[-1]

    async def adopt(self, first='r1', segment=1, key=None):
        msg = {'id': 2, 'signature': 'same-map', 'footprint': self.fp.identity, 'revision': 4,
               'action': 'native_adopt', 'first': first, 'native_segment': segment, 'native_outline_key': key,
               'regions': [trace('r1', 'k', 0, 6), trace('r2', 'd', 8, 16)], 'new_rooms': []}
        await api.edit_room_layout(self.hass, self.conn, msg)
        self.assertFalse(self.store.writes)

    async def test_current_links_group_whole_segments_and_resolve_unambiguous_live_aliases(self):
        status = await self.inspect()
        self.assertEqual(status['publication'], 'current')
        self.assertFalse(status['writer_available'])
        links = {item['area_id']: item for item in status['links']}
        self.assertEqual(links['d']['segments'], [2, 3])
        self.assertEqual(links['k']['segments'], [1])
        self.assertEqual(links['k']['phrases'], ['Vacuum the Kitchen', 'Vacuum the Galley'])
        self.assertEqual(links['d']['phrases'], ['Vacuum the Dining'])

    async def test_frame_mismatch_exposes_only_inventory_and_keeps_old_layout(self):
        old = deepcopy(self.layout)
        old['signature'] = 'different'
        self.store.old = old
        status = await self.inspect()
        self.assertEqual(status['publication'], 'map_changed')
        self.assertEqual(status['links'], [])
        self.assertEqual([segment['id'] for segment in status['segments']], [1, 2, 3])
        self.assertEqual(self.store.old, old)
        await self.adopt(key=status['segments'][0]['outline_key'])
        self.assertIn('bound to another map', self.errors[-1][-1])
        self.assertEqual(self.store.old, old)

    async def test_partial_native_segment_is_not_a_binding(self):
        self.store.old = {**self.layout,
                          'regions': [trace('r1', 'k', 0, 6), trace('r2', 'd', 6, 16)]}
        links = (await self.inspect())['links']
        self.assertEqual({row['area_id']: row['segments'] for row in links}, {'d': [], 'k': []})

    async def test_adoption_preserves_the_room_id_and_area_and_rechecks_coverage(self):
        status = await self.inspect()
        native = status['segments'][0]
        await self.adopt(key=native['outline_key'])
        self.assertFalse(self.errors)
        edited = self.results[-1]
        self.assertTrue(edited['can_publish'])
        self.assertEqual(edited['issues'], [])
        self.assertEqual([(r['id'], r['area_id']) for r in edited['regions']], [('r1', 'k'), ('r2', 'd')])
        shape, _ = shape_of({'polygons': native['polygons']}, self.fp.size)
        edited_shape, _ = shape_of({'polygons': edited['regions'][0]['polygons']}, self.fp.size)
        self.assertTrue(shape.equals(edited_shape))
        self.assertEqual(self.store.old, self.layout)

    async def test_adoption_refuses_stale_label_geometry_and_unrelated_segment(self):
        status = await self.inspect()
        await self.adopt(key='no-longer-current')
        self.assertIn('segment changed', self.errors[-1][-1])
        await self.adopt(segment=2, key=status['segments'][1]['outline_key'])
        self.assertIn('does not overlap', self.errors[-1][-1])
        self.assertEqual(len(self.results), 1)

    async def test_pending_robot_edit_withholds_matches(self):
        self.store.old = {**self.layout, 'native_sync': 'unconfirmed'}
        report = await self.inspect()
        self.assertEqual(report['publication'], 'unconfirmed')
        self.assertEqual(report['links'], [])

    async def test_read_only_preview_compares_published_geometry_without_any_writes(self):
        self.assertIsNone((await self.inspect())['boundary_plan'])
        result = (await self.inspect(plan=True))['boundary_plan']
        self.assertEqual(result['status'], 'planned')
        self.assertEqual(result['steps'][0]['groups'], [['Dining']])
        self.assertEqual(result['steps'][0]['kind'], 'merge')
        self.assertEqual(self.store.old, self.layout)
        self.store.old = {**self.layout, 'signature': 'from-another-frame'}
        self.assertIsNone((await self.inspect(plan=True))['boundary_plan'])

    def shift_fixture(self):
        # Native Kitchen is three cells wide, Dining is five. Draw the HA
        # divider just far enough into Dining to change a cell centre.
        c = content(8, 1, bytes([15, 15, 15, 23, 23, 23, 23, 23]))
        c.map_data.rooms = {1: object(), 2: object()}
        self.fp = adapter.read_footprint(c)
        self.snap.update(content=c, footprint=self.fp)
        self.layout.update(size=list(self.fp.size), footprint=self.fp.identity,
                           regions=[trace('r1', 'k', 0, 14.5), trace('r2', 'd', 14.5, 32)])
        self.store.old = deepcopy(self.layout)

    async def division(self, action='division_review', **changes):
        msg = {'id': 3, 'signature': 'same-map', 'footprint': self.fp.identity, 'revision': 4,
               'action': action, 'regions': self.layout['regions'], 'new_rooms': [], **changes}
        await api.edit_room_layout(self.hass, self.conn, msg)
        self.assertFalse(self.store.writes)

    async def test_division_choice_verifies_live_geometry_and_keeps_draft_and_storage_separate(self):
        self.shift_fixture()
        writer = AsyncMock(side_effect=AssertionError('must not call writer'))
        self.hass.data[api.WRITER_KEY] = writer
        await self.division()
        review = self.results[-1]
        self.assertEqual(len(review['suggestions']), 1)
        choice = review['suggestions'][0]
        self.assertEqual((choice['from_name'], choice['to_name']), ('Kitchen', 'Dining'))
        self.assertEqual(self.store.old, self.layout)
        await self.division('division_apply', division_choice=choice['id'])
        self.assertFalse(self.errors)
        draft = self.results[-1]
        self.assertTrue(draft['can_publish'])
        self.assertEqual(draft['issues'], [])
        self.assertEqual([(r['id'], r['area_id']) for r in draft['regions']], [('r1', 'k'), ('r2', 'd')])
        self.assertEqual(max(p['x'] for p in draft['regions'][0]['polygons'][0][0]), 12)
        self.assertEqual(self.store.old, self.layout)
        await self.division(regions=[{'id': r['id'], 'area_id': r['area_id'], 'polygons': r['intent']}
                                    for r in draft['regions']])
        self.assertEqual(self.results[-1]['boundary_plan']['status'], 'matches')
        self.assertEqual(self.results[-1]['suggestions'], [])
        writer.assert_not_awaited()

    async def test_choice_is_rejected_after_footprint_revision_or_native_labels_change(self):
        self.shift_fixture()
        await self.division()
        key = self.results[-1]['suggestions'][0]['id']
        await self.division('division_apply', division_choice=key, footprint='outdated')
        self.assertIn('footprint changed', self.errors[-1][-1])
        await self.division('division_apply', division_choice=key, revision=3)
        self.assertIn('newer layout', self.errors[-1][-1])
        c = content(8, 1, bytes([15, 15, 15, 15, 23, 23, 23, 23]))
        c.map_data.rooms = {1: object(), 2: object()}
        new = adapter.read_footprint(c)
        self.assertEqual(new.identity, self.fp.identity)
        self.snap.update(content=c, footprint=new)
        await self.division('division_apply', division_choice=key)
        self.assertIn('no longer valid', self.errors[-1][-1])
        self.assertEqual(len(self.results), 1)

    async def test_incomplete_draft_cannot_be_compared(self):
        await self.division(regions=[trace('r1', 'k', 0, 4)])
        self.assertIn('coverage issues', self.errors[-1][-1])
        self.assertEqual(self.results, [])

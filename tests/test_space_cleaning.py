"""Offline geometry, dispatch and local Assist tests against synthetic maps and HA stubs."""
from asyncio import Lock
from dataclasses import replace
import importlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace as S
import unittest
from unittest.mock import AsyncMock, patch

from shapely.geometry import Polygon, box
from test_room_publish_api import Store, api as room_api, trace
from test_roborock_coverage_adapter import adapter, content

plan = importlib.import_module('vm_adapter_test.space_plan')
sync = importlib.import_module('vm_adapter_test.native_room_sync')


class ServiceValidationError(Exception):
    pass


def load_space_modules():
    names = ('homeassistant', 'homeassistant.auth', 'homeassistant.auth.permissions',
             'homeassistant.auth.permissions.const', 'homeassistant.components',
             'homeassistant.components.homeassistant', 'homeassistant.components.homeassistant.exposed_entities',
             'homeassistant.core', 'homeassistant.exceptions', 'homeassistant.helpers',
             'homeassistant.helpers.entity_registry', 'homeassistant.helpers.intent', 'probatio')
    modules = {n: ModuleType(n) for n in names}
    modules['homeassistant.auth.permissions.const'].POLICY_CONTROL = 'control'
    modules['homeassistant.components'].websocket_api = S(websocket_command=lambda schema: lambda f: f,
                                                         async_response=lambda f: f)
    modules['homeassistant.components.homeassistant.exposed_entities'].async_should_expose = lambda *_: True
    modules['homeassistant.core'].SupportsResponse = S(OPTIONAL=object())
    modules['homeassistant.exceptions'].HomeAssistantError = modules['homeassistant.exceptions'].ServiceValidationError = ServiceValidationError
    modules['homeassistant.helpers.intent'].IntentHandler = object
    v = modules['probatio']
    v.Optional = v.Required = lambda key, **_: key
    v.All = v.Length = v.Range = v.In = v.Schema = lambda *a, **kw: None
    with patch.dict(sys.modules, {**modules, 'vm_adapter_test.room_api': room_api}):
        return (importlib.import_module('vm_adapter_test.space_api'),
                importlib.import_module('vm_adapter_test.space_voice'))


api, voice = load_space_modules()


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = box(0, 0, 4, 4), box(4, 0, 12, 4)
        self.c = content(3, 1, bytes([15, 23, 23]))
        self.c.map_data.rooms = {1: object(), 2: object()}
        self.fp = adapter.read_footprint(self.c)
        self.shapes = {'kitchen': self.a, 'dining': self.b}

    def test_exact_current_segment_and_multiple_spaces(self):
        native = plan.native_shapes(self.fp, self.c)
        self.assertTrue(plan.already_synced(self.shapes, native))
        result = plan.make_plan(self.shapes, native, ['dining', 'kitchen', 'dining'], self.fp, 2)
        self.assertEqual(result['route'], 'native_segments')
        self.assertEqual(result['segments'], [1, 2])
        self.assertEqual(result['params'][0]['repeat'], 2)
        self.assertEqual(result['space_ids'], ['dining', 'kitchen'])

    def test_native_spanning_neighbor_uses_zones_for_one_space(self):
        native = {1: self.fp.shape}
        result = plan.make_plan(self.shapes, native, ['kitchen'], self.fp, 1)
        self.assertFalse(plan.already_synced(self.shapes, native))
        self.assertEqual(result['route'], 'home_assistant_zones')
        self.assertEqual(result['zones'], [(1500, 4950, 1550, 5000)])
        self.assertEqual(plan.make_plan(self.shapes, native, ['kitchen', 'dining'], self.fp, 1)['segments'], [1])

    def test_fallback_can_decompose_an_l_without_cleaning_neighbor(self):
        target = box(0, 0, 8, 8).difference(box(4, 0, 8, 4))
        rects = plan.rectangular_cover(target, box(4, 0, 8, 4), self.fp.frame)
        self.assertEqual(len(rects), 2)
        for rect in rects:
            self.assertEqual(box(*rect).intersection(plan.to_robot(box(4, 0, 8, 4), self.fp.frame)).area, 0)

    def test_diagonal_boundary_does_not_silently_spill(self):
        target = Polygon([(0, 0), (8, 0), (0, 8)])
        with self.assertRaisesRegex(ValueError, 'without cleaning outside'):
            plan.rectangular_cover(target, box(0, 0, 8, 8).difference(target), self.fp.frame)

    def test_unknown_label_and_unsegmented_floor_not_native(self):
        self.c.map_data.rooms.pop(2)
        native = plan.native_shapes(self.fp, self.c)
        self.assertEqual(list(native), [1])
        self.assertFalse(plan.matching_segments(self.shapes, native, ['kitchen', 'dining']))

    def test_known_aliases_plural_and_ambiguity(self):
        catalog = {'k': ('Kitchen', ('galley', 'downstairs')), 'd': ('Dining Room', ('diner', 'downstairs'))}
        self.assertEqual(plan.resolve_names(' GALLEY and the Dining Room. ', catalog), ['k', 'd'])
        self.assertEqual(plan.resolve_names('diner', catalog), ['d'])
        with self.assertRaisesRegex(ValueError, 'More than one'):
            plan.resolve_names('downstairs', catalog)
        with self.assertRaisesRegex(ValueError, 'could not find'):
            plan.resolve_names('kit', catalog)

    def test_only_one_exact_split_or_merge_is_planned(self):
        a, b, fp = self.a, self.b, self.fp
        self.assertEqual(sync.single_operation({'a': a, 'b': b}, {9: fp.shape}, fp),
                         {'kind': 'split', 'segment': 9, 'points': [[1550, 5000], [1550, 4950]]})
        self.assertEqual(sync.single_operation({'a': fp.shape}, {4:a, 6:b}, fp), {'kind': 'merge', 'segments': [4, 6]})
        edge = Polygon([(0, 0), (4, 0), (6, 2), (4, 4), (0, 4)])
        self.assertIsNone(sync.single_operation({'a': edge, 'b': fp.shape.difference(edge)}, {9: fp.shape}, fp))

    def test_unresolved_floor_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'unclassified'):
            plan.effective_spaces(replace(self.fp, scan=1), {}, {}, {})

    def test_installs_three_automatic_sentences_without_overwriting(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'custom_sentences' / 'en' / 'vacuum_manager_spaces.yaml'
            self.assertTrue(voice.install_grammar(path))
            self.assertFalse(voice.install_grammar(path))
            self.assertEqual(path.read_text().count(' the {vacuum_manager_space}'), 3)
            path.write_text('# custom config')
            with self.assertRaises(ValueError):
                voice.install_grammar(path)
            self.assertEqual(path.read_text(), '# custom config')


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        c = content(3, 1, bytes([15, 23, 23]))
        c.map_data.rooms = {1: object(), 2: object()}
        fp = adapter.read_footprint(c)
        self.layout = {'signature':'test', 'size':list(fp.size), 'schema':3, 'revision':5,
                       'footprint':fp.identity, 'space_calibration':'key', 'native_sync':'not_requested',
                       'regions':[trace('r1','kitchen',0,4), trace('r2','dining',4,12)]}
        self.selected = S(entity_id='vacuum.synthetic')
        self.snap = {'footprint':fp, 'content':c, 'selected':self.selected, 'flag':1}
        self.store = Store(self.layout)
        self.states = {self.selected.entity_id:S(state='docked')}
        self.mode = S(state='vacuum_only')
        self.options = {'vacuum':'vacuum_only', 'mop':'mop_only', 'clean':'vacuum_and_mop'}
        self.areas = {'kitchen': S(name='Kitchen', aliases={'galley'}), 'dining': S(name='Dining', aliases=set())}
        self.calls = []
        self.hass = S(data={room_api._KEY:(self.store,Lock()), 'vacuum_manager':S(options={'preview_only': False})},
                      states=self.states, async_add_executor_job=self._job,
                      services=S(has_service=lambda *_:True, async_call=self._call))
        self.user = S(permissions=S(check_entity=lambda *_: True))
        self.context = object()
        self.enterContext(patch.multiple(api, _loaded=AsyncMock(return_value=(self.layout, self.snap)),
            _assert_current=lambda *_:None, _choices=lambda _:(self.areas,{}), _refresh_map=AsyncMock(),
            _modes=lambda *_:('select.mode',self.mode,self.options)))

    async def _job(self, job, *args):
        return job(*args)

    async def _call(self, domain, action, data, *, blocking, context):
        self.calls.append((domain, action, data))
        self.assertIs(context, self.context)
        self.assertTrue(blocking)
        if domain == 'select':
            self.mode.state = data['option']

    async def test_voice_alias_mode_then_one_native_dispatch(self):
        result = await api.execute_spaces(self.hass,self.user,self.context,'galley and the dining','mop',voice=True)
        self.assertEqual(result['spaces'], ['Kitchen','Dining'])
        self.assertEqual([c[1] for c in self.calls], ['select_option','send_command'])
        self.assertEqual(self.calls[0][2]['option'], 'mop_only')
        self.assertEqual(self.calls[1][2]['params'][0]['segments'], [1, 2])
        self.assertFalse(result['dry_run'])

    async def test_global_and_requested_preview_send_nothing(self):
        for global_preview in (True, False):
            self.hass.data['vacuum_manager'].options['preview_only'] = global_preview
            out = await api.execute_spaces(self.hass,self.user,self.context,['kitchen'],'clean',dry_run=not global_preview)
            self.assertTrue(out['dry_run'])
        self.assertEqual(self.calls, [])
        api._refresh_map.assert_not_awaited()

    async def test_stale_revision_permissions_and_pending_sync_send_nothing(self):
        with self.assertRaisesRegex(ServiceValidationError, 'republished'):
            await api.execute_spaces(self.hass,self.user,self.context,['kitchen'],'clean',revision=4)
        with patch.object(api, 'async_should_expose', return_value=False):
            with self.assertRaisesRegex(ServiceValidationError, 'Expose'):
                await api.execute_spaces(self.hass,self.user,self.context,'kitchen','clean',voice=True)
        with self.assertRaisesRegex(ServiceValidationError, 'permission'):
            await api.execute_spaces(self.hass,S(permissions=S(check_entity=lambda *_:False)),self.context,['kitchen'],'clean')
        self.layout['native_sync'] = 'unconfirmed'
        with self.assertRaisesRegex(ServiceValidationError, 'unconfirmed'):
            await api.execute_spaces(self.hass,self.user,self.context,['kitchen'],'clean')
        self.assertEqual(self.calls, [])

    async def test_unsupported_mop_no_downgrade(self):
        self.options.pop('mop')
        with self.assertRaisesRegex(ServiceValidationError, 'verifiable setting'):
            await api.execute_spaces(self.hass,self.user,self.context,['kitchen'],'mop')
        self.assertEqual(self.calls, [])

    async def test_command_timeout_never_sends_fallback_and_blocks_fast_retry(self):
        failed = AsyncMock(side_effect=TimeoutError)
        self.hass.services.async_call = failed
        with self.assertRaisesRegex(ServiceValidationError, 'no fallback'):
            await api.execute_spaces(self.hass,self.user,self.context,['kitchen'],'vacuum')
        with self.assertRaisesRegex(ServiceValidationError, 'just sent'):
            await api.execute_spaces(self.hass,self.user,self.context,['kitchen'],'vacuum')
        failed.assert_awaited_once()


class NativeSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.before = content(3, 1, bytes([15, 15, 15]))
        self.before.map_data.rooms = {1: object()}
        self.after = content(3, 1, bytes([15, 23, 23]))
        self.after.map_data.rooms = {1: object(), 2: object()}
        self.fp = adapter.read_footprint(self.before)
        self.selected = S(entity_id='vacuum.synthetic')
        self.ctx = {'signature':'test', 'legacy_signature':'calibration'}
        self.layout = {'signature':'test', 'size':list(self.fp.size), 'schema':3, 'revision':5,
                       'footprint':self.fp.identity, 'space_calibration':'calibration', 'native_sync':'not_requested',
                       'regions':[trace('r1','kitchen',0,4), trace('r2','dining',4,12)]}
        self.store = Store(self.layout)
        self.msg = {'id':1, 'sync_native':True}
        self.snap = self._snap(self.before)
        self.calls = []
        self.hass = S(data={'vacuum_manager':S(options={'preview_only':False})}, async_add_executor_job=self._job,
                      states={self.selected.entity_id:S(state='docked')})
        self.connection = S(user=S(permissions=S(check_entity=lambda *_:True)), context=lambda msg: self.msg)
        auth = ModuleType('homeassistant.auth.permissions.const')
        auth.POLICY_CONTROL = 'control'
        self.enterContext(patch.dict(sys.modules, {'homeassistant.auth.permissions.const':auth,
                               'vm_adapter_test.room_api':room_api, 'vm_adapter_test.space_api':api}))
        self.enterContext(patch.multiple(room_api,
            _choices=lambda _ : ({'kitchen':S(name='Kitchen'), 'dining':S(name='Dining')}, {}),
            _context=lambda *_ : (self.ctx,self.selected,'image_id'), _source=lambda *_:None,
            _snapshot=AsyncMock(side_effect=[self.snap,self._snap(self.after)])))
        self.enterContext(patch.object(api,'_refresh_map',new=AsyncMock()))

    def _snap(self, c):
        return {'context':self.ctx, 'image_uid':'image_id', 'content':c, 'selected':self.selected,
                'flag':4, 'footprint':adapter.read_footprint(c)}

    async def _job(self, job, *args):
        return job(*args)

    async def _sync(self):
        return await sync.sync_after_publish(self.hass,self.store,self.layout,self.snap,self.connection,self.msg)

    async def test_no_local_writer_keeps_changes_in_home_assistant(self):
        self.assertEqual(await self._sync(),'writer_unavailable')
        self.assertEqual(self.store.old,self.layout)
        self.assertFalse(self.store.writes)
        api._refresh_map.assert_not_awaited()

    async def test_native_opt_in_persists_uncertainty_then_verifies_new_labels(self):
        async def writer(**plan):
            self.assertEqual(self.store.old['native_sync'],'unconfirmed')
            self.calls.append(plan)
        self.hass.data[sync.WRITER_KEY] = writer
        self.assertEqual(await self._sync(),'synced')
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0]['operation']['kind'],'split')
        self.assertEqual(self.calls[0]['map_flag'],4)
        self.assertEqual(api._refresh_map.await_count,2)

    async def test_failed_post_write_read_leaves_pending(self):
        writer = AsyncMock(side_effect=TimeoutError)
        self.hass.data[sync.WRITER_KEY] = writer
        api._refresh_map.side_effect = [None,ValueError('read unavailable')]
        self.assertEqual(await self._sync(),'unconfirmed')
        self.assertEqual(self.store.old['native_sync'],'unconfirmed')
        writer.assert_awaited_once()

    async def test_preview_only_does_not_invoke_writer(self):
        self.hass.data['vacuum_manager'].options['preview_only'] = True
        writer = AsyncMock()
        self.hass.data[sync.WRITER_KEY] = writer
        self.assertEqual(await self._sync(),'preview_only')
        writer.assert_not_awaited()
        self.assertEqual(self.store.writes,[])

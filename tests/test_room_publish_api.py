"""Drive the actual publish handler with a stubbed HA service boundary."""
from asyncio import Lock
from copy import deepcopy
import importlib
import sys
from types import ModuleType, SimpleNamespace as S
import unittest
from unittest.mock import patch

from shapely.geometry import MultiPolygon, Point, Polygon, box

from test_roborock_coverage_adapter import adapter, content, ops


def load_api():
    names = ('homeassistant', 'homeassistant.auth', 'homeassistant.auth.permissions',
             'homeassistant.auth.permissions.const', 'homeassistant.components', 'homeassistant.helpers',
             'homeassistant.helpers.area_registry', 'homeassistant.helpers.device_registry',
             'homeassistant.helpers.entity_registry', 'homeassistant.helpers.floor_registry',
             'homeassistant.helpers.storage', 'probatio')
    modules = {n: ModuleType(n) for n in names}
    modules['homeassistant.auth.permissions.const'].POLICY_READ='read'
    modules['homeassistant.components'].websocket_api=S(websocket_command=lambda schema:lambda f:f,
                                                       require_admin=lambda f:f,async_response=lambda f:f)
    modules['homeassistant.helpers.storage'].Store=object
    modules['probatio'].Required=modules['probatio'].Optional=lambda key, **kw:key
    with patch.dict(sys.modules, modules):
        return importlib.import_module('vm_adapter_test.room_api')


api=load_api()


def trace(region_id,area,x0,x1):
    return {'id':region_id,'area_id':area,'points':[{'x':x,'y':y} for x,y in ((x0,0),(x1,0),(x1,4),(x0,4))]}


class Store:
    def __init__(self,old):
        self.old=old
        self.writes=[]
    async def async_load(self):
        return deepcopy(self.old)
    async def async_save(self,value):
        self.writes.append(deepcopy(value))
        self.old=deepcopy(value)


class PublishTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        c=content(3,1,b'\xff\xff\xff')
        self.fp=adapter.read_footprint(c)
        self.snapshot={'flag':0, 'image_uid':'fixture', 'selected':object(), 'content':c, 'footprint':self.fp,
                       'context':{'signature':'current','legacy_signature':'legacy'}}
        self.old={'signature':'legacy','size':[12,4],'revision':5,'regions':[trace('a','existing',0,4)]}
        self.store=Store(self.old)
        self.created=[];self.errors=[];self.results=[]
        self.areas={'existing':S(id='existing',name='Kitchen',floor_id=None)}
        self.registry=S(async_create=self._create)
        self.conn=S(send_error=lambda *x:self.errors.append(x),send_result=lambda *x:self.results.append(x))
        self.hass=S(data={api._KEY:(self.store,Lock())},async_add_executor_job=self._job)
        self.msg={'id':1,'signature':'current','footprint':self.fp.identity,'revision':5,
                  'regions':[trace('a','existing',0,4),trace('b','new-entry',4,12)],
                  'new_rooms':[{'id':'new-entry','name':'Hall', 'floor_id':None}]}
        self.enterContext(patch.object(api,'_choices',return_value=(self.areas,{})))
        self.enterContext(patch.object(api,'_context',return_value=({},None,None)))
        self.enterContext(patch.object(api,'_current',return_value=(0,c)))
        self.enterContext(patch.object(api,'_snapshot',side_effect=self._snapshot))
        self.enterContext(patch.object(api.ar,'async_get',return_value=self.registry,create=True))

    def _create(self,**fields):
        self.created.append(fields)
        return S(id='hall')

    async def _job(self,job,*args):
        return job(*args)

    async def _snapshot(self,*args):
        return self.snapshot

    def assert_unchanged(self):
        self.assertFalse(self.store.writes)
        self.assertFalse(self.created)
        self.assertFalse(self.results)
        self.assertEqual(self.store.old,self.old)

    async def test_legacy_assignment_reuses_the_old_id_and_publishes_only_referenced_plan(self):
        self.msg['new_rooms'].append({'id':'unused','name':'Unused','floor_id':None})
        await api.save_room_layout(self.hass,self.conn,self.msg)
        self.assertFalse(self.errors)
        self.assertEqual(self.created,[{'name':'Hall','floor_id':None}])
        self.assertEqual(len(self.store.writes),1)
        saved=self.store.writes[0]
        self.assertEqual(saved['revision'],6)
        self.assertEqual(saved['schema'],3)
        self.assertEqual([r['area_id'] for r in saved['regions']],['existing','hall'])
        self.assertEqual(self.old['regions'][0]['area_id'],'existing')

    async def test_overlap_or_void_is_rejected_before_area_creation(self):
        for start,expected in ((3,'1 overlap'),(5,'1 void')):
            with self.subTest(start=start):
                self.msg['regions'][1]=trace('b','new-entry',start,12)
                await api.save_room_layout(self.hass,self.conn,self.msg)
                self.assertIn(expected,self.errors[-1][-1]);self.assert_unchanged()

    async def test_stale_footprint_or_revision_is_rejected(self):
        self.msg['footprint']='different'
        await api.save_room_layout(self.hass,self.conn,self.msg)
        self.assertIn('footprint changed',self.errors[-1][-1]);self.assert_unchanged()
        self.msg.update(footprint=self.fp.identity,revision=4)
        await api.save_room_layout(self.hass,self.conn,self.msg)
        self.assertIn('newer layout',self.errors[-1][-1]);self.assert_unchanged()

    async def test_cache_changed_between_check_and_write_is_rejected(self):
        with patch.object(api,'_current',return_value=(0,object())):
            await api.save_room_layout(self.hass,self.conn,self.msg)
        self.assertIn('map updated',self.errors[-1][-1]);self.assert_unchanged()

    async def test_published_outline_survives_obstacle_and_reprojects_on_read(self):
        blocked=adapter.read_footprint(content(3,1,b'\xff\x01\xff'))
        self.snapshot['footprint']=blocked
        self.msg.update(footprint=blocked.identity,regions=[trace('a','existing',0,8),trace('b','new-entry',8,12)])
        await api.save_room_layout(self.hass,self.conn,self.msg)
        self.assertFalse(self.errors)
        saved=self.store.writes[0]
        self.areas['hall']=S(id='hall',name='Hall',floor_id=None)
        self.assertTrue(api._same_frame(self.snapshot,saved))
        blocked_view=api._initial_view(blocked,saved,False,self.areas,{})
        reopened=api._initial_view(self.fp,saved,False,self.areas,{})
        self.assertTrue(blocked_view['can_publish'] and reopened['can_publish'])
        left_closed=blocked_view['regions'][0]
        left_open=reopened['regions'][0]
        self.assertEqual(left_closed['intent'],left_open['intent'])
        self.assertNotEqual(left_closed['polygons'],left_open['polygons'])
        projected=ops.shape_of({'polygons':left_open['polygons']},self.fp.size)[0]
        self.assertTrue(projected.equals(box(0,0,8,4)))
        self.assertEqual(self.store.writes,[saved])
        self.assertEqual(left_open['area_id'],'existing')

    async def test_newly_traversable_gap_or_overlap_prevents_save(self):
        old_fp=adapter.read_footprint(content(3,1,b'\xff\x01\xff'))
        for edges,issue in (((4,8),'void'),((8,4),'overlap')):
            with self.subTest(issue=issue):
                self.msg['regions']=[trace('a','existing',0,edges[0]),trace('b','new-entry',edges[1],12)]
                api._publish_plan(old_fp,self.msg,self.areas,{})
                await api.save_room_layout(self.hass,self.conn,self.msg)
                self.assertIn(f'1 {issue}',self.errors[-1][-1]);self.assert_unchanged()

    async def test_entirely_blocked_draft_is_pruned_without_creating_an_area(self):
        blocked=adapter.read_footprint(content(3,1,b'\xff\x01\xff'))
        self.msg['regions']=[trace('a','existing',0,4),trace('b','new-entry',4,8),trace('c','existing',8,12)]
        view=api._draft(blocked,{**self.msg,'action':'analyze'},self.areas,{})
        self.assertEqual(view['issues'],[])
        self.assertTrue(view['can_publish'])
        self.assertEqual([r['id'] for r in view['regions']],['a','c'])
        self.snapshot['footprint']=blocked
        self.msg['footprint']=blocked.identity
        await api.save_room_layout(self.hass,self.conn,self.msg)
        self.assertFalse(self.errors or self.created)
        self.assertEqual([r['id'] for r in self.store.writes[0]['regions']],['a','c'])

    async def test_overlap_lists_all_claimants_and_accepts_unassigned_owner(self):
        self.areas['dining']=S(id='dining',name='Dining Room',floor_id=None)
        base={**self.msg,'new_rooms':[],'action':'analyze','regions':[
            trace('a','existing',0,7),trace('b',None,3,8),trace('c','dining',4,12),
            trace('d','existing',8,12)]}
        view=api._draft(self.fp,base,self.areas,{})
        selected=next(i for i in view['issues'] if ops.shape_of(i,self.fp.size)[0].equals(box(4,0,7,4)))
        self.assertEqual(selected['rooms'],['a','b','c'])
        with self.assertRaisesRegex(ValueError,'suggested'):
            api._draft(self.fp,{**base,'action':'resolve','issue':selected['id'],'target_region':'d'},self.areas,{})
        # Commit only the selected authoritative patch, then round-trip the response.
        base['regions']=[{'id':r['id'],'area_id':r['area_id'],'polygons':r['intent']} for r in view['regions']]
        await api.edit_room_layout(self.hass,self.conn,{**base,'action':'resolve','issue':selected['id'],'target_region':'b'})
        self.assertFalse(self.errors or self.created or self.store.writes)
        after=self.results[0][1]
        selected_floor=box(4,0,7,4)
        for room in after['regions']:
            projected=ops.shape_of(room,self.fp.size)[0]
            self.assertEqual(projected.intersection(selected_floor).area,12 if room['id']=='b' else 0)
        self.assertFalse(after['can_publish'])
        self.assertTrue(any(i['kind']=='void' and ops.shape_of(i,self.fp.size)[0].covers(Point(5,2)) for i in after['issues']))
        self.assertFalse(any(i['kind']=='overlap' and i['id']==selected['id'] for i in after['issues']))
        unaffected=next(i for i in view['issues'] if i['rooms']==['c','d'])
        self.assertTrue(any(i['id']==unaffected['id'] for i in after['issues']))

    def test_collapsed_room_remainders_never_lose_valid_floor_or_become_ghosts(self):
        fp=S(shape=box(0,0,10,10).union(box(15,0,20,10)),size=(20,10),unresolved=False)
        fine_edge=Polygon([(0,0),(10,0),(10,2),(14,2),(14,2.0000003),(10,2.0000003),(10,10),(0,10)])
        kitchen=box(0,0,10,10)
        tail=box(15,0,20,10)
        blocked_tail=box(11,5,12,6)
        self.areas['dining']=S(id='dining',name='Dining Room',floor_id=None)
        for donor,surviving in [(fine_edge,None),(MultiPolygon([fine_edge,tail]),tail),
                                (MultiPolygon([fine_edge,blocked_tail]),None)]:
            with self.subTest(donor=donor.geom_type,surviving=bool(surviving)):
                regions=[ops.serialize_region(ops.Region('a','existing',kitchen)),
                         ops.serialize_region(ops.Region('b','dining',donor))]
                base={'new_rooms':[],'regions':regions,'action':'analyze'}
                view=api._draft(fp,base,self.areas,{})
                issue=next(i for i in view['issues'] if i['kind']=='overlap')
                out=api._draft(fp,{**base,'action':'resolve','issue':issue['id'],'target_region':'a'},self.areas,{})
                self.assertEqual(out['can_publish'],surviving is not None)
                self.assertEqual([r['id'] for r in out['regions']],['a','b'] if surviving is not None else ['a'])
                self.assertTrue(ops.shape_of(out['regions'][0],fp.size)[0].equals(kitchen))
                self.assertFalse(any(i['kind']=='overlap' for i in out['issues']))
                if surviving is not None:
                    self.assertTrue(ops.shape_of(out['regions'][1],fp.size)[0].equals(tail))

    def test_saved_room_without_current_floor_is_hidden_data_but_can_reopen(self):
        blocked=adapter.read_footprint(content(3,1,b'\xff\x01\xff'))
        self.areas['dining']=S(id='dining',name='Dining Room',floor_id=None)
        regions=[trace('a','existing',0,4),trace('b','dining',4,8),trace('c','existing',8,12)]
        old={**self.old,'regions':regions}
        view=api._initial_view(blocked,old,False,self.areas,{})
        self.assertEqual([r['id'] for r in view['regions'] if r['polygons']],['a','c'])
        self.assertEqual(view['regions'][1]['id'],'b')
        msg={'new_rooms':[],'regions':regions}
        intent,_=api._publish_plan(blocked,msg,self.areas,{},api._saved_ids(old))
        self.assertEqual([r['id'] for r in intent],['a','b','c'])
        reopened=api._initial_view(self.fp,{**old,'regions':intent},False,self.areas,{})
        self.assertEqual([r['id'] for r in reopened['regions'] if r['polygons']],['a','b','c'])

    def test_schema2_migrates_without_guessing_where_its_outline_was_clipped(self):
        old_fp=adapter.read_footprint(content(3,1,b'\xff\x01\xff'))
        # Old schema stores only the clipped side of each room.
        old={**self.old,'schema':2,'signature':'current',
             'regions':[trace('a','existing',0,4),trace('b','existing',8,12)]}
        blocked=api._initial_view(old_fp,old,False,self.areas,{})
        reopened=api._initial_view(self.fp,old,False,self.areas,{})
        self.assertTrue(api._same_frame(self.snapshot,old))
        self.assertTrue(blocked['can_publish'])
        self.assertEqual([i['kind'] for i in reopened['issues']],['void'])
        self.assertFalse(api._same_frame({**self.snapshot,'context':{'signature':'other'}},old))

    def test_one_trace_assigns_all_enclosed_voids_but_not_outside_or_overlap(self):
        # Four separated floor patches. The trace encloses the first and most
        # of the second, straddles its boundary, and overlaps an existing room.
        fp=adapter.read_footprint(content(8,2,b'\xff\x01\xff\xff\x01\xff\x01\xff'*2))
        kitchen=trace('kitchen','existing',20,24)
        for point in kitchen['points']:
            point['y']*=2
        base={'action':'trace','first':'dining','new_rooms':[],
              'regions':[kitchen,
                         {'id':'dining','area_id':None,'points':[{'x':x,'y':y} for x,y in
                            ((0,0),(14,0),(14,6),(23,6),(23,8),(0,8))]}]}
        before=api._draft(fp,base,self.areas,{})
        self.assertEqual(len(before['regions'][0]['polygons']),3)
        self.assertIn('overlap',[i['kind'] for i in before['issues']])
        self.areas['dining_area']=S(id='dining_area',name='Dining Room',floor_id=None)
        base['regions'][1]['area_id']='dining_area'
        after=api._draft(fp,{**base,'action':'analyze'},self.areas,{})
        issues=[(i['kind'],ops.shape_of(i,fp.size)[0]) for i in after['issues']]
        self.assertEqual(len(after['regions'][0]['polygons']),3)
        # First island and the included section of the straddling island are no longer voids.
        for x,y in ((2,2),(10,2)):
            self.assertFalse(any(s.covers(Point(x,y)) for _,s in issues))
        for x,y in ((15,2),(30,2)):
            self.assertTrue(any(k=='void' and s.covers(Point(x,y)) for k,s in issues))
        self.assertTrue(any(k=='overlap' and s.covers(Point(22,7)) for k,s in issues))
        self.assertFalse(after['can_publish'])

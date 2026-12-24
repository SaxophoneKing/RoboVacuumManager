"""Drive the actual publish handler with a stubbed HA service boundary."""
from asyncio import Lock
from copy import deepcopy
import importlib
import sys
from types import ModuleType, SimpleNamespace as S
import unittest
from unittest.mock import patch

from test_roborock_coverage_adapter import adapter, content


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
        self.assertEqual(saved['schema'],2)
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

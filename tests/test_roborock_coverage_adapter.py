"""Pure offline fixtures for the pinned Core/Roborock cache contract."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import importlib
from pathlib import Path
import struct
import sys
from types import ModuleType, SimpleNamespace as S
import unittest

from PIL import Image
from shapely.geometry import box

pkg = ModuleType("vm_adapter_test")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/vacuum_manager")]
sys.modules[pkg.__name__] = pkg
adapter = importlib.import_module("vm_adapter_test.roborock_footprint")
ops = importlib.import_module("vm_adapter_test.room_operations")


def image_block(w, h, data):
    return struct.pack("<HHIIIII", 2, 24, len(data), 100, 30, h, w) + data


def frame(*blocks):
    return struct.pack("<2sHHHHHII", b"rr", 20, 0, 0, 1, 0, 111, 23) + b"".join(blocks)


def content(w, h, data, removed=None, no_go=()):
    png = BytesIO()
    im = Image.new("RGBA", (w * 4, h * 4), (255, 0, 250, 255))  # unrelated to occupancy
    im.save(png, format="PNG")
    dims = S(left=30, top=100, width=w, height=h, scale=4, rotation=0)
    metadata = S(image=S(size=w*h, dimensions=dims, data=im, is_empty=False),
                 additional_parameters={"map_index": 111, "map_sequence": 23, "removed_map": removed},
                 no_go_areas=no_go)
    return S(raw_api_response=frame(image_block(w,h,data)), image_content=png.getvalue(), map_data=metadata)


def fixture_cache(c):
    now = datetime.now(timezone.utc)
    info = S(name="Fixture floor", map_flag=0)
    h = S(home_map_content={0:c}, current_map_data=info, home_map_info={0:info})
    p = S(home=h, maps=S(current_map=0), map_content=S(raw_api_response=c.raw_api_response))
    coord = S(duid="AbC", duid_slug="abc", properties_api=p, last_update_success=True,
              last_home_update=now, _last_home_update_attempt=now-timedelta(seconds=1))
    return S(v1=[coord]), {("roborock","AbC")}, "abc_map_Fixture floor"


class CacheAdapterTests(unittest.TestCase):
    def test_extracts_raw_floor_and_flips_y(self):
        fp=adapter.read_footprint(content(4,2,bytes([0,0,1,0x17,0xff,0x17,0x09,0x00])))
        self.assertEqual(fp.size,(16,8))
        self.assertTrue(fp.shape.equals(box(0,0,8,4).union(box(12,4,16,8))))
        self.assertEqual(fp.unresolved,0)

    def test_keeps_carpet_and_removes_reported_removed_floor(self):
        c=content(3,1,bytes([0x17,0xff,0x17]),{1});c.map_data.carpet_map={2}
        fp=adapter.read_footprint(c)
        self.assertEqual(fp.shape.area,32)
        self.assertFalse(fp.shape.intersects(box(5,1,7,3)))
        self.assertTrue(fp.shape.covers(box(8,0,12,4)))

    def test_no_go_zone_coordinates_are_preserved(self):
        zone=S(as_list=lambda:[1500,5000,1550,5000,1550,5050,1500,5050])
        fp=adapter.read_footprint(content(3,3,bytes([255]*9),no_go=[zone]))
        self.assertTrue(fp.shape.equals(box(0,0,12,12).difference(box(0,4,4,8))))

    def test_scan_unknown_still_blocks_even_when_the_known_floor_is_filled(self):
        fp=adapter.read_footprint(content(4,1,bytes([255,7,3,0x17])))
        self.assertEqual((fp.unresolved,fp.scan,fp.unknown),(2,1,1))
        rooms=tuple(ops.Region(str(i),str(i),part) for i, part in enumerate(fp.shape.geoms))
        self.assertFalse(ops.describe(fp,rooms,{}, {})['can_publish'])
        with self.assertRaisesRegex(ValueError,'unclassified'):
            ops.check_publish(fp,rooms)

    def test_rejects_duplicate_truncated_and_invalid_grid(self):
        valid=image_block(3,1,b'\xff\xff\xff')
        for raw in (frame(valid,valid),frame(valid)[:-1],frame(image_block(3,1,b'\xff')),frame()):
            with self.subTest(raw_len=len(raw)),self.assertRaises(ValueError):
                adapter.decode_image_block(raw)

    def test_rejects_mismatched_transform_and_frame_index(self):
        c=content(1,1,b'\xff');c.map_data.image.dimensions.rotation=90
        with self.assertRaisesRegex(ValueError,'transform'):
            adapter.read_footprint(c)
        c=content(1,1,b'\xff');c.map_data.additional_parameters['map_sequence']=24
        with self.assertRaisesRegex(ValueError,'same cached map frame'):
            adapter.read_footprint(c)

    def test_snapshot_identity_ignores_render_only_sequence_changes(self):
        c=content(1,1,b'\xff');before=adapter.read_footprint(c)
        c.raw_api_response=c.raw_api_response[:16]+struct.pack('<I',24)+c.raw_api_response[20:]
        c.map_data.additional_parameters['map_sequence']=24
        self.assertEqual(adapter.read_footprint(c).identity,before.identity)
        self.assertNotEqual(adapter.read_footprint(content(2,1,b'\xff\x00')).identity,before.identity)

    def test_rejects_inactive_ambiguous_or_only_disk_cached_map(self):
        c=content(1,1,b'\xff');runtime, ids, name=fixture_cache(c)
        self.assertEqual(adapter.select_active_map(runtime, ids, name),(0,c))
        coord=runtime.v1[0];coord.properties_api.maps.current_map=1
        with self.assertRaisesRegex(ValueError,'Select the configured'):
            adapter.select_active_map(runtime, ids, name)
        coord.properties_api.maps.current_map=0
        coord.properties_api.home.home_map_info[1]=S(name='Fixture floor',map_flag=1)
        with self.assertRaisesRegex(ValueError,'unique saved'):
            adapter.select_active_map(runtime, ids, name)
        del coord.properties_api.home.home_map_info[1]
        coord.properties_api.map_content.raw_api_response=None
        with self.assertRaisesRegex(ValueError,'current V1 frame'):
            adapter.select_active_map(runtime,ids,name)
        coord.properties_api.map_content.raw_api_response=c.raw_api_response
        coord._last_home_update_attempt=coord.last_home_update+timedelta(seconds=1)
        with self.assertRaisesRegex(ValueError,'successful map refresh'):
            adapter.select_active_map(runtime,ids,name)

    def test_fill_void_new_room_and_keep_exact_interior_cut(self):
        fp=adapter.read_footprint(content(3,2,bytes([255]*6)))
        kitchen=ops.Region('k','kitchen',box(0,0,5.25,8))
        areas={'kitchen':S(name='Kitchen'),'unused':S(name='Unused')}
        situation=ops.describe(fp,[kitchen],areas,{})
        issue=situation['issues'][0]
        self.assertEqual(issue['rooms'], ['k'])
        self.assertEqual(issue['areas'], ['unused'])
        result=ops.resolve(fp,[kitchen],{'new':{}},areas,issue['id'],None,'new','new-region')
        self.assertTrue(result['can_publish'])
        self.assertIn({'x':5.25,'y':0},result['regions'][0]['polygons'][0][0])

    def test_multipart_split_and_merge_review(self):
        fp=adapter.read_footprint(content(5,3,bytes([255]*15)))
        shape=box(0,0,12,12).difference(box(4,4,8,8)).union(box(16,0,20,4))
        region=ops.Region('a','a',shape)
        parts=ops.review_edit(fp,[region],'divide','a',None,[[2,0],[2,12]])['parts']
        self.assertEqual(len(parts),2)
        self.assertEqual(sum(len(p) for p in parts),3)
        first,s=ops.shape_of({'polygons':parts[0]},fp.size)
        second,s=ops.shape_of({'polygons':parts[1]},fp.size)
        self.assertTrue(first.union(second).equals(shape))
        merged=ops.review_edit(fp,[ops.Region('a','a',first),ops.Region('b','b',second)],'merge','a','b',None)
        self.assertTrue(ops.shape_of({'polygons':merged['intent'][0]},fp.size)[0].equals(shape))

    def test_issue_resolution_never_discards_unrelated_blocked_intent(self):
        fp=adapter.read_footprint(content(4,1,b'\xff\x01\xff\xff'))
        a=ops.Region('a','a',box(0,0,10,4))
        b=ops.Region('b','b',box(8,0,16,4))
        areas={'a':S(name='A'),'b':S(name='B')}
        [issue]=ops.describe(fp,[a,b],areas,{})['issues']
        resolved=ops.resolve(fp,[a,b],{},areas,issue['id'],'b',None,None)
        self.assertTrue(resolved['can_publish'])
        left=resolved['regions'][0]
        self.assertTrue(ops.shape_of({'polygons':left['intent']},fp.size)[0].equals(box(0,0,8,4)))
        self.assertTrue(ops.shape_of(left,fp.size)[0].equals(box(0,0,4,4)))

    def test_divide_merge_preserve_blocked_strip_in_intent_not_preview(self):
        fp=adapter.read_footprint(content(3,1,b'\xff\x01\xff'))
        full=box(0,0,12,4)
        divided=ops.review_edit(fp,[ops.Region('a','a',full)],'divide','a',None,[[6,0],[6,4]])
        intent=[ops.shape_of({'polygons':s},fp.size)[0] for s in divided['intent']]
        floor=[ops.shape_of({'polygons':s},fp.size)[0] for s in divided['parts']]
        self.assertTrue(intent[0].union(intent[1]).equals(full))
        self.assertTrue(floor[0].union(floor[1]).equals(fp.shape))
        merged=ops.review_edit(fp,[ops.Region('a','a',intent[0]),ops.Region('b','b',intent[1])],'merge','a','b',None)
        self.assertTrue(ops.shape_of({'polygons':merged['intent'][0]},fp.size)[0].equals(full))
        self.assertTrue(ops.shape_of({'polygons':merged['parts'][0]},fp.size)[0].equals(fp.shape))

    def test_wholly_blocked_existing_room_retains_id_and_geometry(self):
        blocked=adapter.read_footprint(content(2,1,b'\xff\x01'))
        reopened=adapter.read_footprint(content(2,1,b'\xff\xff'))
        rooms=[ops.Region('a','a',box(0,0,4,4)),ops.Region('b','b',box(4,0,8,4))]
        view=ops.describe(blocked,rooms,dict.fromkeys(('a','b')),{},retain_empty={'a','b'})
        self.assertTrue(view['can_publish'])
        self.assertEqual(view['regions'][1]['polygons'],[])
        intent,active=ops.check_publish(blocked,rooms,retain_empty={'a','b'})
        self.assertEqual(active,{'a'})
        self.assertEqual([r['id'] for r in intent],['a','b'])
        active_view=ops.describe(reopened,rooms,{}, {})
        self.assertTrue(active_view['can_publish'])
        self.assertEqual(active_view['regions'][1]['area_id'],'b')
        self.assertTrue(active_view['regions'][1]['polygons'])

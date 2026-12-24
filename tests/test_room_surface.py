"""Offline surface fixtures: raw V1 mask, robust fitting and exclusive transfer."""
from dataclasses import replace
import importlib
import math
import struct
from types import SimpleNamespace as S
import unittest

from shapely.geometry import LineString, MultiLineString, Polygon, box

from test_roborock_coverage_adapter import adapter, content, frame, image_block, ops
from test_room_publish_api import api

surface = importlib.import_module('vm_adapter_test.room_surface')


def fixture(width, height, columns, occupancy=None, *, mask=True):
    occupancy = occupancy or bytes([255]) * (width * height)
    c = content(width, height, occupancy)
    indices = {i for i in range(width * height) if i % width >= columns[height - 1 - i // width]}
    c.map_data.carpet_map = indices
    bits = bytes(int(i in indices) for i in range(width * height))
    submap = struct.pack('<HHI', 17, 8, len(bits)) + bits
    c.raw_api_response = frame(image_block(width, height, occupancy), *([submap] if mask else []))
    return c


def seam_rooms(points, width, height):
    left = Polygon([(0, 0), *points, (0, height)])
    right = Polygon([(width, 0), (width, height), *reversed(points)])
    return (ops.Region('a', 'kitchen', left), ops.Region('b', 'dining', right))


class SurfaceTests(unittest.TestCase):
    def test_optional_mask_and_top_down_transform(self):
        c = fixture(12, 3, [3, 4, 5])
        fp = adapter.read_footprint(c)
        self.assertTrue(fp.surface.covers(LineString([(12, 0), (12, 4)])))
        self.assertTrue(fp.surface.covers(LineString([(20, 8), (20, 12)])))
        absent = adapter.read_footprint(fixture(12, 3, [3, 4, 5], mask=False))
        self.assertIsNone(absent.surface_id)
        self.assertEqual(absent.identity, fp.identity)
        c.map_data.carpet_map.add(36)
        self.assertIsNone(adapter.read_footprint(c).surface_id)

    def test_no_transition_against_wall_or_unknown(self):
        c = fixture(3, 2, [1, 1], bytes([1, 255, 255, 7, 255, 255]))
        self.assertTrue(adapter.read_footprint(c).surface.is_empty)

    def test_fit_straight_with_scan_jitter(self):
        raw = LineString([(9 + (i % 3 == 1), i) for i in range(30)])
        fit = surface.fit_transition(raw, 1)
        self.assertEqual(len(fit.coords), 2)
        self.assertTrue(all(9 <= x <= 10 for x, y in fit.coords))
        self.assertLess(abs(fit.coords[0][0] - fit.coords[-1][0]), .3)

    def test_fit_preserves_a_sustained_corner(self):
        raw = LineString([(0, 0), (15, 0), (15, 15)])
        fit = surface.fit_transition(raw, 1)
        self.assertEqual(list(fit.coords), list(raw.coords))

    def test_fit_averages_rasterized_arc_without_flattening_it(self):
        width, height = 45, 40
        cols = [10 + round(10 * math.sin(math.pi * y / height)) for y in range(height)]
        fp = adapter.read_footprint(fixture(width, height, cols))
        fit = surface.fit_transition(fp.surface, 4, "curve")
        self.assertGreater(len(fit.coords), 7)
        self.assertLess(len(fit.coords), len(fp.surface.coords))
        self.assertGreater(fit.bounds[2] - fit.bounds[0], 35)
        self.assertLess(fit.hausdorff_distance(fp.surface), 1.35 * 4)
        self.assertTrue(fit.is_simple)

    def test_draft_alignment_shifts_both_rooms_and_leaves_other_regions_untouched(self):
        fp = adapter.read_footprint(fixture(32, 28, [12 + (y in (8, 19)) for y in range(28)]))
        a, _ = seam_rooms([(43, 0), (51, 28), (45, 61), (53, 95), (43, 112)], *fp.size)
        c = ops.Region('c', 'hall', box(108,0,128,112))
        b = ops.Region('b', 'dining', fp.shape.difference(a.shape.union(c.shape)))
        areas = {r.area_id: S(name=r.area_id) for r in (a, b, c)}
        base = {'regions': [ops.serialize_region(r) for r in (a, b, c)], 'new_rooms': [], 'surface_id': fp.surface_id}
        hints = api._draft(fp, {**base, 'action': 'surface_find'}, areas, {})['suggestions']
        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0]['rooms'], ['a', 'b'])
        self.assertEqual(hints[0]['shape'], 'straight')
        self.assertEqual(len(hints[0]['line']), 2)
        self.assertTrue(all(abs(p['x']-48) < 1 for p in hints[0]['line']))
        self.assertNotEqual(hints[0]['line'][0], hints[0]['current'][0])
        args = {**base, 'action': 'surface_apply', 'surface_hint': hints[0]['id']}
        result = api._draft(fp, args, areas, {})
        self.assertTrue(result['can_publish'])
        self.assertFalse(result['issues'])
        self.assertEqual([r['area_id'] for r in result['regions']], ['kitchen', 'dining', 'hall'])
        saved, plans = api._publish_plan(fp, {**base, 'regions': [
            {'id': r['id'], 'area_id': r['area_id'], 'polygons': r['intent']} for r in result['regions']]}, areas, {})
        self.assertEqual(plans, {})  # no new Home Assistant Areas
        for old, new in zip((a, b, c), saved):
            shape = ops.shape_of(new, fp.size)[0]
            self.assertEqual(shape.equals(old.shape), old.id == 'c')
        with self.assertRaisesRegex(ValueError, 'surface scan changed'):
            api._draft(fp, {**args, 'surface_id': 'old'}, areas, {})
        with self.assertRaisesRegex(ValueError, 'no longer current'):
            api._draft(fp, {**args, 'surface_hint': 'old'}, areas, {})

    def test_apply_curve_keeps_area_assignments_and_all_floor(self):
        w, h = 44, 40
        cols = [12 + round(7 * math.sin(math.pi * y / h)) for y in range(h)]
        fp = adapter.read_footprint(fixture(w, h, cols))
        a, b = seam_rooms([(49, 0), (66, 60), (70, 88), (65, 127), (49, 160)], *fp.size)
        areas = {r.area_id: S(name=r.area_id) for r in (a, b)}
        hint, = ops.surface_edit(fp, (a, b), areas, {}, mode='curve')['suggestions']
        self.assertGreater(len(hint['line']), 6)
        self.assertEqual(hint['shape'], 'curve')
        self.assertEqual(hint['line'][0]['y'], 0)
        self.assertEqual(hint['line'][-1]['y'], 160)
        result = ops.surface_edit(fp, (a, b), areas, {}, hint['id'], mode='curve', target=hint['target'])
        self.assertTrue(result['can_publish'])
        self.assertEqual([r['area_id'] for r in result['regions']], ['kitchen', 'dining'])

    def test_rejects_unassigned_floor_and_duplicate_surface_block(self):
        c = fixture(22, 20, [10] * 20)
        fp = adapter.read_footprint(c)
        a, _ = seam_rooms([(42, 0), (42, 80)], *fp.size)
        with self.assertRaisesRegex(ValueError, 'coverage issues'):
            ops.surface_edit(fp, (a,), {}, {})
        c.raw_api_response += struct.pack('<HHI', 17, 8, 0)
        invalid = adapter.read_footprint(c)
        self.assertIsNone(invalid.surface_id)
        self.assertEqual(invalid.identity, fp.identity)

    def test_parallel_edges_detected_but_perpendicular_crossing_is_not(self):
        old = LineString([(32, 0), (32, 72)])
        tracks = MultiLineString([[(29, 0), (29, 72)], [(35, 0), (35, 72)]])
        self.assertEqual(len(list(surface._scan_matches(old, tracks, 4, None))), 2)
        self.assertFalse(list(surface._scan_matches(old, LineString([(0, 35), (70, 35)]), 4, None)))

    def test_auto_straight_for_a_noisy_diagonal_with_outlier_and_moved_joins(self):
        cols = [12 + y // 3 + (y == 19)*3 - (y % 8 == 4) for y in range(44)]
        fp = adapter.read_footprint(fixture(48, 44, cols))
        a, b = seam_rooms([(45, 0), (62, 44), (70, 90), (80, 130), (113, 176)], *fp.size)
        areas = {r.area_id: S(name=r.area_id) for r in (a, b)}
        hint, = ops.surface_edit(fp, (a, b), areas, {})['suggestions']
        self.assertEqual(hint['shape'], 'straight')
        self.assertEqual(len(hint['line']), 2)
        x0, x1 = (p['x'] for p in hint['line'])
        self.assertAlmostEqual(x1 - x0, 44*4/3, delta=4)
        self.assertTrue(ops.surface_edit(fp, (a, b), areas, {}, hint['id'], target=hint['target'])['can_publish'])

    def test_picking_partial_edge_extends_one_straight_segment_without_tapers(self):
        fp = adapter.read_footprint(fixture(32, 60, [12]*60))
        fp = replace(fp, surface=LineString([(48, 70), (48, 132)]), surface_id='partial')
        a, b = seam_rooms([(52, 0), (52, 240)], *fp.size)
        areas = {r.area_id: S(name=r.area_id) for r in (a, b)}
        self.assertEqual(ops.surface_edit(fp, (a, b), areas, {})['suggestions'], [])
        hint, = ops.surface_edit(fp, (a, b), areas, {}, picked=[48, 100])['suggestions']
        self.assertEqual(hint['edge'], [{'x':48, 'y':70}, {'x':48, 'y':132}])
        self.assertEqual(hint['line'], [{'x':48, 'y':0}, {'x':48, 'y':240}])
        self.assertTrue(ops.surface_edit(fp, (a, b), areas, {}, hint['id'], picked=[48, 100],
                                         target=hint['target'])['can_publish'])

    def test_pick_lists_ambiguous_edges_instead_of_choosing_one(self):
        fp = adapter.read_footprint(fixture(26, 28, [12]*28))
        fp = replace(fp, surface=MultiLineString([[(40,0),(40,112)], [(48,0),(48,112)]]), surface_id='dual')
        a, b = seam_rooms([(44, 0), (44, 112)], *fp.size)
        areas = {r.area_id: S(name=r.area_id) for r in (a, b)}
        self.assertFalse(ops.surface_edit(fp, (a, b), areas, {})['suggestions'])
        hints = ops.surface_edit(fp, (a, b), areas, {}, picked=[47, 50])['suggestions']
        self.assertEqual([h['edge'][0]['x'] for h in hints], [48, 40])
        self.assertNotEqual(hints[0]['target'], hints[1]['target'])

    def test_exact_corner_override_and_matching_preview_arguments_for_apply(self):
        fp = adapter.read_footprint(fixture(38, 36, [12]*36))
        fp = replace(fp, surface=LineString([(48,0),(48,40),(65,80),(65,144)]), surface_id='angled')
        a, b = seam_rooms([(53, 0), (52, 40), (59, 80), (61, 144)], *fp.size)
        areas = {r.area_id: S(name=r.area_id) for r in (a, b)}
        args = {'mode':'angled', 'corners':2, 'picked':[53,48]}
        hint, = ops.surface_edit(fp, (a, b), areas, {}, **args)['suggestions']
        self.assertEqual(hint['shape'], 'angled')
        self.assertEqual(len(hint['line']), 4)
        with self.assertRaisesRegex(ValueError, 'no longer current'):
            ops.surface_edit(fp, (a, b), areas, {}, hint['id'], **{**args, 'corners':1})
        self.assertTrue(ops.surface_edit(fp, (a, b), areas, {}, hint['id'], target=hint['target'], **args)['can_publish'])

    def test_manual_angled_preview_and_apply_without_a_carpet_mask(self):
        fp = adapter.read_footprint(fixture(30, 30, [12]*30, mask=False))
        a, b = seam_rooms([(52, 0), (52, 120)], *fp.size)
        areas = {r.area_id: S(name=r.area_id) for r in (a, b)}
        old = {'regions':[ops.serialize_region(r) for r in (a, b)], 'new_rooms':[],
               'action':'surface_find', 'surface_manual':True, 'surface_pick':[52, 60]}
        seam, = api._draft(fp, old, areas, {})['suggestions']
        self.assertNotIn('id', seam)
        args = {**old, 'surface_shape':'angled', 'surface_corners':2, 'surface_target':seam['target'],
                'points':[[48,1],[58,30],[57,90],[49,119]]}
        hint, = api._draft(fp, args, areas, {})['suggestions']
        self.assertEqual(hint['shape'], 'angled')
        self.assertEqual(len(hint['line']), 4)
        self.assertEqual([hint['line'][i]['y'] for i in (0,3)], [0,120])
        result = api._draft(fp, {**args,'action':'surface_apply','surface_hint':hint['id']}, areas, {})
        self.assertTrue(result['can_publish'])
        self.assertEqual([r['area_id'] for r in result['regions']], ['kitchen', 'dining'])
        with self.assertRaisesRegex(ValueError, 'within the map'):
            api._draft(fp, {**args, 'surface_pick':[-1, 5]}, areas, {})
        with self.assertRaisesRegex(ValueError, 'both endpoints'):
            api._draft(fp, {**args, 'points':[[48,1],[49,119]]}, areas, {})

    def test_manual_straight_fixes_three_room_join(self):
        fp = adapter.read_footprint(fixture(30, 30, [12]*30, mask=False))
        a, _ = seam_rooms([(53, 0), (52, 55), (54,90), (53, 120)], *fp.size)
        a = replace(a, shape=a.shape.intersection(box(0,0,120,84)))
        c = ops.Region('c', 'hall', box(0,84,120,120))
        b = ops.Region('b', 'dining', fp.shape.difference(a.shape.union(c.shape)))
        areas = {r.area_id:S(name=r.area_id) for r in (a,b,c)}
        ctx = {'manual':True,'picked':[52,42]}
        seam, = ops.surface_edit(fp, (a,b,c), areas, {}, **ctx)['suggestions']
        args = {**ctx,'mode':'straight','target':seam['target'],'points':[[48,1],[48,83]]}
        hint, = ops.surface_edit(fp, (a,b,c), areas, {}, **args)['suggestions']
        self.assertEqual(hint['current'][-1], hint['line'][-1])
        self.assertEqual(len(hint['line']), 2)
        self.assertTrue(ops.surface_edit(fp, (a,b,c), areas, {}, hint['id'], **args)['can_publish'])

    def test_cannot_transfer_through_a_blocked_hole(self):
        fp = S(shape=box(0, 0, 20, 40).difference(box(11, 19, 14, 21)), frame=(4,))
        a, b = seam_rooms([(10, 0), (10, 40)], 20, 40)
        hint = {'current': [{'x':10,'y':0}, {'x':10,'y':40}], 'line': [
            {'x':10,'y':0}, {'x':15,'y':4}, {'x':15,'y':36}, {'x':10,'y':40}]}
        with self.assertRaisesRegex(ValueError, 'outside the two rooms'):
            surface.transfer(fp, a, b, hint, ())

    def test_auto_extends_a_partial_noisy_threshold_to_both_stepped_walls(self):
        fp = adapter.read_footprint(fixture(32, 28, [12]*28))
        floor = box(8, 8, 120, 104).union(box(47, 0, 110, 8)).union(box(47, 104, 110, 112))
        pts = [(42, 0), (44, 12), (49, 27), (45, 48), (53, 78), (43, 112)]
        a, b = seam_rooms(pts, *fp.size)  # Saved outlines run past both wall joins.
        areas = {r.area_id: S(name=r.area_id) for r in (a, b)}
        for scan, picked in (([(51, 28), (51, 45), (52, 47), (51, 49), (51, 80)], None),
                             ([(51, 2), (51, 110)], [51, 48]),
                             ([(47, 28), (47, 80)], None)):
            with self.subTest(scan=scan, picked=picked):
                fp = replace(fp, shape=floor, surface=LineString(scan), surface_id='stepped-walls')
                base = {'regions': [ops.serialize_region(r) for r in (a, b)], 'new_rooms': [],
                        'surface_id': fp.surface_id, **({'surface_pick': picked} if picked else {})}
                hint, = api._draft(fp, {**base, 'action': 'surface_find'}, areas, {})['suggestions']
                self.assertEqual(hint['shape'], 'straight', hint.get('reason'))
                self.assertEqual(len(hint['line']), 2)
                self.assertEqual([p['y'] for p in (hint['current'][0], hint['current'][-1])], [8, 104])
                self.assertEqual([p['y'] for p in hint['line']], [0, 112])
                # The last fixture puts the scan axis on a tiny wall step;
                # the fitter should find the nearby clear path, not trace the wall.
                for p in hint['line']:
                    self.assertAlmostEqual(p['x'], scan[0][0], delta=1.1)
                result = api._draft(fp, {**base, 'action': 'surface_apply', 'surface_hint': hint['id'],
                                         'surface_target': hint['target']}, areas, {})
                self.assertTrue(result['can_publish'])
                self.assertFalse(result['issues'])
                publish_regions = [{'id': r['id'], 'area_id': r['area_id'], 'polygons': r['intent']}
                                   for r in result['regions']]
                saved, plans = api._publish_plan(fp, {**base, 'regions': publish_regions}, areas, {})
                self.assertFalse(plans)
                clipped = [ops.shape_of({'polygons': r['polygons']}, fp.size)[0] for r in result['regions']]
                self.assertTrue(clipped[0].union(clipped[1]).equals(floor))
                self.assertEqual(clipped[0].intersection(clipped[1]).area, 0)
                seam = clipped[0].boundary.intersection(clipped[1].boundary)
                line = LineString([(p['x'], p['y']) for p in hint['line']])
                self.assertTrue(seam.equals(line))
                for region, raw in zip(saved, (a, b), strict=True):
                    shape = ops.shape_of(region, fp.size)[0]
                    self.assertTrue(ops._polygon_cut(shape, floor).equals(ops._polygon_cut(raw.shape, floor)))

    def test_auto_straight_keeps_third_room_junction_fixed(self):
        fp = adapter.read_footprint(fixture(32, 28, [12]*28))
        fp = replace(fp, surface=LineString([(48, 16), (48, 76)]), surface_id='near-third-room')
        a, _ = seam_rooms([(53, 0), (52, 55), (54, 90), (53, 112)], *fp.size)
        a = replace(a, shape=a.shape.intersection(box(0, 0, 128, 84)))
        c = ops.Region('c', 'hall', box(0, 84, 128, 112))
        b = ops.Region('b', 'dining', fp.shape.difference(a.shape.union(c.shape)))
        areas = {r.area_id: S(name=r.area_id) for r in (a, b, c)}
        hint, = ops.surface_edit(fp, (a, b, c), areas, {})['suggestions']
        self.assertEqual(hint['shape'], 'straight', hint.get('reason'))
        self.assertEqual(len(hint['line']), 2)
        self.assertNotEqual(hint['line'][0], hint['current'][0])
        self.assertEqual(hint['line'][-1], hint['current'][-1])
        result = ops.surface_edit(fp, (a, b, c), areas, {}, hint['id'], target=hint['target'])
        self.assertTrue(result['can_publish'])
        self.assertFalse(result['issues'])
        self.assertEqual(result['regions'][-1]['intent'], ops.serialize_region(c)['polygons'])

    def test_unmovable_joins_have_a_specific_preview_reason(self):
        fp = adapter.read_footprint(fixture(32, 36, [15]*36))
        fp = replace(fp, surface=LineString([(60, 36), (60, 108)]), surface_id='offset')
        a = ops.Region('a', 'kitchen', box(0, 28, 44, 116))
        b = ops.Region('b', 'dining', box(44, 28, 128, 116))
        c = ops.Region('c', 'hall', box(0, 0, 128, 28))
        d = ops.Region('d', 'entry', box(0, 116, 128, 144))
        regions = (a, b, c, d)
        areas = {r.area_id: S(name=r.area_id) for r in regions}
        hint, = ops.surface_edit(fp, regions, areas, {})['suggestions']
        self.assertNotIn('id', hint)
        self.assertEqual(hint['line'], [])
        self.assertIn('both existing joins', hint['reason'])

    def test_aligned_seam_does_not_get_shifted_to_an_alternate_candidate(self):
        fp = adapter.read_footprint(fixture(32, 28, [12]*28))
        a, b = seam_rooms([(48, 0), (48, 112)], *fp.size)
        areas = {r.area_id: S(name=r.area_id) for r in (a, b)}
        hint, = ops.surface_edit(fp, (a, b), areas, {})['suggestions']
        self.assertNotIn('id', hint)
        self.assertIn('already aligned', hint['reason'])

    def test_alignment_preserves_a_second_boundary_between_the_same_rooms(self):
        fp = adapter.read_footprint(fixture(32, 28, [12]*28))
        floor = fp.shape.difference(box(32, 48, 68, 64))
        fp = replace(fp, shape=floor, surface=LineString([(48, 6), (48, 42)]), surface_id='one-join')
        a, b = seam_rooms([(51, 0), (53, 28), (51, 48), (51, 112)], *fp.size)
        areas = {r.area_id: S(name=r.area_id) for r in (a, b)}
        hint, = ops.surface_edit(fp, (a, b), areas, {})['suggestions']
        self.assertEqual(hint['line'], [{'x': 48, 'y': 0}, {'x': 48, 'y': 48}])
        result = ops.surface_edit(fp, (a, b), areas, {}, hint['id'], target=hint['target'])
        self.assertTrue(result['can_publish'])
        views = [ops.shape_of({'polygons': r['polygons']}, fp.size)[0] for r in result['regions']]
        shared = views[0].boundary.intersection(views[1].boundary)
        self.assertTrue(shared.equals(MultiLineString([[(48, 0), (48, 48)], [(51, 64), (51, 112)]])))

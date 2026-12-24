"""Offline surface fixtures: raw V1 mask, robust fitting and exclusive transfer."""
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
        fit = surface.fit_transition(fp.surface, 4)
        self.assertGreater(len(fit.coords), 7)
        self.assertLess(len(fit.coords), len(fp.surface.coords))
        self.assertGreater(fit.bounds[2] - fit.bounds[0], 35)
        self.assertLess(fit.hausdorff_distance(fp.surface), 5)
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
        hint, = ops.surface_edit(fp, (a, b), areas, {})['suggestions']
        self.assertGreater(len(hint['line']), 6)
        self.assertEqual(hint['current'][0], hint['line'][0])
        self.assertEqual(hint['current'][-1], hint['line'][-1])
        result = ops.surface_edit(fp, (a, b), areas, {}, hint['id'])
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

    def test_ambiguous_parallel_edges_not_offered(self):
        old = LineString([(32, 0), (32, 72)])
        tracks = MultiLineString([[(29, 0), (29, 72)], [(35, 0), (35, 72)]])
        self.assertIsNone(surface._candidate(old, tracks, 4))
        self.assertIsNone(surface._candidate(old, LineString([(0, 35), (70, 35)]), 4))

    def test_cannot_transfer_through_a_blocked_hole(self):
        fp = S(shape=box(0, 0, 20, 40).difference(box(11, 19, 14, 21)))
        a, b = seam_rooms([(10, 0), (10, 40)], 20, 40)
        hint = {'current': [{'x':10,'y':0}, {'x':10,'y':40}], 'line': [
            {'x':10,'y':0}, {'x':15,'y':4}, {'x':15,'y':36}, {'x':10,'y':40}]}
        with self.assertRaisesRegex(ValueError, 'outside the two rooms'):
            surface.transfer(fp, a, b, hint, ())

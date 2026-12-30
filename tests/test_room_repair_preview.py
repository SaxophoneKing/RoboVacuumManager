"""Conservative coverage proposals using local fixture geometry only."""
from copy import deepcopy
from types import SimpleNamespace as S
import unittest
from unittest.mock import patch

from shapely import union_all
from shapely.geometry import box

from test_roborock_coverage_adapter import ops  # installs the offline package alias
from vm_adapter_test import room_recovery as repair


class RepairPreviewTests(unittest.TestCase):
    def ref(self, floor, shapes):
        rooms = [{'id': f'room-{i}', 'area_id': f'area-{i}', 'polygons': repair.shape_rings(shape)}
                 for i, shape in enumerate(shapes)]
        areas = {row['area_id']: S(name=f'Area {i+1}') for i, row in enumerate(rooms)}
        saved = {'revision': 10, 'regions': rooms}
        before = deepcopy(saved)
        result = repair._reference(saved, S(shape=floor, size=(40, 20), unresolved=0), areas,
                                   frame_verified=True, footprint='differs', repair=True, fresh=True)
        self.assertEqual(saved, before)
        self.assertEqual([r['name'] for r in result['rooms']], [a.name for a in areas.values()])
        return result

    def test_clip_keep_room_indices_with_edge_point_and_no_contacts(self):
        floor = union_all([box(0, 0, 20, 4), box(20, 4, 24, 8), box(26, 0, 30, 4)])
        ref = self.ref(floor, [box(1, 0, 8, 6), box(22, 0, 24, 3), box(12, 0, 20, 4)])
        result = ref['repair']
        self.assertEqual(result['state'], 'ready')
        self.assertEqual(ref['outside']['px2'], 20)
        self.assertEqual(result['rooms'][1], {'polygons': [], 'label': None})
        clipped = [repair.shape_of(result['rooms'][i], (40, 20))[0] for i in (0, 2)]
        self.assertTrue(clipped[0].equals(box(1, 0, 8, 4)))
        gaps = result['gaps']
        self.assertEqual([g['rooms'] for g in gaps], [[0], [0, 2], [], []])
        self.assertEqual([g['px2'] for g in gaps], [4, 16, 16, 16])
        patches = [repair.shape_of(g, (40, 20))[0] for g in gaps]
        self.assertTrue(union_all([*clipped, *patches]).equals(floor))
        for i, shape in enumerate([*clipped, *patches]):
            for other in [*clipped, *patches][i+1:]:
                self.assertEqual(shape.intersection(other).area, 0)

    def test_enclosed_floor_gap_fills_without_taking_area_from_another_room(self):
        floor = box(0, 0, 12, 8)
        hole = box(1, 1, 2, 2)
        left, right = box(0, 0, 6, 8).difference(hole), box(6, 0, 12, 8)
        plan = self.ref(floor, [left, right])['repair']
        gap, = plan['gaps']
        self.assertEqual(gap['rooms'], [0])
        filled = repair.shape_of(gap, (40, 20))[0]
        self.assertTrue(filled.equals(hole))
        regions = [ops.Region('left', 'area-0', left.union(filled)), ops.Region('right', 'area-1', right)]
        ops.check_publish(S(shape=floor, unresolved=0), regions)

    def test_overlaps_remain_and_no_changes_is_distinct(self):
        floor = box(0, 0, 12, 8)
        covered = self.ref(floor, [box(0, 0, 6, 8), box(6, 0, 12, 8)])
        self.assertEqual(covered['repair'], {'state': 'no_changes'})
        ref = self.ref(floor, [box(0, 0, 7, 8), box(6, 0, 12, 8)])
        self.assertEqual(ref['repair']['gaps'], [])
        self.assertEqual(ref['overlaps']['px2'], 8)
        regions = [ops.Region(str(i), str(i), repair.shape_of(row, (40, 20))[0])
                   for i, row in enumerate(ref['repair']['rooms'])]
        with self.assertRaisesRegex(ValueError, 'overlap'):
            ops.check_publish(S(shape=floor, unresolved=0), regions)

    def test_complex_plan_does_not_remove_original_diagnostics(self):
        with patch.object(repair, '_MAX_REPAIR_GAPS', 0):
            ref = self.ref(box(0, 0, 12, 8), [box(0, 0, 6, 8)])
        self.assertEqual(ref['state'], 'ready')
        self.assertEqual(ref['gaps']['px2'], 48)
        self.assertEqual(ref['repair'], {'state': 'too_complex'})

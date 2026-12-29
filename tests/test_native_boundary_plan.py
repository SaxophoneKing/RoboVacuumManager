"""Simulate trusted native changes without a transport or real map."""
from importlib import import_module
from types import SimpleNamespace as S
import unittest

from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from test_roborock_coverage_adapter import adapter  # initializes synthetic integration package

planner = import_module('vm_adapter_test.native_boundary_plan')


def plan(areas, native, floor=None):
    floor = unary_union(list(areas.values())) if floor is None else floor
    return planner.plan_boundaries(areas, native, S(shape=floor, frame=(30, 40, 40, 40, 4)),
                                   {key: key.title() for key in areas})


class NativeBoundaryPlanTests(unittest.TestCase):
    def test_preserve_exact_room_plus_multiple_splits_on_larger_segment(self):
        areas = {'office': box(0, 0, 8, 8), 'kitchen': box(8, 0, 16, 8),
                 'dining': box(16, 0, 24, 8), 'hall': box(24, 0, 32, 8)}
        result = plan(areas, {1: areas['office'], 2: box(8, 0, 32, 8)})
        self.assertEqual(result['status'], 'planned')
        self.assertEqual((result['robot_count'], result['target_count'], result['projected_count']), (2, 4, 4))
        first, second = result['steps']
        self.assertEqual((first['kind'], second['kind']), ('split', 'split'))
        self.assertEqual(first['inputs'], ['2'])
        self.assertIn(second['inputs'][0], first['outputs'])
        self.assertNotIn('Office', sum(first['groups'] + second['groups'], []))
        self.assertAlmostEqual(sum(point['y'] for point in first['lines'][0]), 8)

    def test_straight_cut_can_separate_two_groups_before_subdividing(self):
        areas = {'a': box(0, 0, 8, 8), 'b': box(0, 8, 8, 16),
                 'c': box(8, 0, 16, 8), 'd': box(8, 8, 16, 16)}
        result = plan(areas, {5: box(0, 0, 16, 16)})
        self.assertEqual(result['status'], 'planned')
        self.assertEqual([len(side) for side in result['steps'][0]['groups']], [2, 2])
        self.assertEqual(len(result['steps']), 3)

    def test_aligned_area_fragments_merge_but_no_unrelated_room_is_merged(self):
        areas = {'kitchen': box(0, 0, 12, 8), 'dining': box(12, 0, 16, 8)}
        result = plan(areas, {1: box(0, 0, 4, 8), 2: box(4, 0, 12, 8), 3: areas['dining']})
        self.assertEqual(result['status'], 'planned')
        self.assertEqual(result['steps'][0]['kind'], 'merge')
        self.assertEqual(result['steps'][0]['inputs'], ['1', '2'])
        self.assertEqual(result['steps'][0]['groups'], [['Kitchen']])

    def test_shifted_divider_can_split_then_merge_without_changing_another_room(self):
        areas = {'kitchen': box(0, 0, 12, 8), 'dining': box(12, 0, 20, 8), 'hall': box(20, 0, 24, 8)}
        result = plan(areas, {1: box(0, 0, 8, 8), 2: box(8, 0, 20, 8), 3: areas['hall']})
        self.assertEqual(result['status'], 'planned')
        self.assertEqual([s['kind'] for s in result['steps']], ['split', 'merge'])
        self.assertEqual(result['steps'][0]['inputs'], ['2'])
        self.assertIn('1', result['steps'][1]['inputs'])

    def test_nonrepresentable_transition_is_never_approximated(self):
        floor = box(0, 0, 16, 16)
        a = Polygon([(0, 0), (8, 0), (9, 8), (8, 16), (0, 16)])
        result = plan({'a': a, 'b': floor.difference(a)}, {8: floor})
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['steps'], [])
        self.assertEqual(result['unplanned'], ['A', 'B'])

    def test_equal_room_count_not_equal_boundaries(self):
        a, b = box(0, 0, 8, 16), box(8, 0, 16, 16)
        result = plan({'a': a, 'b': b}, {1: box(0, 0, 16, 8), 2: box(0, 8, 16, 16)})
        self.assertEqual(result['robot_count'], result['target_count'])
        self.assertNotEqual(result['status'], 'matches')
        self.assertEqual(plan({'a': a, 'b': b}, {1: a, 2: b})['status'], 'matches')

    def test_no_pretend_native_coverage_for_unsegmented_floor(self):
        a, b = box(0, 0, 8, 16), box(8, 0, 16, 16)
        result = plan({'a': a, 'b': b}, {1: a})
        self.assertTrue(result['unsegmented'])
        self.assertEqual(result['unplanned'], ['B'])
        self.assertEqual(result['status'], 'blocked')

    def test_does_not_join_disconnected_fragments_across_a_wall(self):
        a, b = box(0, 0, 4, 8), box(8, 0, 12, 8)
        result = plan({'kitchen': a.union(b)}, {1: a, 2: b})
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['unplanned'], ['Kitchen'])

    def test_does_not_snap_to_integer_robot_coordinates_if_that_moves_divider(self):
        floor = box(0, 0, 16, 8)
        a = box(0, 0, 7.99, 8)
        result = plan({'a': a, 'b': floor.difference(a)}, {1: floor})
        self.assertEqual(result['status'], 'blocked')

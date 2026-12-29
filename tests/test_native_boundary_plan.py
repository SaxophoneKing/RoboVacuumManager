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

    def test_allows_equivalent_sub_cell_rounding_without_moving_published_line(self):
        floor = box(0, 0, 16, 8)
        a = box(0, 0, 7.99, 8)
        result = plan({'a': a, 'b': floor.difference(a)}, {1: floor})
        self.assertEqual(result['status'], 'planned')
        step = result['steps'][0]
        self.assertTrue(step['grid_equivalent'])
        self.assertTrue(all(abs(p['x']-7.99) < 1e-6 for p in step['lines'][0]))

    def test_angled_true_boundary_is_not_treated_as_bent(self):
        floor = box(0, 0, 16, 16)
        a = Polygon([(0, 0), (6.21, 0), (13.06, 16), (0, 16)])
        report = plan({'kitchen': a, 'dining': floor.difference(a)}, {3: floor})
        self.assertEqual(report['status'], 'planned')
        self.assertTrue(report['steps'][0]['grid_equivalent'])
        self.assertEqual(report['blockers'], [])

    def test_reports_ambiguous_centre_at_original_or_rounded_boundary(self):
        floor = box(0, 0, 16, 16)
        a = box(0, 0, 5.99, 16)
        report = plan({'a': a, 'b': floor.difference(a)}, {3: floor})
        self.assertEqual(report['status'], 'blocked')
        self.assertEqual(report['blockers'][0]['checks'][0],
                         {'reason': 'grid_tie', 'count': 1, 'cell': {'row': 1, 'column': 2}})

    def test_reports_cell_ownership_changed_by_angled_rounding(self):
        floor = box(0, 0, 16, 16)
        a = Polygon([(0, 0), (5.94, 0), (6.50, 16), (0, 16)])
        report = plan({'a': a, 'b': floor.difference(a)}, {3: floor})
        self.assertEqual(report['status'], 'blocked')
        self.assertEqual(report['blockers'][0]['checks'][0],
                         {'reason': 'grid_changed', 'count': 1, 'cell': {'row': 1, 'column': 2}})

    @staticmethod
    def mingled():
        floor = box(0, 0, 24, 24)
        u = Polygon([(4, 0), (20, 0), (20, 18), (16, 18), (16, 4), (8, 4), (8, 18), (4, 18)])
        remainder = floor.difference(u)
        return floor, {3: u, 4: remainder.intersection(box(0, 0, 24, 20)), 5: box(0, 20, 24, 24)}

    def test_temporary_joins_are_emitted_only_with_complete_resplit_and_never_touch_matching_rooms(self):
        floor, native = self.mingled()
        bedroom, bath = box(24, 0, 32, 12), box(24, 12, 32, 24)
        areas = {'bedroom': bedroom, 'bath': bath, 'kitchen': box(0, 0, 24, 12), 'dining': box(0, 12, 24, 24)}
        report = plan(areas, {1: bedroom, 2: bath, **native})
        self.assertEqual(report['status'], 'planned')
        self.assertEqual([s['kind'] for s in report['steps']], ['merge', 'merge', 'split'])
        self.assertTrue(all(step['temporary'] for step in report['steps'][:2]))
        self.assertEqual([r['segment'] for r in report['inventory'] if r['protected']], ['1', '2'])
        self.assertFalse({'1', '2'} & {r for s in report['steps'] for r in s['inputs']})

    def test_failed_temporary_resplit_does_not_leak_any_join_into_plan(self):
        floor, native = self.mingled()
        a = Polygon([(0, 0), (24, 0), (24, 12), (12, 13), (0, 12)])
        report = plan({'a': a, 'b': floor.difference(a)}, native)
        self.assertEqual(report['status'], 'blocked')
        self.assertEqual(report['steps'], [])
        self.assertTrue(report['blockers'])

    def test_five_native_segments_to_nine_areas_with_four_angled_transitions(self):
        lower = box(48, 0, 64, 8)
        upper = box(48, 8, 64, 16)
        a, b, c = [box(x, 0, x+16, 16) for x in (0, 16, 32)]

        def left_side(x, bottom, top):
            return Polygon([(x, 0), (bottom, 0), (top, 16), (x, 16)])

        kitchen = left_side(0, 6.21, 13.06)
        hall = left_side(16, 22.21, 29.06)
        entry = left_side(32, 36.21, 37.06)
        entry_and_living = left_side(32, 43.21, 44.06)
        targets = {'bedroom': lower, 'master bath': upper,
                   'kitchen': kitchen, 'dining': a.difference(kitchen),
                   'hall': hall, 'guest bath': b.difference(hall),
                   'entry': entry, 'living': entry_and_living.difference(entry), 'nursery': c.difference(entry_and_living)}
        result = plan(targets, {1: lower, 2: upper, 3: a, 4: b, 5: c})
        self.assertEqual(result['status'], 'planned')
        self.assertEqual((result['robot_count'], result['target_count'], result['projected_count']), (5, 9, 9))
        self.assertEqual(len(result['steps']), 4)
        self.assertFalse({'1', '2'} & {r for step in result['steps'] for r in step['inputs']})

"""Verify first-edit preflight on synthetic native partitions, without a robot."""
from importlib import import_module
from types import SimpleNamespace as S
import unittest
from unittest.mock import patch

from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from test_roborock_coverage_adapter import adapter  # initializes synthetic integration package

review = import_module('vm_adapter_test.native_first_edit')


def fixture(areas, native):
    return (areas, native, S(shape=unary_union(list(areas.values())), frame=(30, 40, 40, 40, 4)),
            {k: k.title() for k in areas})


class FirstEditTests(unittest.TestCase):
    def test_first_divide_works_even_when_unrelated_bent_transition_blocks_full_plan(self):
        bent = Polygon([(32, 0), (40, 0), (41, 8), (40, 16), (32, 16)])
        areas = {'bedroom': box(0, 0, 8, 8), 'bath': box(8, 0, 16, 8), 'kitchen': box(16, 0, 24, 8),
                 'dining': box(24, 0, 32, 8), 'hall': bent, 'nursery': box(32, 0, 48, 16).difference(bent)}
        inputs = fixture(areas, {1: areas['bedroom'], 2: areas['bath'], 3: box(16, 0, 32, 8), 4: box(32, 0, 48, 16)})
        old = import_module('vm_adapter_test.native_boundary_plan').plan_boundaries(*inputs)
        self.assertEqual(old['status'], 'partial')
        report = review.first_edit_review(*inputs)
        self.assertEqual(report['candidate']['segments'], [3])
        self.assertEqual(report['candidate']['kind'], 'split')
        self.assertEqual(set(report['candidate']['completed']), {'Kitchen', 'Dining'})
        self.assertEqual({s['segment'] for s in report['segments'] if s['protected']}, {1, 2})
        a = report['segments'][2]['overlaps'][0]
        self.assertEqual((a['segment_percent'], a['space_percent']), (50, 100))
        self.assertIn('no_straight_transition', {c['reason'] for c in report['segments'][3]['checks']})

    def test_adjacent_fragments_merge_into_one_room_and_do_not_touch_exact_neighbor(self):
        inputs = fixture({'hall': box(0, 0, 16, 8), 'bath': box(16, 0, 24, 8)},
                         {1: box(16, 0, 24, 8), 3: box(0, 0, 8, 8), 5: box(8, 0, 16, 8)})
        result = review.first_edit_review(*inputs)
        self.assertEqual(result['candidate']['segments'], [3, 5])
        self.assertEqual(result['candidate']['kind'], 'merge')
        self.assertEqual(result['candidate']['completed'], ['Hall'])
        self.assertTrue(result['segments'][0]['protected'])
        self.assertFalse(result['candidate']['needs_followup_split'])

    def test_merge_that_erases_published_edge_is_not_a_candidate(self):
        inputs = fixture({'hall': box(0, 0, 8, 16), 'bath': box(8, 0, 16, 16)},
                         {3: box(0, 0, 8, 8), 4: box(8, 0, 16, 8)})
        result = review.first_edit_review(*inputs)
        self.assertIsNone(result['candidate'])
        self.assertTrue(all('merge_removes_published_edge' in {c['reason'] for c in s['checks']}
                            for s in result['segments'][:2]))
        self.assertIsNone(result['segments'][2]['segment'])
        self.assertEqual(result['segments'][2]['checks'][0]['reason'], 'unsegmented')

    def test_detached_pieces_are_diagnostic_not_first_edit(self):
        floor = box(0, 0, 16, 8).union(box(24, 0, 32, 8))
        inputs = fixture({'hall': box(0, 0, 8, 8).union(box(24, 0, 32, 8)), 'bath': box(8, 0, 16, 8)}, {7: floor})
        result = review.first_edit_review(*inputs)
        self.assertIsNone(result['candidate'])
        self.assertEqual(result['segments'][0]['components'], 2)
        self.assertEqual(result['segments'][0]['checks'][0]['reason'], 'detached_floor')

    def test_quantization_tie_retains_example_robot_cell(self):
        inputs = fixture({'hall': box(0, 0, 10, 8), 'bath': box(10, 0, 16, 8)}, {3: box(0, 0, 16, 8)})
        result = review.first_edit_review(*inputs)
        check = next(c for c in result['segments'][0]['checks'] if c['reason'] == 'grid_tie')
        self.assertEqual(check['cell'], {'row': 1, 'column': 3})
        self.assertIsNone(result['candidate'])

    def test_search_limit_is_distinct_from_failed_geometry(self):
        inputs = fixture({'hall': box(0, 0, 8, 8), 'bath': box(8, 0, 16, 8)}, {3: box(0, 0, 16, 8)})
        with patch.object(review, 'MAX_TRIALS', 0):
            result = review.first_edit_review(*inputs)
        self.assertTrue(result['limited'])
        self.assertIsNone(result['candidate'])
        self.assertEqual(result['segments'][0]['checks'][0]['reason'], 'search_limit')

    def test_mixed_merge_needs_a_verified_followup_cut(self):
        # The obsolete horizontal divide hits the intended diagonal at a
        # fractional coordinate. Rounding either short cut moves the seam,
        # but the complete diagonal has exact integer endpoints.
        shape = box(0, 0, 16, 12)
        a = Polygon([(0, 0), (16, 12), (0, 12)])
        inputs = fixture({'a': a, 'b': shape.difference(a)}, {3: box(0, 0, 16, 4), 4: box(0, 4, 16, 12)})
        report = review.first_edit_review(*inputs)
        self.assertEqual(report['candidate']['kind'], 'merge')
        self.assertEqual(report['candidate']['segments'], [3, 4])
        self.assertTrue(report['candidate']['needs_followup_split'])
        self.assertEqual(report['candidate']['completed'], [])

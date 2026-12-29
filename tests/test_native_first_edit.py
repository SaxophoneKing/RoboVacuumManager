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

    def test_detached_pieces_on_opposite_side_or_projected_line_do_not_block_divide(self):
        main = box(0, 0, 16, 8)
        # Two Hall pieces are outside the finite divider: one is on its opposite
        # geometric side, the other straddles the infinite projection of it.
        hall_fragments = box(24, 0, 32, 8).union(box(4, 12, 12, 16))
        bath_fragment = box(0, 12, 2, 16)
        bedroom = box(32, 12, 36, 16).union(box(36, 20, 40, 24))
        areas = {'hall': box(0, 0, 8, 8).union(hall_fragments),
                 'bath': box(8, 0, 16, 8).union(bath_fragment), 'bedroom': bedroom}
        inputs = fixture(areas, {1: bedroom, 7: unary_union([main, hall_fragments, bath_fragment])})
        result = review.first_edit_review(*inputs)
        candidate = result['candidate']
        self.assertTrue(result['segments'][0]['protected'])
        self.assertEqual(result['segments'][1]['components'], 4)
        self.assertEqual(candidate['segments'], [7])
        self.assertEqual((candidate['detached_kept'], candidate['detached_unresolved']), (3, 0))
        self.assertCountEqual(candidate['completed'], ['Hall', 'Bath'])
        self.assertEqual({(pt['x'], pt['y']) for pt in candidate['lines'][0]}, {(8, 0), (8, 8)})

    def test_unresolved_detached_ownership_does_not_hide_valid_connected_boundary(self):
        main = box(0, 0, 16, 8)
        detached = box(0, 12, 12, 16)
        areas = {'hall': box(0, 0, 8, 8).union(box(0, 12, 4, 16)),
                 'bath': box(8, 0, 16, 8).union(box(4, 12, 12, 16))}
        result = review.first_edit_review(*fixture(areas, {3: main.union(detached)}))
        candidate = result['candidate']
        self.assertEqual((candidate['detached_kept'], candidate['detached_unresolved']), (0, 1))
        self.assertEqual(candidate['completed'], [])
        self.assertEqual({(pt['x'], pt['y']) for pt in candidate['lines'][0]}, {(8, 0), (8, 8)})
        self.assertIn('detached_owner_unresolved', {c['reason'] for c in result['segments'][0]['checks']})

    def test_no_connected_divider_when_owners_are_in_fully_separate_pieces(self):
        a, b = box(0, 0, 8, 8), box(20, 0, 28, 8)
        result = review.first_edit_review(*fixture({'a': a, 'b': b}, {3: a.union(b)}))
        self.assertIsNone(result['candidate'])
        self.assertEqual(result['segments'][0]['checks'][0]['reason'], 'no_divider_within_component')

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

    def test_finite_divide_leaves_other_arm_and_detached_patches_whole(self):
        left, right = box(0, 0, 8, 28), box(16, 0, 24, 28)
        core = unary_union([left, right, box(8, 0, 16, 8)])
        # The intended segment cuts off only the bottom of the left arm.
        # An infinite horizontal line would also cut the right arm.
        patches = [box(12, 20, 15, 24), box(26, 8, 30, 12)]
        isolated = box(0, 16, 8, 28)
        areas = {'kitchen': unary_union([isolated, *patches]), 'dining': core.difference(isolated)}
        report = review.first_edit_review(*fixture(areas, {3: unary_union([core, *patches])}))
        c = report['candidate']
        self.assertEqual(c['segments'], [3])
        self.assertCountEqual(c['completed'], ['Kitchen', 'Dining'])
        self.assertEqual(c['detached_kept'], 2)
        self.assertEqual(c['trace']['endpoints'], [{'x':0, 'y':16}, {'x':8, 'y':16}])
        self.assertEqual((c['trace']['span_count'], c['trace']['piece_count']), (1, 2))

    def test_floor_hole_reports_rejected_short_strokes_before_valid_bridge(self):
        core = box(0, 0, 24, 24).difference(box(8, 8, 16, 16))
        areas = {'dining': core.intersection(box(0, 0, 12, 24)), 'kitchen': core.intersection(box(12, 0, 24, 24))}
        report = review.first_edit_review(*fixture(areas, {3: core}))
        short_a, short_b, bridge = report['segments'][0]['attempts']
        for short in (short_a, short_b):
            self.assertEqual(short['reason'], 'finite_piece_count')
            self.assertEqual((short['span_count'], short['piece_count']), (1, 1))
        self.assertIsNone(bridge['reason'])
        self.assertEqual((bridge['span_count'], bridge['piece_count']), (2, 2))
        self.assertEqual(report['candidate']['trace'], bridge)
        self.assertCountEqual(report['candidate']['completed'], ['Kitchen', 'Dining'])

    def test_rounding_failure_reports_the_rounded_finite_stroke(self):
        from shapely.geometry import LineString
        finite = import_module('vm_adapter_test.native_finite_cut')
        core = box(0, 0, 24, 24)
        # Map pixels round to robot millimeters independently at each endpoint.
        x = 8.016
        areas, _, fp, _ = fixture({'a':box(0, 0, x, 24), 'b':box(x, 0, 24, 24)}, {})
        result, trace = finite.assess_stroke(core, areas, LineString([(x, 0),(x, 24)]), fp.frame, {'grid':1000})
        self.assertIsNone(result)
        self.assertEqual(trace['reason'], 'rounding_moves_boundary')
        self.assertEqual(trace['stage'], 'rounded')
        self.assertAlmostEqual(trace['endpoints'][0]['x'], 8.0)
        self.assertEqual(trace['piece_count'], 2)

    def test_split_error_keeps_segment_attempt_endpoints_and_crossed_floor(self):
        from shapely.errors import GEOSException
        finite = import_module('vm_adapter_test.native_finite_cut')
        shape = box(0, 0, 24, 24)
        inputs = fixture({'a': box(0, 0, 12, 24), 'b': box(12, 0, 24, 24)}, {3: shape})
        with patch.object(finite, 'split', side_effect=GEOSException('do not expose raw exceptions')):
            result = review.first_edit_review(*inputs)
        self.assertIsNone(result['candidate'])
        trace, = result['segments'][0]['attempts']
        self.assertEqual(trace['endpoints'], [{'x':12, 'y':0}, {'x':12, 'y':24}])
        self.assertEqual((trace['span_count'], trace['piece_count']), (1, None))
        self.assertEqual((trace['stage'], trace['error_step']), ('published', 'published_split'))
        self.assertEqual(trace['reason'], 'geometry_check_failed')
        self.assertNotIn('do not expose', str(result))

    def test_rounded_split_error_retains_both_count_states(self):
        from shapely.errors import GEOSException
        finite = import_module('vm_adapter_test.native_finite_cut')
        shape = box(0, 0, 24, 24)
        inputs = fixture({'a': box(0, 0, 12, 24), 'b': box(12, 0, 24, 24)}, {3: shape})
        original = finite.split
        def split_or_error(core, line):
            if split_mock.call_count == 2:
                raise GEOSException('rounded split error')
            return original(core, line)

        with patch.object(finite, 'split', side_effect=split_or_error) as split_mock:
            result = review.first_edit_review(*inputs)
        self.assertIsNone(result['candidate'])
        trace, = result['segments'][0]['attempts']
        self.assertEqual(trace['error_step'], 'rounded_split')
        self.assertEqual(trace['stage'], 'rounded')
        self.assertEqual(trace['published_piece_count'], 2)
        self.assertIsNone(trace['piece_count'])

    def test_clipping_preview_error_does_not_remove_trace_or_change_verdict(self):
        from shapely.errors import GEOSException
        from shapely.geometry import LineString
        shape = box(0, 0, 24, 24)
        inputs = fixture({'a': box(0, 0, 12, 24), 'b': box(12, 0, 24, 24)}, {3: shape})
        with patch.object(LineString, 'intersection', side_effect=GEOSException('clip error')):
            result = review.first_edit_review(*inputs)
        trace = result['candidate']['trace']
        self.assertTrue(trace['crossings_unavailable'])
        self.assertEqual(trace['crossings'], [])
        self.assertIsNone(trace['span_count'])
        self.assertEqual(trace['piece_count'], 2)
        self.assertIsNone(trace['reason'])

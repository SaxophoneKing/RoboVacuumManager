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

    def test_ownership_verifies_the_complete_sides_without_pairwise_polygon_clipping(self):
        from shapely.errors import GEOSException
        from shapely.geometry import LineString
        finite = import_module('vm_adapter_test.native_finite_cut')
        core = box(0, 0, 24, 24)
        a, b = box(0, 0, 12, 24), box(12, 0, 24, 24)
        _,_,fp,_ = fixture({'a':a, 'b':b}, {})
        line = LineString([(12, 0), (12, 24)])
        # If the old owner/side overlay were used here it would throw. The
        # new checker assigns labels first and verifies both full sides.
        with patch.object(finite, 'intersection', side_effect=GEOSException('owner clip failure')):
            result, trace = finite.assess_stroke(core, {'a':a, 'b':b}, line, fp.frame, {'grid':1000})
            self.assertIsNotNone(result)
            self.assertIsNone(trace['reason'])
            overhang = box(14, 0, 16, 4)
            result, trace = finite.assess_stroke(core, {'a':a.union(overhang), 'b':b.difference(overhang)},
                                                 line, fp.frame, {'grid':1000})
        self.assertIsNone(result)
        self.assertEqual(trace['reason'], 'crosses_area')
        self.assertEqual(trace['piece_count'], 2)

    def test_floor_comparison_fallback_does_not_accept_a_moved_boundary(self):
        from shapely.errors import GEOSException
        finite = import_module('vm_adapter_test.native_finite_cut')
        with patch.object(finite, '_same', side_effect=GEOSException('overlay failure')):
            core = box(0, 0, 12, 20)
            self.assertTrue(finite._same_floor(core, box(0, 0, 12.0000001, 20)))
            self.assertFalse(finite._same_floor(core, box(0, 0, 12.08, 20)))

    def test_one_joined_stroke_checks_three_components_and_carries_two_detached_pieces(self):
        # Three floor spans along one divider, with two short gaps. The two
        # Kitchen pieces lie away from the finite stroke and are kept whole.
        components = [box(0, 0, 8, 24), box(12, 0, 24, 24), box(28, 0, 60, 24)]
        core = unary_union(components)
        islands = box(8, 32, 16, 36).union(box(48, 32, 60, 36))
        areas = {'kitchen':core.intersection(box(0, 0, 60, 12)).union(islands),
                 'dining':core.intersection(box(0, 12, 60, 24))}
        report = review.first_edit_review(*fixture(areas, {3:core.union(islands)}))
        candidate = report['candidate']
        self.assertEqual(candidate['segments'], [3])
        self.assertCountEqual(candidate['completed'], ['Kitchen','Dining'])
        self.assertEqual((candidate['detached_kept'], candidate['detached_unresolved']), (2,0))
        trace = candidate['trace']
        self.assertTrue(trace['joined'])
        self.assertEqual((trace['checked_components'], trace['span_count'], trace['piece_count']), (3,3,6))
        self.assertEqual(trace['endpoints'], [{'x':0, 'y':12},{'x':60, 'y':12}])

    def test_joined_stroke_rejects_unrelated_floor_between_spans(self):
        a, b = box(0, 0, 8, 24), box(20, 0, 32, 24)
        core = a.union(b)
        brick = box(12, 8, 16, 16)
        areas = {'kitchen':core.intersection(box(0, 0, 32, 12)).union(brick),
                 'dining':core.intersection(box(0, 12, 32, 24))}
        report = review.first_edit_review(*fixture(areas, {3:core.union(brick)}))
        trace = next(t for t in report['segments'][0]['attempts'] if t.get('joined'))
        self.assertEqual(trace['reason'], 'joined_touches_other_floor')
        self.assertEqual(trace['span_count'], 3)
        self.assertFalse(report['candidate'] and report['candidate']['trace'].get('joined'))

    def test_joined_discovery_allows_small_direction_drift_but_does_not_move_endpoints(self):
        finite = import_module('vm_adapter_test.native_finite_cut')
        # Short synthetic seam spans have slightly different measured slopes.
        spans = [(0,40,10,8), (44,52,7.801,7.401), (56,64,7.198,6.798)]
        lower = [Polygon([(x,0),(ex,0),(ex,ey),(x,y)]) for x,ex,y,ey in spans]
        upper = [Polygon([(x,y),(ex,ey),(ex,24),(x,24)]) for x,ex,y,ey in spans]
        joined = list(finite.finite_strokes({'a':unary_union(lower), 'b':unary_union(upper)}, bridges_only=True))
        (line, is_joined), = joined
        self.assertTrue(is_joined)
        self.assertEqual(list(line.coords)[0], (0,10))
        self.assertAlmostEqual(list(line.coords)[-1][1], 6.798)

    def test_joined_stroke_cannot_cross_a_protected_segment_in_a_gap(self):
        core = box(0,0,8,24).union(box(20,0,32,24))
        protected = box(12,8,16,16)
        areas = {'kitchen':core.intersection(box(0,0,32,12)),
                 'dining':core.intersection(box(0,12,32,24)), 'bedroom':protected}
        report = review.first_edit_review(*fixture(areas, {1:protected, 3:core}))
        self.assertTrue(report['segments'][0]['protected'])
        trace = next(t for t in report['segments'][1]['attempts'] if t.get('joined'))
        self.assertEqual(trace['reason'], 'joined_crosses_outside_segment')

    def test_one_component_can_produce_four_pieces_in_two_zones_without_touching_confirmed_floor(self):
        trunk = box(0,0,40,8)
        core = unary_union([trunk, box(0,0,8,24), box(16,0,24,24), box(32,0,40,24)])
        islands = box(0,30,4,34).union(box(32,30,40,34))
        protected = box(48,0,56,16)
        areas = {'kitchen':core.intersection(box(0,16,40,24)).union(islands),
                 'dining':core.intersection(box(0,0,40,16)), 'bedroom':protected}
        native = {1:protected, 3:core.union(islands)}
        before = {key: shape.wkb for key, shape in native.items()}
        result = review.first_edit_review(*fixture(areas, native))
        self.assertTrue(result['segments'][0]['protected'])
        self.assertEqual(result['segments'][0]['attempts'], [])
        self.assertEqual({key: shape.wkb for key, shape in native.items()}, before)
        candidate = result['candidate']
        self.assertEqual(candidate['segments'], [3])
        self.assertCountEqual(candidate['completed'], ['Kitchen','Dining'])
        self.assertEqual((candidate['detached_kept'], candidate['detached_unresolved']), (2,0))
        trace = candidate['trace']
        self.assertEqual((trace['span_count'], trace['piece_count']), (3,4))
        self.assertEqual(dict(zip((side[0] for side in trace['published_space_groups']), trace['side_piece_counts'], strict=True)),
                         {'Kitchen':3, 'Dining':1})

    def test_published_grouping_is_preserved_in_diagnostics_when_rounding_moves_edge(self):
        from shapely.geometry import LineString
        finite = import_module('vm_adapter_test.native_finite_cut')
        core = unary_union([box(0,0,40,8), box(0,0,8,24), box(16,0,24,24), box(32,0,40,24)])
        seam = 16.016
        owners, _, fp, _ = fixture({'a':core.intersection(box(0,0,40,seam)),
                                   'b':core.intersection(box(0,seam,40,24))}, {})
        result, trace = finite.assess_stroke(core, owners, LineString([(0,seam),(40,seam)]), fp.frame, {'grid':3000})
        self.assertIsNone(result)
        self.assertEqual(trace['reason'], 'rounding_moves_boundary')
        self.assertCountEqual(trace['published_side_piece_counts'], [1,3])
        self.assertEqual(trace['published_piece_count'], 4)
        self.assertNotIn('side_piece_counts', trace)

    def test_ambiguous_piece_is_not_assigned_by_preference(self):
        from shapely.geometry import LineString
        finite = import_module('vm_adapter_test.native_finite_cut')
        pieces = [box(0,0,8,8), box(10,0,18,8), box(20,6,24,14)]
        self.assertIsNone(finite._group_cut_pieces(pieces, LineString([(0,8),(32,8)])))

    def test_slanted_divider_can_group_four_pieces_exactly(self):
        from shapely.geometry import LineString
        finite = import_module('vm_adapter_test.native_finite_cut')
        core = unary_union([box(0,0,40,8), box(0,0,8,24), box(16,0,24,24), box(32,0,40,24)])
        under = Polygon([(0,0),(40,0),(40,15.2),(0,12)])
        owners, _, fp, _ = fixture({'a':core.intersection(under), 'b':core.difference(under)}, {})
        result, trace = finite.assess_stroke(core, owners, LineString([(0,12),(40,15.2)]), fp.frame, {'grid':3000})
        self.assertIsNotNone(result, trace)
        self.assertEqual(trace['piece_count'], 4)
        self.assertCountEqual(trace['side_piece_counts'], [1,3])

    def test_grid_equivalent_rounding_is_reported_but_does_not_pass_exact_check(self):
        from shapely.geometry import LineString
        finite = import_module('vm_adapter_test.native_finite_cut')
        core = box(0,0,24,24)
        edge = 8.016
        owners, _, fp, _ = fixture({'a':box(0,0,edge,24), 'b':box(edge,0,24,24)}, {})
        budget = {'grid':1000}
        result, trace = finite.assess_stroke(core, owners, LineString([(edge,0),(edge,24)]), fp.frame, budget)
        self.assertIsNone(result)
        self.assertEqual(trace['reason'], 'rounding_moves_boundary')
        grid = trace['grid_comparison']
        self.assertEqual(grid['status'], 'equivalent')
        self.assertEqual((grid['compared'], grid['changed'], grid['ambiguous'], grid['partial']), (36,0,0,0))
        self.assertEqual(grid['marks'], [])
        self.assertEqual(budget['grid'], 1000)

    def test_grid_comparison_marks_changed_owner_cells_and_does_not_turn_ties_into_changes(self):
        from shapely.geometry import LineString
        diag = import_module('vm_adapter_test.native_cut_diagnostics')
        core = box(0,0,24,24)
        _, _, fp, _ = fixture({'a':core}, {})
        for x1, status in ((10.02, 'changed'), (10, 'ambiguous')):
            x0 = 9.98
            before = [box(0,0,x0,24),box(x0,0,24,24)]
            after = [box(0,0,x1,24),box(x1,0,24,24)]
            lines = [LineString([(x,0),(x,24)]) for x in (x0,x1)]
            result = diag.compare_rounding(core,before,after,lines,fp.frame,{},fixed_order=True)
            self.assertEqual(result['status'], status)
            self.assertEqual((result['changed'],result['ambiguous']), (6,0) if status=='changed' else (0,6))
            self.assertEqual({cell['column'] for cell in result['marks']}, {3})
            self.assertEqual({cell['row'] for cell in result['marks']}, set(range(1,7)))

    def test_partial_cells_that_rounding_affects_are_not_grid_equivalent(self):
        from shapely.geometry import LineString
        diag = import_module('vm_adapter_test.native_cut_diagnostics')
        core = box(0,0,24,11)
        _, _, fp, _ = fixture({'a':core}, {})
        x0, x1 = 8.016, 8
        before = [box(0,0,x0,11),box(x0,0,24,11)]
        after = [box(0,0,x1,11),box(x1,0,24,11)]
        result = diag.compare_rounding(core,before,after,[LineString([(x,0),(x,11)]) for x in (x0,x1)],fp.frame,{})
        self.assertEqual(result['status'], 'ambiguous')
        self.assertEqual((result['changed'],result['ambiguous'],result['partial']), (0,0,1))
        self.assertEqual([(c['row'],c['column'],c['kind']) for c in result['marks']], [(3,3,'partial')])

    def test_ownership_difference_identifies_only_floor_on_wrong_proposed_side(self):
        from shapely.geometry import LineString
        finite = import_module('vm_adapter_test.native_finite_cut')
        a, b = box(0,0,12,24), box(12,0,24,24)
        core = a.union(b)
        overhang = box(12,4,16,8)
        owners = {'kitchen':a.union(overhang), 'dining':b.difference(overhang)}
        _, _, fp, _ = fixture(owners, {})
        result, trace = finite.assess_stroke(core, owners, LineString([(12,0),(12,24)]), fp.frame, {'grid':1000})
        self.assertIsNone(result)
        self.assertEqual(trace['reason'], 'crosses_area')
        self.assertEqual(trace['stage'], 'published')
        diag = trace['ownership_difference']
        self.assertEqual(diag['status'], 'measured')
        patch, = diag['patches']
        self.assertEqual((patch['published_keys'], patch['proposed_keys']), (['kitchen'], ['dining']))
        self.assertEqual(patch['area_px2'], 16)
        polygon = [[(p['x'],p['y']) for p in ring] for ring in patch['polygons'][0]]
        self.assertTrue(Polygon(polygon[0], polygon[1:]).equals(overhang))
        self.assertNotIn('grid_comparison',trace)

    def test_grid_preview_compares_unrounded_and_rounded_groupings_to_published_layout(self):
        core = unary_union([box(0,0,40,8), box(0,0,8,24), box(16,0,24,24), box(32,0,40,24)])
        # Small vector sliver on one of the three cut spans. The long finite
        # stroke passes all three without changing any robot floor-cell owner.
        dining = core.intersection(box(0,0,40,16)).union(box(16,16,24,16.000008))
        patches = box(0,30,4,34).union(box(44,12,48,20))
        bedroom = box(52,0,60,12)
        areas = {'dining':dining, 'kitchen':core.difference(dining).union(patches), 'bedroom':bedroom}
        native = {1:bedroom, 3:core.union(patches)}
        before = {key:shape.wkb for key, shape in native.items()}
        report = review.first_edit_review(*fixture(areas, native))
        self.assertEqual({key:shape.wkb for key, shape in native.items()}, before)
        c = report['candidate']
        self.assertIsNotNone(c, report)
        self.assertEqual((c['segments'], c['verification'], c['completed']), ([3], 'grid', []))
        self.assertCountEqual(c['groups'], [['Kitchen'], ['Dining']])
        self.assertEqual((c['detached_kept'],c['detached_unresolved']), (2,0))
        self.assertTrue(report['segments'][0]['protected'])
        self.assertEqual(report['segments'][0]['attempts'], [])
        self.assertTrue(c['trace']['grid_preview_verified'])
        self.assertEqual(c['trace']['piece_count'], 4)
        self.assertEqual(c['trace']['ownership_difference']['status'], 'measured')
        for key in ('published_grid_comparison', 'grid_comparison'):
            g = c['trace'][key]
            self.assertEqual((g['status'],g['changed'],g['ambiguous'],g['partial']), ('equivalent',0,0,0))

    def test_grid_preview_blocks_rounding_that_lands_on_a_floor_cell_centre(self):
        from shapely.geometry import LineString
        finite = import_module('vm_adapter_test.native_finite_cut')
        core = box(0,0,24,24)
        x = 10.016
        owners, _, fp, _ = fixture({'a':box(0,0,x,24), 'b':box(x,0,24,24)}, {})
        result, trace = finite.assess_stroke(core, owners, LineString([(x,0),(x,24)]), fp.frame, {'grid':1000},
                                             allow_grid_preview=True)
        self.assertIsNone(result)
        self.assertEqual(trace['reason'],'rounding_moves_boundary')
        self.assertEqual(trace['grid_comparison']['status'],'ambiguous')
        self.assertEqual(trace['grid_comparison']['ambiguous'],6)
        self.assertNotIn('verification',trace)

    def test_grid_preview_requires_detached_floor_to_keep_one_published_owner(self):
        core = box(0,0,24,24)
        detached = box(0,32,16,44)
        areas = {'a':box(0,0,8.016,24).union(box(0,32,4,44)),
                 'b':box(8.016,0,24,24).union(box(4,32,16,44))}
        report = review.first_edit_review(*fixture(areas, {3:core.union(detached)}))
        traces = report['segments'][0]['attempts']
        trace = next(t for t in traces if t['reason'] == 'grid_detached_unresolved')
        self.assertEqual(trace['detached_unresolved'],1)
        self.assertEqual(trace['grid_comparison']['status'],'equivalent')
        self.assertNotIn('grid_preview_verified',trace)
        self.assertFalse(report['candidate'] and report['candidate'].get('verification') == 'grid')

    def test_unrounded_grid_ownership_change_blocks_preview_before_rounding(self):
        from shapely.geometry import LineString
        finite = import_module('vm_adapter_test.native_finite_cut')
        core = box(0,0,24,24)
        owners, _, fp, _ = fixture({'a':box(0,0,9.98,24), 'b':box(9.98,0,24,24)}, {})
        result, trace = finite.assess_stroke(core, owners, LineString([(12,0),(12,24)]), fp.frame, {'grid':1000},
                                             allow_grid_preview=True)
        self.assertIsNone(result)
        self.assertEqual((trace['stage'],trace['reason']), ('published','crosses_area'))
        self.assertEqual(trace['published_grid_comparison']['changed'], 6)
        self.assertNotIn('grid_comparison',trace)

    def test_joined_grid_preview_verifies_each_connected_component_independently(self):
        a, b = box(0,0,8,24), box(12,0,20,24)
        core = a.union(b)
        x = 12.016
        bottom = core.intersection(box(0,x,20,24))
        island = box(28,8,32,16)
        areas = {'kitchen':bottom.union(island), 'dining':core.difference(bottom)}
        report = review.first_edit_review(*fixture(areas, {3:core.union(island)}))
        candidate = report['candidate']
        self.assertEqual((candidate['verification'], candidate['detached_kept']), ('grid',1))
        trace = candidate['trace']
        self.assertTrue(trace['joined'])
        self.assertEqual((trace['checked_components'],trace['grid_components']), (2,2))
        self.assertTrue(trace['grid_preview_verified'])
        self.assertGreater(trace['published_grid_comparison']['compared'], 0)
        self.assertEqual(trace['grid_comparison']['changed'],0)

    def test_grid_verified_payload_uses_vm_transform_and_rejects_non_verified_endpoints(self):
        from copy import deepcopy
        encoder = import_module('vm_adapter_test.native_split_dry_run')
        floor = box(0,0,24,24)
        x = 8.016
        args = fixture({'a':box(0,0,x,24), 'b':box(x,0,24,24)}, {3:floor})
        owners, native, fp, _ = args
        fp.size = (160,160)
        report = review.first_edit_review(*args)
        self.assertEqual(report['candidate']['verification'],'grid')
        snap = {'flag':0,'footprint':fp,'content':S(map_data=S(additional_parameters={}))}
        rev = {'revision':9}
        dry_run = encoder.split_dry_run(snap,rev,report,native)
        self.assertEqual(dry_run['status'],'ready')
        self.assertIsNone(dry_run['map_index'])
        self.assertEqual(dry_run['map_flag'],0)
        # Fixture V1 map left=30, top=40, height=40, 4px per 50mm.
        self.assertEqual(dry_run['payload']['params']['data'],[3,1600,3950,1600,3650])

        invalid = deepcopy(report)
        invalid['candidate']['trace']['endpoints'][0]['x'] += .016  # not the verified rounded stroke
        no_payload = encoder.split_dry_run(snap,rev,invalid,native)
        self.assertEqual(no_payload['status'],'unavailable')
        self.assertNotIn('payload',no_payload)
        invalid = deepcopy(report)
        invalid['candidate']['trace']['grid_preview_verified'] = False
        self.assertEqual(encoder.split_dry_run(snap,rev,invalid,native)['status'],'unavailable')
        invalid = deepcopy(report)
        invalid['candidate']['detached_unresolved'] = 1
        self.assertEqual(encoder.split_dry_run(snap,rev,invalid,native)['status'],'unavailable')
        invalid = deepcopy(report)
        invalid['segments'][0]['protected'] = True
        self.assertEqual(encoder.split_dry_run(snap,rev,invalid,native)['status'],'unavailable')
        self.assertEqual(encoder.split_dry_run(snap,{**rev,'native_sync':'unconfirmed'},report,native)['status'],
                         'unavailable')

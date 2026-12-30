"""Read-only divide-first planning on synthetic V1 geometry (no HA or robot)."""
from importlib import import_module
from types import SimpleNamespace as S
import unittest
from unittest.mock import patch

from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from test_roborock_coverage_adapter import adapter  # initializes synthetic integration package

planner = import_module('vm_adapter_test.native_sequence_plan')
layout = import_module('vm_adapter_test.room_layout')


def footprint(*targets):
    return S(shape=unary_union(targets), frame=(30, 40, 40, 40, 4), size=(160, 160), unresolved=0)


def run(targets, native):
    return planner.simulate_sequence(footprint(*targets), native, targets)


class NativeSequencePlanTests(unittest.TestCase):
    def test_hallway_and_kitchen_divides_precede_all_merges(self):
        targets = [box(0, 0, 12, 8), box(12, 0, 28, 8), box(28, 0, 40, 8),
                   box(0, 16, 20, 24), box(20, 16, 40, 24)]
        # Hallway floor is between the nursery and main-space entrances, and is split
        # across two IDs. The existing Dining segment also has a Kitchen strip.
        native = {4: box(0, 0, 24, 8), 5: box(24, 0, 40, 8),
                  3: box(0, 16, 16, 24), 6: box(16, 16, 40, 24)}
        report = run(targets, native)
        self.assertEqual(report['state'], 'planned', report)
        steps = report['steps']
        self.assertEqual([s['kind'] for s in steps], ['divide']*3+['merge']*2)
        self.assertEqual([s['inputs'] for s in steps[:3]], [['N4'], ['N5'], ['N6']])
        self.assertEqual([s['outputs_rooms'] for s in steps[3:]], [[[2]], [[4]]])
        hallway_fragment = next(p for p, rooms in zip(steps[0]['outputs'], steps[0]['outputs_rooms']) if rooms == [2])
        self.assertEqual(steps[3]['primary'], hallway_fragment)
        self.assertEqual(steps[4]['primary'], 'N3')
        self.assertEqual([r['room'] for r in report['final']], list(range(1, 6)))
        self.assertNotIn('N3', {r['ref'] for r in report['final']})
        self.assertEqual(run(targets, dict(reversed(list(native.items())))), report)

    def test_one_segment_can_be_divided_more_than_once(self):
        targets = [box(0, 0, 8, 8), box(8, 0, 20, 8), box(20, 0, 36, 8)]
        report = run(targets, {7: box(0, 0, 36, 8)})
        first, second = report['steps']
        self.assertEqual((report['state'], first['kind'], second['kind']), ('planned', 'divide', 'divide'))
        self.assertIn(second['inputs'][0], first['outputs'])

    def test_merge_can_reach_third_fragment_through_first_merge(self):
        report = run([box(0, 0, 24, 8)], {3: box(0, 0, 12, 8), 4: box(12, 0, 16, 8), 5: box(16, 0, 24, 8)})
        a, b = report['steps']
        self.assertEqual(a['inputs'], ['N3', 'N4'])
        self.assertEqual(b['inputs'], [a['outputs'][0], 'N5'])
        self.assertEqual(b['primary'], 'N3')

    def test_adjacent_exact_rooms_never_merge_across_target_boundary(self):
        a, b = box(0, 0, 12, 8), box(12, 0, 24, 8)
        report = run([a, b], {3: a, 4: b})
        self.assertEqual(report['state'], 'matches')
        self.assertFalse(report['steps'])
        self.assertEqual([row['ref'] for row in report['final']], ['N3', 'N4'])

    def test_corner_only_contact_does_not_merge(self):
        a, b = box(0, 0, 8, 8), box(8, 8, 16, 16)
        report = run([a.union(b)], {3: a, 4: b})
        self.assertEqual(report['state'], 'blocked')
        self.assertFalse(report['steps'])
        self.assertEqual(report['blockers'][0]['checks'][0]['reason'], 'no_shared_edge_to_primary')

    def test_bent_seam_blocks_mixed_room_group_without_guessing_ownership(self):
        core = box(0, 0, 24, 24)
        a = Polygon([(0,0), (8,0), (12,12), (8,24), (0,24)])
        c = box(28, 0, 44, 8)
        report = run([a, core.difference(a), c], {3: core, 4: box(28, 0, 36, 8), 5: box(36, 0, 44, 8)})
        self.assertEqual(report['state'], 'partial')
        self.assertEqual([step['outputs_rooms'] for step in report['steps']], [[[3]]])
        self.assertEqual(report['blockers'][0]['rooms'], [1,2])
        self.assertEqual(report['blockers'][0]['checks'][0]['reason'], 'no_straight_transition')

    def test_unsegmented_floor_is_not_made_into_a_fragment_or_mapped(self):
        a, b = box(0, 0, 24, 8), box(0, 12, 24, 24)
        report = run([a,b], {3:box(0, 0, 12, 8), 4:box(12, 0, 20, 8), 8:b})
        self.assertEqual(report['state'], 'partial')
        self.assertEqual(report['steps'][0]['inputs'], ['N3', 'N4'])
        self.assertEqual(report['final'], [{'room': 2, 'ref': 'N8', 'primary': 'N8'}])
        self.assertEqual(report['blockers'][0]['checks'][0]['reason'], 'unsegmented')
        self.assertEqual(report['blockers'][0]['px2'], 32)

    def test_grid_only_rounding_is_explicitly_conditional(self):
        a, b = box(0, 0, 8.016, 24), box(8.016, 0, 24, 24)
        report = run([a,b], {6:box(0, 0, 24, 24)})
        self.assertEqual(report['state'], 'planned', report)
        self.assertTrue(report['steps'][0]['grid_only'])
        self.assertEqual([p[0] for p in report['steps'][0]['endpoints_mm']], [1600]*2)

    def test_grid_rounding_tie_blocks_split(self):
        report = run([box(0, 0, 10, 24), box(10, 0, 24, 24)], {6:box(0, 0, 24, 24)})
        self.assertEqual(report['state'], 'blocked')
        self.assertEqual(report['blockers'][0]['checks'][0]['reason'], 'grid_tie')

    def test_multi_span_and_detached_pieces_have_explicit_assumptions(self):
        core = unary_union([box(0,0,40,8), box(0,0,8,24), box(16,0,24,24), box(32,0,40,24)])
        side = core.intersection(box(0,0,40,16)).union(box(16,16,24,16.000008))
        island = box(44,12,48,20)
        report = run([side, core.difference(side).union(island)], {6: core.union(island)})
        self.assertEqual(report['state'], 'planned', report)
        self.assertTrue(report['steps'][0]['grid_only'])
        self.assertEqual(report['steps'][0]['detached_pieces'], 1)
        self.assertCountEqual(report['steps'][0]['cut_piece_counts'], [1,3])

    def test_detached_piece_with_independent_target_is_not_assigned_by_proximity(self):
        a, b, c = box(0,0,8,8), box(8,0,16,8), box(0,12,8,16)
        report = run([a,b,c], {6:a.union(b).union(c)})
        self.assertEqual(report['state'], 'blocked', report)
        self.assertEqual(report['blockers'][0]['checks'][0]['reason'], 'detached_owner_unresolved')

    def test_blocked_calculation_never_uses_cached_or_incomplete_target(self):
        a = box(0, 0, 8, 8)
        fp = footprint(a)
        reference = {'state':'ready','rooms':[{'polygons':layout.shape_rings(a)}],
                     **{k:{'polygons':[]} for k in ('gaps','overlaps','outside')}}
        args = (fp, 1, {3:a}, reference)
        self.assertEqual(planner.sequence_preview(*args, fresh=False)['state'], 'needs_fresh_map')
        self.assertEqual(planner.sequence_preview(fp, None, {}, reference, fresh=True)['state'], 'map_index_unverified')
        self.assertEqual(planner.sequence_preview(*args, fresh=True)['state'], 'matches')
        fp.unresolved = 1
        self.assertEqual(planner.sequence_preview(*args, fresh=True)['state'], 'unclassified_floor')
        fp.unresolved = 0
        reference['outside']['polygons'] = layout.shape_rings(a)
        self.assertEqual(planner.sequence_preview(*args, fresh=True)['state'], 'target_coverage')
        reference['state'] = 'frame_not_verified'
        self.assertEqual(planner.sequence_preview(*args, fresh=True)['state'], 'frame_not_verified')

    def test_bound_reached_retains_explicit_blocker(self):
        with patch.object(planner, '_MAX_TRIALS', 0):
            report = run([box(0, 0, 8, 8), box(8, 0, 24, 8)], {6:box(0, 0, 24, 8)})
        self.assertEqual(report['state'], 'blocked')
        self.assertTrue(report['limited'])
        self.assertEqual(report['blockers'][0]['checks'][0]['reason'], 'search_limit')

"""Read-only divide-first planning on synthetic V1 geometry (no HA or robot)."""
from importlib import import_module
import json
from types import SimpleNamespace as S
import unittest
from unittest.mock import patch

from shapely.geometry import LineString, Polygon, box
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
        self.assertEqual([s['inputs'] for s in steps[:3]], [['N5'], ['N6'], ['N4']])
        self.assertEqual([s['outputs_rooms'] for s in steps[3:]], [[[2]], [[4]]])
        self.assertEqual([s['affected_floor_cells'] for s in steps[:3]], [2, 2, 6])
        hallway_fragment = next(p for p, rooms in zip(steps[2]['outputs'], steps[2]['outputs_rooms']) if rooms == [2])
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

    def test_lookahead_avoids_stranding_disconnected_mixed_children(self):
        a = box(0,0,20,4)
        b = box(0,4,8,12).union(box(12,4,20,12))
        c = box(0,12,8,24).union(box(12,12,20,24))
        native = {5: unary_union([a,b,c])}
        with patch.object(planner, '_MAX_ALTERNATIVES', 0):
            with patch.object(planner, '_MAX_LOOKAHEAD_TRIALS', 0):
                limited = run([a,b,c], native)
            report = run([a,b,c], native)
        self.assertEqual(limited['state'], 'partial')
        self.assertTrue(limited['limited'])
        self.assertEqual(limited['steps'][0]['affected_floor_cells'], 5)
        self.assertFalse(limited['steps'][0]['lookahead_reordered'])
        self.assertEqual(limited['blockers'][0]['checks'][0]['reason'], 'detached_owner_unresolved')
        self.assertEqual(report['state'], 'planned')
        first, second = report['steps']
        self.assertTrue(first['lookahead_reordered'])
        self.assertCountEqual(first['outputs_rooms'], [[1,2], [3]])
        self.assertEqual((first['affected_floor_cells'], second['affected_floor_cells']), (12, 5))
        self.assertIn(second['inputs'][0], first['outputs'])

    def test_carry_mixed_detached_piece_only_when_all_owners_stay_together(self):
        a,b,c = box(0,0,8,8), box(8,0,16,8), box(16,0,24,8)
        left,right = box(8,12,16,16), box(16,12,24,16)
        report = run([a,b.union(left),c.union(right)], {6:unary_union([a,b,c,left,right])})
        first, second = report['steps']
        self.assertCountEqual(first['outputs_rooms'], [[1], [2,3]])
        self.assertFalse(first['grid_only'])
        self.assertEqual(first['detached_pieces'], 1)
        self.assertEqual(second['checked_components'], 2)
        self.assertEqual(report['state'], 'planned')

    def test_room_first_cut_isolates_missing_room_and_links_remaining_owners(self):
        hall, living, entry = box(0,0,8,8), box(8,0,24,8), box(24,0,40,8)
        bath, branch = box(0,16,12,20), box(12,16,20,20)
        targets = [bath, hall.union(branch), living, entry]
        report = run(targets, {5: unary_union(targets)})
        self.assertEqual(report['state'], 'planned')
        first = report['steps'][0]
        self.assertEqual(first['focus_room'], 1)
        self.assertCountEqual(first['outputs_rooms'], [[1], [2,3,4]])
        self.assertEqual(first['detached_pieces'], 1)
        self.assertEqual(first['affected_floor_cells'], 3)
        self.assertFalse(first['grid_only'])
        self.assertEqual(len(report['final']), 4)

    def test_room_first_cut_does_not_guess_where_to_put_unlinked_floor(self):
        hall, living, entry = box(0,0,8,8), box(8,0,24,8), box(24,0,40,8)
        bath, branch = box(0,16,12,20), box(12,16,20,20)
        unlinked = box(24,16,32,20)
        targets = [bath, hall.union(branch), living, entry, unlinked]
        report = run(targets, {5: unary_union(targets)})
        self.assertEqual(report['state'], 'blocked')
        trial = next(row for row in report['blockers'][0]['rejections']['samples'] if row.get('alternative')=='focus')
        self.assertEqual(trial['focus_room'], 1)
        self.assertEqual(trial['conditional_detached']['pieces'][0]['room'], 5)
        self.assertEqual([b['state'] for b in trial['conditional_detached']['outcomes']],
                         ['no_path_found', 'no_path_found'])

    def test_room_first_branches_preserve_a_detached_patch_without_promoting_steps(self):
        hall, living, entry = box(0,0,8,8), box(8,0,24,8), box(24,0,40,8)
        bath, branch = box(0,16,12,20), box(12,16,20,20)
        orphan = box(24,16,32,20)
        targets = [bath, hall.union(branch), living.union(orphan), entry]
        native = {5: unary_union(targets)}
        report = run(targets, native)
        self.assertEqual(report['state'], 'blocked')
        self.assertEqual(report['steps'], [])
        self.assertEqual(report['final'], [])
        first = report['blockers'][0]['rejections']['samples'][0]
        self.assertEqual(first['focus_room'], 1)
        review = first['conditional_detached']
        piece, = review['pieces']
        self.assertEqual((piece['room'], piece['cells']), (3, 2))
        self.assertTrue(layout.shape_of({'polygons':piece['polygons']}, (160,160))[0].equals(orphan))
        branches = {tuple(review['outputs_rooms'][int(not b['components_by_output'][0])]): b
                    for b in review['outcomes']}
        self.assertEqual(branches[1,]['state'], 'no_path_found')
        self.assertEqual(branches[1,]['reason'], 'no_divider_within_component')
        self.assertEqual(branches[1,]['blocked_rooms'], [1, 3])
        self.assertEqual(branches[2, 3, 4]['state'], 'path_found')
        self.assertEqual(len(branches[2, 3, 4]['divides']), 2)
        self.assertTrue(all('inputs' not in d for d in branches[2, 3, 4]['divides']))
        json.dumps(report)
        self.assertEqual(report, run(targets, native))
        with patch.object(planner, '_MAX_CONDITIONAL_CASES', 0):
            capped = run(targets, native)
        sample = capped['blockers'][0]['rejections']['samples'][0]
        review = sample['conditional_detached']
        self.assertTrue(review['scope_limit'])
        self.assertEqual((review['outcomes'], review['total_placements'], review['not_evaluated']), ([], '2', '2'))
        self.assertEqual((capped['steps'], capped['final']), (report['steps'], report['final']))
        with patch.object(planner, '_MAX_CONDITIONAL_CUTS', 0):
            capped = run(targets, native)
        branches = capped['blockers'][0]['rejections']['samples'][0]['conditional_detached']['outcomes']
        self.assertEqual([b['state'] for b in branches], ['limited', 'limited'])
        self.assertTrue(all('followup' not in b for b in branches))
        self.assertEqual((capped['steps'], capped['final']), ([], []))

    def test_room_first_reviews_all_four_placements_for_two_same_room_islands(self):
        hall, living, entry = box(0,0,8,8), box(8,0,24,8), box(24,0,40,8)
        bath, branch = box(0,16,12,20), box(12,16,20,20)
        # Synthetic outlines matching the two reported floor-cell counts, not a device map.
        islands = [box(0,28,148,36), box(0,44,136,52)]
        targets = [bath, hall.union(branch), unary_union([living, *islands]), entry]
        report = run(targets, {5: unary_union(targets)})
        self.assertEqual((report['state'], report['steps'], report['final']), ('blocked', [], []))
        review = report['blockers'][0]['rejections']['samples'][0]['conditional_detached']
        self.assertEqual([(p['room'], p['cells'], p['px2']) for p in review['pieces']],
                         [(3, 74, 1184), (3, 68, 1088)])
        for p, outline in zip(review['pieces'], islands, strict=True):
            self.assertTrue(layout.shape_of({'polygons':p['polygons']}, (160,160))[0].equals(outline))
        first, second = (p['number'] for p in review['pieces'])
        self.assertEqual((review['total_placements'], review['not_evaluated']), ('4', '0'))
        self.assertEqual([p['components_by_output'] for p in review['outcomes']],
                         [[[first, second], []], [[first], [second]], [[second], [first]], [[], [first, second]]])
        self.assertEqual(sum(p['state']=='path_found' for p in review['outcomes']), 1)
        self.assertEqual(report, run(targets, {5: unary_union(targets)}))

    def test_room_first_keeps_inventory_beyond_the_placement_cap(self):
        hall, living, entry = box(0,0,8,8), box(8,0,24,8), box(24,0,40,8)
        bath, branch = box(0,16,12,20), box(12,16,20,20)
        islands = [box(x,28,x+4,32) for x in (0,8,16,24)]
        targets = [bath, hall.union(branch), unary_union([living, *islands]), entry]
        report = run(targets, {5: unary_union(targets)})
        review = report['blockers'][0]['rejections']['samples'][0]['conditional_detached']
        self.assertEqual(len(review['pieces']), 4)
        self.assertEqual((review['total_placements'], review['not_evaluated']), ('16', '12'))
        self.assertEqual([p['placement'] for p in review['outcomes']], ['1', '2', '15', '16'])
        numbers = [p['number'] for p in review['pieces']]
        self.assertTrue(all(sorted(sum(case['components_by_output'], []))==numbers for case in review['outcomes']))
        self.assertEqual((report['steps'], report['final']), ([], []))
        with patch.object(planner, 'MAX_POINTS', 0):
            report = run(targets, {5: unary_union(targets)})
        sample = report['blockers'][0]['rejections']['samples'][0]
        self.assertTrue(sample['geometry_omitted'])
        self.assertEqual([p['polygons'] for p in sample['conditional_detached']['pieces']], [[], [], [], []])

    def test_followup_evidence_matches_floor_across_placement_specific_component_numbers(self):
        core = unary_union([box(0,0,32,8), box(0,8,8,24), box(24,8,32,24)])
        base = core.intersection(box(0,0,32,16))
        entry = box(24,0,32,8)
        other, big, small = box(12,12,20,20), box(0,48,148,56), box(4,60,8,64)
        targets = [base.difference(entry), core.difference(base), entry, other, big, small]
        fp = footprint(*targets)

        def lookup(shape):
            return {k: g for k, target in enumerate(targets) if (g := planner._intersect(target, shape)).area > 0}

        inventory = [(4,big,4,74), (5,small,5,1)]
        cases = planner._review_detached_outputs([lookup(core),lookup(other)], inventory, False, lookup, fp.shape, fp.frame)
        self.assertEqual([case['state'] for case in cases['outcomes']], ['no_path_found']*4)
        self.assertTrue(all(case['divides']==[] for case in cases['outcomes']))
        raw = dict(reason='detached_owner_unresolved', component=3, rooms=[1,2],
                   conditional_detached=cases, detached_inventory=inventory)

        def evidence(points):
            sample, = planner.rejection_samples([raw], 1, {'samples':1, 'points':points})['samples']
            json.dumps(sample)
            return [case['followup'] for case in sample['conditional_detached']['outcomes']]

        checks = evidence(9600)
        self.assertEqual([check['component'] for check in checks], [2,2,1,1])
        self.assertEqual(len({check['component_key'] for check in checks}), 1)
        for check in checks:
            self.assertEqual((check['initial_output'], check['prior_divides'], check['reason'], check['stage']),
                             (1, 0, 'crosses_area', 'published'))
            self.assertEqual(check['stroke'], [{'x':0,'y':16}, {'x':8,'y':16}])
            floor_on_map = layout.shape_of({'polygons':check['component_polygons']}, (160,160))[0]
            self.assertTrue(floor_on_map.equals(core))
            self.assertEqual(check['ownership']['status'], 'split_rooms')
            patches = check['ownership']['patches']
            self.assertEqual([(p['room'],p['side'],p['px2']) for p in patches], [(2,1,64),(2,2,64)])
            self.assertTrue(all(p['polygons'] for p in patches))
        for limited, full in zip(evidence(0), checks, strict=True):
            self.assertTrue(limited['geometry_omitted'])
            self.assertEqual(limited['component_polygons'], [])
            self.assertEqual(limited['stroke'], full['stroke'])
            self.assertEqual(limited['component_key'], full['component_key'])
            self.assertEqual([p['polygons'] for p in limited['ownership']['patches']], [[], []])

    def test_unverified_mixed_piece_blocks_all_placements_but_keeps_inventory(self):
        hall, living, entry = box(0,0,8,8), box(8,0,24,8), box(24,0,40,8)
        bath, branch = box(0,16,12,20), box(12,16,20,20)
        first, second = box(0,28,148,36), box(0,44,136,52)
        mixed_a, mixed_b = box(60,60,64,64), box(64,60,68,64)
        targets = [bath, hall.union(branch), unary_union([living, first, second, mixed_a]), entry.union(mixed_b)]
        report = run(targets, {5: unary_union(targets)})
        sample = report['blockers'][0]['rejections']['samples'][0]
        review = sample['conditional_detached']
        self.assertEqual([p['cells'] for p in review['pieces']], [74, 68])
        self.assertEqual(sample['detached']['status'], 'mixed_target_rooms')
        self.assertEqual(review['blocked_components'], [sample['detached']['number']])
        self.assertEqual((review['outcomes'], review['not_evaluated']), ([], '4'))
        self.assertEqual((report['steps'], report['final']), ([], []))

    def test_joined_cut_uses_a_grid_checked_stroke_through_both_components(self):
        large, small = box(0,0,24,12), box(0,20,32,28)
        # The straight-seam component provides an axis. On the other
        # component the saved divider bends between grid centres.
        crooked_dining = Polygon([(0,0),(20,0),(20.5,6),(20,12),(0,12)])
        dining = crooked_dining.union(box(0,20,20,28))
        kitchen = large.union(small).difference(dining)
        # This fixture from a 4-pixel grid puts three Kitchen cells opposite
        # the bent seam; none may be dropped to fit the straight candidate.
        with patch.object(planner, '_MAX_ALTERNATIVES', 0):
            previous = run([dining,kitchen], {6: large.union(small)})
        self.assertEqual(previous['state'], 'blocked')
        report = run([dining,kitchen], {6: large.union(small)})
        trial, = report['steps']
        self.assertEqual(report['state'], 'planned')
        self.assertEqual(trial['checked_components'], 2)
        self.assertEqual(trial['cut_piece_counts'], [2,2])
        self.assertEqual(trial['affected_floor_cells'], 9)
        self.assertTrue(trial['grid_only'])

    def test_joined_stroke_stays_blocked_when_it_crosses_another_segment(self):
        d,k = box(0,0,20,12),box(20,0,32,12)
        di,ki = box(0,20,20,28),box(20,20,24,28)
        other = box(16,12,24,20)
        report = run([d.union(di),k.union(ki),other], {6:unary_union([d,k,di,ki]),8:other})
        self.assertEqual(report['state'], 'blocked')
        samples = report['blockers'][0]['rejections']['samples']
        marks = next(row['detached']['cell_marks'] for row in samples if row.get('detached',{}).get('number') == 2)
        self.assertEqual(marks, {'mark_count':2,'cell_size':4,'marks':[
            {'x':20,'y':20,'kind':'minority','room':2}, {'x':20,'y':24,'kind':'minority','room':2}]})
        joined = next(row for row in samples if row.get('alternative')=='joined')
        self.assertEqual(joined['reason'], 'joined_crosses_outside_segment')
        self.assertTrue(joined['crossings'])

    def test_joined_stroke_does_not_accept_conflicting_room_sides(self):
        a,b = box(0,0,12,8),box(12,0,24,8)
        left, right = box(0,16,12,24),box(12,16,24,24)
        report = run([a.union(right),b.union(left)], {6:unary_union([a,b,left,right])})
        self.assertEqual(report['state'], 'blocked')
        reasons = {row['reason'] for row in report['blockers'][0]['checks']}
        self.assertIn('joined_sides_conflict', reasons)

    def test_small_overlap_without_competing_centres_is_conditional_not_resolution(self):
        a,b = box(0,0,8,8), box(8,0,24,8)
        detached, sliver = box(0,12,8,16), box(0,12,1,16)
        other = box(0,8,8,12)
        targets = [a.union(other).union(detached.difference(sliver)), b.union(sliver)]
        report = run(targets, {6:unary_union([a,b,detached]), 7:other})
        trial, = report['steps']
        self.assertEqual(report['state'], 'partial')
        self.assertTrue(trial['grid_only'])
        self.assertEqual(trial['affected_floor_cells'], 6)  # 4+2 vs. 8; includes detached floor
        self.assertEqual(trial['grid_detached'], [{'component':2, 'room':1, 'cells':2, 'other_px2':4}])
        self.assertFalse(report['final'])
        self.assertEqual([row['checks'][0]['reason'] for row in report['blockers']],
                         ['detached_grid_outline_mismatch']*2)

    def test_competing_or_boundary_centres_keep_detached_piece_blocked(self):
        a,b = box(0,0,8,8), box(8,0,24,8)
        detached = box(0,12,8,16)
        for width, counts, ties in ((2, [1,0], 1), (4, [1,1], 0)):
            with self.subTest(width=width):
                sliver = box(0,12,width,16)
                report = run([a.union(detached.difference(sliver)),b.union(sliver)],
                             {6:unary_union([a,b,detached])})
                self.assertEqual(report['state'], 'blocked')
                sample = report['blockers'][0]['rejections']['samples'][0]['detached']
                self.assertEqual(sample['cell_centres'], {'total': 2, 'ambiguous': ties,
                    'rooms': [{'room': k+1, 'count': n} for k,n in enumerate(counts)]})

    def test_largest_detached_overlap_absent_from_outputs_never_uses_majority(self):
        a,b = box(0,0,12,8), box(12,0,24,8)
        detached, minor = box(0,12,8,16), box(0,12,1,16)
        report = run([a.union(minor),b,detached.difference(minor)], {5:unary_union([a,b,detached])})
        self.assertEqual(report['state'], 'blocked')
        piece = report['blockers'][0]['rejections']['samples'][0]['detached']
        self.assertEqual(piece['largest_overlap_absent_room'], 3)
        self.assertEqual(piece['cell_centres'], {'total': 2, 'ambiguous': 0,
            'rooms': [{'room':1, 'count':0}, {'room':3, 'count':2}]})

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
        sample, = report['blockers'][0]['rejections']['samples']
        self.assertEqual(sample['rooms'], [1, 2])
        self.assertNotIn('stroke', sample)
        self.assertTrue(layout.shape_of({'polygons': sample['component_polygons']}, (160, 160))[0].equals(core))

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

    def test_nearby_encodings_recover_rounded_grid_tie_without_promoting_a_step(self):
        seam = 9.984  # nearest mm lands on x=10, a column of native cell centres
        targets = [box(0,0,seam,24), box(seam,0,24,24)]
        native = {5:unary_union(targets)}
        report = run(targets, native)
        trial, = report['blockers'][0]['rejections']['samples']
        self.assertEqual(trial['reason'], 'rounding_moves_boundary')
        original = trial['grid_evidence']['rounded']
        self.assertEqual((original['status'], original['changed'], original['ambiguous'], original['partial']),
                         ('ambiguous',0,6,0))
        self.assertEqual(original['examples']['ambiguous'], {'row':1,'column':3})
        audit = trial['rounding_review']
        self.assertEqual((audit['available_pairs'], audit['max_pairs'], len(audit['trials'])), (80,12,12))
        pairs = [entry['endpoints_mm'] for entry in audit['trials']]
        self.assertEqual(len(set(pairs)), len(pairs))
        for pair in pairs:
            self.assertTrue(all(abs(v-o)<=1 for point, orig in zip(pair,audit['original_endpoints_mm'],strict=True)
                                for v,o in zip(point,orig,strict=True)))
        matches = [r for r in audit['trials'] if r['state']=='segment_match']
        self.assertTrue(matches)
        for r in matches:
            self.assertTrue(r['grid_only'])
            self.assertEqual(r['component_match'], 'grid_only')
            self.assertEqual(r['continuation']['state'], 'path_found')
            self.assertEqual(r['continuation']['divide_count'], 0)
        self.assertEqual((report['state'], report['steps'], report['final']), ('blocked',[],[]))
        with patch.object(planner, '_MAX_ROUNDING_REVIEWS', 0):
            baseline = run(targets, native)
        trial.pop('rounding_review')
        self.assertEqual(report, baseline)
        json.dumps(audit)

    def test_nearby_review_keeps_connected_matches_blocked_by_unlinked_floor(self):
        targets = [box(0,0,9.984,24), box(9.984,0,24,24), box(0,32,8,40)]
        native = {5:unary_union(targets)}
        report = run(targets, native)
        review = report['blockers'][0]['rejections']['samples'][0]['rounding_review']
        local_matches = [r for r in review['trials'] if r.get('component_match')]
        self.assertTrue(local_matches)
        self.assertTrue(all(r['state']=='rejected' and r['reason']=='detached_owner_unresolved'
                            and r['blocking_component']==2 and 'continuation' not in r for r in local_matches))
        with patch.object(planner, '_MAX_ROUNDING_GRID', 0):
            capped = run(targets, native)
        review = capped['blockers'][0]['rejections']['samples'][0]['rounding_review']
        self.assertTrue(review['limited'])
        self.assertEqual([r['state'] for r in review['trials']], ['limited'])
        self.assertEqual((capped['state'],capped['steps'],capped['final']), ('blocked',[],[]))

    def test_nearby_room_first_match_can_have_a_separate_modeled_followon(self):
        seam = 9.984
        a,b = box(0,0,seam,24),box(seam,0,24,24)
        linked, last = box(16,32,24,40),box(24,32,32,40)
        targets = [a,b.union(linked),last]
        fp = footprint(*targets)

        def lookup(shape):
            return {i:g for i,t in enumerate(targets) if (g:=planner._intersect(shape,t)).area>0}

        fragment = planner._Fragment(fp.shape,lookup(fp.shape))
        sample = {'component':1,'stroke':LineString([(seam,0),(seam,24)]),'rooms':[1,2]}
        review = planner._rounding_review(fragment,sample,lookup,fp.shape,fp.frame)
        matches = [r for r in review['trials'] if r['state']=='segment_match']
        self.assertTrue(matches)
        for r in matches:
            self.assertEqual(r['focus_room'], 1)
            self.assertCountEqual(r['outputs_rooms'], [[1],[2,3]])
            self.assertEqual((r['continuation']['state'],r['continuation']['divide_count']), ('path_found',1))
        with patch.object(planner, '_MAX_CONDITIONAL_FOLLOWUPS', 0):
            review = planner._rounding_review(fragment,sample,lookup,fp.shape,fp.frame)
        matches = [r for r in review['trials'] if r['state']=='segment_match']
        self.assertTrue(matches and all(r['continuation']['state']=='limited' for r in matches))

    def test_nearby_stroke_still_cannot_cross_a_different_native_segment(self):
        a,b = box(0,0,9.984,24),box(9.984,0,24,24)
        outside = box(9.88,24,9.96,28)
        report = run([a,b,outside], {5:a.union(b), 6:outside})
        review = report['blockers'][0]['rejections']['samples'][0]['rounding_review']
        self.assertTrue(any(r['reason']=='stroke_crosses_outside_segment' and r['state']=='rejected'
                            for r in review['trials'] if r.get('reason')), review)
        self.assertEqual(report['steps'], [])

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
        trial, = report['blockers'][0]['rejections']['samples']
        self.assertEqual(trial['detached']['status'], 'target_absent_from_outputs')
        self.assertEqual(trial['detached']['rooms'], [{'room': 3, 'px2': 32}])
        self.assertTrue(layout.shape_of({'polygons': trial['detached']['polygons']}, (160, 160))[0].equals(c))
        self.assertCountEqual(trial['detached']['outputs_rooms'], [[1], [2]])

    def test_detached_piece_mixed_target_rooms_is_not_reported_as_a_missing_output(self):
        a, b = box(0,0,8,8), box(8,0,16,8)
        c, d = box(0,12,4,16), box(4,12,8,16)
        report = run([a,b,c,d], {5: unary_union([a,b,c,d])})
        self.assertEqual(report['state'], 'blocked')
        self.assertFalse(report['steps'])
        rows = report['blockers'][0]['rejections']['samples']
        self.assertEqual(len(rows), 2)
        trial = rows[0]
        self.assertEqual(trial['stroke'], [{'x': 8, 'y': 0}, {'x': 8, 'y': 8}])
        self.assertEqual(trial['detached']['status'], 'mixed_target_rooms')
        self.assertEqual(trial['detached']['rooms'], [{'room': 3, 'px2': 16}, {'room': 4, 'px2': 16}])
        self.assertEqual(trial['detached']['px2'], 32)

    def test_detached_report_shows_a_changed_rounded_stroke(self):
        targets = [box(0,0,8.016,8), box(8.016,0,24,8), box(0,12,8,16)]
        report = run(targets, {6: unary_union(targets)})
        trial, = report['blockers'][0]['rejections']['samples']
        self.assertEqual(trial['stage'], 'rounded')
        self.assertAlmostEqual(trial['stroke'][0]['x'], 8.016)
        self.assertAlmostEqual(trial['rounded'][0]['x'], 8)

    def test_rejected_trials_map_wrong_floor_and_crossings_beyond_segment(self):
        core = unary_union([box(0,0,32,8), box(0,8,8,24), box(24,8,32,24)])
        a = core.intersection(box(0,0,32,16))
        b, c = core.difference(a), box(12,12,20,20)
        report = run([a,b,c], {5:core, 6:c})
        rows = report['blockers'][0]['rejections']['samples']
        self.assertEqual([row['reason'] for row in rows], ['crosses_area']*2+['stroke_crosses_outside_segment'])
        for row in rows[:2]:
            self.assertEqual(row['stage'], 'published')
            self.assertEqual(row['ownership']['status'], 'wrong_side')
            patch_row, = row['ownership']['patches']
            self.assertEqual((patch_row['room'], patch_row['px2']), (2, 64))
            self.assertTrue(patch_row['polygons'])
        crossing, = rows[-1]['crossings']
        self.assertEqual(crossing, [{'x':12,'y':16}, {'x':20,'y':16}])
        self.assertEqual(json.loads(json.dumps(report))['state'], 'blocked')
        # When the same bridging stroke hits a disconnected part of N5, mark
        # it as a detached crossing, not another native segment's floor.
        trial = run([a,b,c], {5:core.union(c)})['blockers'][0]['rejections']['samples'][-1]
        self.assertEqual(trial['reason'], 'stroke_touches_detached')
        self.assertEqual(trial['detached']['status'], 'stroke_crosses_piece')
        self.assertEqual(trial['crossings'], [crossing])

    def test_rejected_multi_room_stroke_exposes_straddling_floor_without_an_owner_guess(self):
        core = unary_union([box(0,0,32,8), box(0,8,8,24), box(24,8,32,24)])
        base = core.intersection(box(0,0,32,16))
        c = box(24,0,32,8)
        other = box(12,12,20,20)
        report = run([base.difference(c), core.difference(base), c, other], {5:core, 6:other})
        diagnostic = report['blockers'][0]['rejections']['samples'][0]['ownership']
        self.assertEqual(diagnostic['status'], 'split_rooms')
        self.assertEqual([(p['room'], p['side'], p['px2']) for p in diagnostic['patches']], [(2,1,64),(2,2,64)])
        self.assertTrue(all(p['polygons'] for p in diagnostic['patches']))

    def test_diagnostic_bounds_do_not_spend_search_budget_or_change_decisions(self):
        targets = [box(0,0,8,8), box(8,0,16,8), box(0,12,4,16), box(4,12,8,16)]
        native = {5: unary_union(targets)}
        full = run(targets, native)
        with patch.object(planner, 'MAX_SAMPLES_PER_BLOCKER', 1), patch.object(planner, 'MAX_POINTS', 0):
            limited = run(targets, native)
        self.assertEqual(limited['blockers'][0]['rejections']['omitted'], 1)
        trial, = limited['blockers'][0]['rejections']['samples']
        self.assertTrue(trial['stroke'])
        self.assertTrue(trial['geometry_omitted'])
        self.assertEqual(trial['detached']['polygons'], [])
        with patch.object(planner, 'MAX_SAMPLES', 0):
            capped = run(targets, native)
        self.assertEqual(capped['blockers'][0]['rejections'], {'samples': [], 'omitted': 2})
        for report in (full, limited, capped):
            report['blockers'][0].pop('rejections')
        self.assertEqual(limited, full)
        self.assertEqual(capped, full)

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

"""Fixture-only checks for the prospective room coverage engine."""
import importlib.util
from pathlib import Path
import sys
import unittest

try:
    from shapely.geometry import MultiPolygon, Polygon, box
except ModuleNotFoundError as exc:
    if exc.name != "shapely":
        raise
    raise unittest.SkipTest("Optional development coverage tests need Shapely") from exc

spec = importlib.util.spec_from_file_location(
    "room_coverage", Path(__file__).resolve().parents[1] / "custom_components/vacuum_manager/room_coverage.py")
coverage = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = coverage
spec.loader.exec_module(coverage)
Region = coverage.Region


def room(key, bounds, area=None):
    return Region(key, area or key, box(*bounds))


class RoomCoverageTests(unittest.TestCase):
    def test_exact_cover_shared_edges_and_corners(self):
        footprint = box(0, 0, 20, 20)
        regions = [room(str(i), (x, y, x + 10, y + 10))
                   for i, (x, y) in enumerate([(0, 0), (0, 10), (10, 0), (10, 10)])]
        checked = coverage.analyze(footprint, regions)
        self.assertTrue(checked.can_publish)
        coverage.require_complete(checked)

    def test_bent_adjacent_boundaries_remain_unchanged(self):
        footprint = box(0, 0, 22, 19)
        a = Polygon([(0, 0), (10, 0), (8.142597, 7.002357), (14.083335, 12.009834), (12, 19), (0, 19)])
        b = Polygon([(10, 0), (22, 0), (22, 19), (12, 19), (14.083335, 12.009834), (8.142597, 7.002357)])
        checked = coverage.analyze(footprint, [Region('a', 'a', a), Region('b', 'b', b)])
        self.assertTrue(checked.can_publish)
        self.assertTrue(all(checked.regions[i].shape.equals(shape) for i, shape in enumerate([a, b])))

    def test_exact_clip_with_holes_and_disconnected_parts(self):
        inside = box(0, 0, 20, 10).difference(box(7, 3, 9, 7))
        footprint = MultiPolygon([inside, box(23, 0, 26, 10)])
        checked = coverage.analyze(footprint, [room('one', (-10, -10, 30, 20))])
        self.assertTrue(checked.can_publish)
        self.assertTrue(checked.regions[0].shape.equals(footprint))

    def test_void_without_exclusions_and_unused_choice(self):
        footprint = box(0, 0, 10, 10).difference(box(4, 4, 6, 6))
        rooms = [room('a', (0, 0, 7, 10)), Region('outline', None, box(8, 0, 9, 5))]
        checked = coverage.analyze(footprint, rooms)
        [issue] = checked.issues
        self.assertEqual(issue.kind, 'void')
        self.assertEqual(issue.owners, ('outline',))
        self.assertTrue(issue.shape.equals(box(7, 0, 10, 10)))
        with self.assertRaisesRegex(ValueError, '1 void'):
            coverage.require_complete(checked)
        result = coverage.assign_issue(footprint, rooms, issue.id, ['a', 'new'],
                                       target_area='new', new_region_id='new-id')
        coverage.require_complete(result)
        self.assertEqual([r.id for r in result.regions], ['a', 'new-id'])
        self.assertTrue(result.regions[1].shape.equals(issue.shape))

    def test_overlap_suggestions_and_only_patch_changes(self):
        footprint = box(0, 0, 30, 10)
        rooms = [room('a', (0, 0, 12, 10)), room('b', (8, 0, 20, 10)), room('c', (20, 0, 30, 10))]
        checked = coverage.analyze(footprint, rooms)
        [issue] = checked.issues
        self.assertEqual((issue.kind, issue.owners), ('overlap', ('a', 'b')))
        self.assertTrue(issue.shape.equals(box(8, 0, 12, 10)))
        choices = ['a', 'b', 'c', 'unused']
        options = coverage.resolution_options(checked, issue.id, choices)
        self.assertEqual(options.suggested_regions, ('a', 'b'))
        self.assertEqual(options.unused_area_ids, ('unused',))
        with self.assertRaisesRegex(ValueError, 'suggested'):
            coverage.assign_issue(footprint, rooms, issue.id, choices, target_region='c')
        result = coverage.assign_issue(footprint, rooms, issue.id, choices, target_region='a')
        coverage.require_complete(result)
        self.assertTrue(result.regions[0].shape.equals(rooms[0].shape))
        self.assertTrue(result.regions[1].shape.equals(box(12, 0, 20, 10)))
        self.assertTrue(result.regions[2].shape.equals(rooms[2].shape))
        with self.assertRaisesRegex(ValueError, 'changed'):
            coverage.assign_issue(footprint, result.regions, issue.id, choices, target_region='a')
        result = coverage.assign_issue(footprint, rooms, issue.id, choices,
                                       target_area='unused', new_region_id='room-four')
        coverage.require_complete(result)
        self.assertTrue(result.regions[0].shape.equals(box(0, 0, 8, 10)))
        self.assertTrue(result.regions[1].shape.equals(box(12, 0, 20, 10)))
        self.assertTrue(result.regions[-1].shape.equals(issue.shape))

    def test_already_assigned_area_is_not_offered_after_outside_only_clip(self):
        footprint = box(0, 0, 20, 10)
        rooms = [room('a', (0, 0, 12, 10)), room('b', (8, 0, 20, 10)), room('c', (25, 0, 30, 10))]
        checked = coverage.analyze(footprint, rooms)
        self.assertEqual([r.id for r in checked.regions], ['a', 'b'])
        [issue] = checked.issues
        choices = coverage.resolution_options(checked, issue.id, ['a', 'b', 'c', 'unused'])
        self.assertEqual(choices.suggested_regions, ('a', 'b'))
        self.assertEqual(choices.unused_area_ids, ('unused',))

    def test_three_way_overlap_is_one_distinct_patch(self):
        footprint = box(0, 0, 30, 10)
        rooms = [room('a', (0, 0, 16, 10)), room('b', (4, 0, 22, 10)), room('c', (8, 0, 30, 10))]
        checked = coverage.analyze(footprint, rooms)
        patches = {i.owners: i.shape.bounds for i in checked.issues}
        self.assertEqual(patches, {('a', 'b'): (4, 0, 8, 10), ('a', 'b', 'c'): (8, 0, 16, 10),
                                   ('b', 'c'): (16, 0, 22, 10)})
        middle = next(i for i in checked.issues if len(i.owners) == 3)
        result = coverage.assign_issue(footprint, rooms, middle.id, ['a', 'b', 'c'], target_region='b')
        self.assertEqual(patches.keys() - {middle.owners}, {i.owners for i in result.issues})
        for region in result.regions:
            self.assertEqual(region.shape.intersection(middle.shape).area, 80 if region.id == 'b' else 0)

    def test_diagonal_residual_is_recut_without_touching_unrelated_room(self):
        footprint = box(0, 0, 40, 40).difference(box(8, 8, 16, 24))
        coordinates = [
            [(0.85971371348, 10.66309635643), (29.35014869207, 4.25387155799),
             (33.71248398780, 27.91429453005), (19.35769361034, 24.35255898080)],
            [(10.49448284269, 2.54740476189), (22.04768415652, 19.08675678625),
             (37.72017691403, 34.90934837859), (10.05191016061, 33.42458394220)],
            [(4.51845024681, 3.67501530837), (24.35895493555, 5.36255751086),
             (27.95223924994, 30.05341316542), (5.38854108127, 27.03464780754)],
        ]
        rooms = [Region(k, k, Polygon(points)) for k, points in zip('abc', coordinates)]
        before = coverage.analyze(footprint, rooms)
        patch = next(i for i in before.issues if i.kind == 'overlap')
        self.assertEqual(patch.owners, ('a', 'c'))
        edited = coverage.edit_issue(footprint, rooms, patch.id, list('abc'), target_region='a')
        repaired, after = coverage.verify_transfer(footprint, edited, patch, 'a')
        self.assertIs(next(r for r in repaired if r.id == 'b'), rooms[1])
        winner = next(r for r in after.regions if r.id == 'a')
        self.assertEqual(coverage._cut(patch.shape, winner.shape).area, 0)
        self.assertFalse(any(coverage.intersection(r.shape, patch.shape, grid_size=coverage._GRID).area
                             for r in after.regions if r.id != 'a'))
        self.assertTrue(any(i.kind == 'overlap' for i in after.issues))  # Other patches still require review.

    def test_unverified_transfer_fails_instead_of_discarding_other_room_area(self):
        floor = box(0, 0, 20, 10)
        rooms = [room('a', (0, 0, 12, 10)), room('b', (8, 0, 20, 10))]
        [issue] = coverage.analyze(floor, rooms).issues
        # A broken edit introduced an unrelated claimant. Do not rewrite it.
        invalid_candidate = [rooms[0], room('b', (12, 0, 20, 10)), room('c', (8, 0, 12, 10))]
        with self.assertRaisesRegex(ValueError, 'No draft changes'):
            coverage.verify_transfer(floor, invalid_candidate, issue, 'a')

    def test_subpixel_void_is_not_ignored(self):
        check = coverage.analyze(box(0, 0, 20, 10),
                                 [room('a', (0, 0, 10, 10)), room('b', (10.00001, 0, 20, 10))])
        [issue] = check.issues
        self.assertEqual(issue.kind, 'void')
        self.assertAlmostEqual(issue.shape.area, .0001)

    def test_void_suggests_adjacent_rooms_before_nearby_and_excludes_far(self):
        footprint = MultiPolygon([box(0, 0, 15, 10), box(17, 0, 19, 10), box(40, 0, 44, 10)])
        rooms = [room('wall', (0, 0, 10, 10)), room('near', (17, 0, 19, 10)), room('far', (40, 0, 44, 10))]
        check = coverage.analyze(footprint, rooms)
        [issue] = check.issues
        choices = ['wall', 'near', 'far', 'unused']
        options = coverage.resolution_options(check, issue.id, choices, nearby_limit=3)
        self.assertEqual(options.suggested_regions, ('wall', 'near'))
        self.assertEqual(options.unused_area_ids, ('unused',))
        fixed = coverage.assign_issue(footprint, rooms, issue.id, choices, target_region='wall')
        coverage.require_complete(fixed)

    def test_overlap_cannot_be_hidden_by_reusing_area_assignment(self):
        footprint = box(0, 0, 20, 20)
        regions = [room('a', (0, 0, 15, 20), 'area'), room('b', (5, 0, 20, 20), 'area')]
        checked = coverage.analyze(footprint, regions)
        [issue] = checked.issues
        self.assertEqual(issue.kind, 'overlap')
        self.assertEqual(issue.owners, ('a', 'b'))
        with self.assertRaisesRegex(ValueError, '1 overlap'):
            coverage.require_complete(checked)

    def test_void_assignment_preserves_nontraversable_hole(self):
        footprint = box(0, 0, 30, 10).difference(box(11, 2, 19, 8))
        regions = [room('a', (0, 0, 10, 10)), room('b', (20, 0, 30, 10))]
        [issue] = coverage.analyze(footprint, regions).issues
        self.assertEqual(len(issue.shape.interiors), 1)
        after = coverage.assign_issue(footprint, regions, issue.id, ['a', 'b'], target_region='a')
        coverage.require_complete(after)
        self.assertEqual(len(after.regions[0].shape.interiors), 1)
        self.assertTrue(after.regions[0].shape.equals(footprint.intersection(box(0, 0, 20, 10))))
        self.assertTrue(after.regions[1].shape.equals(regions[1].shape))

    def test_no_footprint_no_validation(self):
        for invalid in (None, Polygon(), Polygon([(0, 0), (1, 1), (0, 1), (1, 0)])):
            with self.assertRaisesRegex(ValueError, 'polygonal'):
                coverage.analyze(invalid, [])

    def test_empty_layout_is_all_void(self):
        footprint = box(0, 0, 10, 10)
        checked = coverage.analyze(footprint, [])
        self.assertFalse(checked.can_publish)
        [issue] = checked.issues
        self.assertEqual(issue.kind, 'void')
        self.assertTrue(issue.shape.equals(footprint))

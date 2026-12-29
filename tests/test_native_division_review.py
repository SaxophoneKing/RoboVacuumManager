"""Local choices around junctions preserve intended Areas and full floor ownership."""
from importlib import import_module
from types import SimpleNamespace as S
import unittest

from shapely import union_all
from shapely.geometry import Polygon, box

from test_roborock_coverage_adapter import adapter  # installs synthetic integration package

reviewer = import_module('vm_adapter_test.native_division_review')
room = import_module('vm_adapter_test.room_layout')


def fixture(areas):
    fp = S(shape=union_all(list(areas.values())), frame=(30, 40, 12, 10, 4), size=(48, 40), unresolved=False)
    raw = [{'id': f'r-{k}', 'area_id': k, 'polygons': room.shape_rings(shape)} for k, shape in areas.items()]
    names = {k: S(name=k.title()) for k in areas}
    return {'footprint': fp}, {'action': 'division_review', 'regions': raw, 'new_rooms': []}, names


class NativeDivisionReviewTests(unittest.TestCase):
    def test_near_three_way_junction_only_two_areas_exchange_the_highlighted_floor(self):
        hall, living, front = box(0, 0, 24, 32), box(24, 0, 48, 32), box(0, 32, 48, 40)
        patch = box(24, 24, 28, 32)
        snap, msg, names = fixture({'hallway': hall, 'living_room': living, 'front_door': front})
        native = {3: hall.union(patch), 4: living.difference(patch), 5: front}
        result = reviewer.review_divisions(snap, msg, names, {}, native)
        self.assertEqual(len(result['suggestions']), 1)
        choice = result['suggestions'][0]
        self.assertEqual((choice['from_area'], choice['to_area']), ('living_room', 'hallway'))
        self.assertTrue(room.shape_of({'polygons': choice['patch']}, (48, 40))[0].equals(patch))
        edits = {**msg, 'action': 'division_apply', 'division_choice': choice['id']}
        updated = reviewer.review_divisions(snap, edits, names, {}, native)
        self.assertTrue(updated['can_publish'])
        shapes = {r['area_id']: room.shape_of({'polygons': r['polygons']}, (48, 40))[0] for r in updated['regions']}
        self.assertTrue(shapes['front_door'].equals(front))
        self.assertTrue(shapes['hallway'].equals(hall.union(patch)))
        self.assertTrue(shapes['living_room'].equals(living.difference(patch)))
        self.assertEqual(sum(shape.area for shape in shapes.values()), snap['footprint'].shape.area)

    def test_unrelated_mid_hall_divider_is_a_merge_not_a_choice(self):
        hall, living = box(0, 0, 32, 40), box(32, 0, 48, 40)
        snap, msg, names = fixture({'hallway': hall, 'living_room': living})
        native = {1: box(0, 0, 16, 40), 3: box(16, 0, 32, 40), 4: living}
        result = reviewer.review_divisions(snap, msg, names, {}, native)
        self.assertEqual(result['suggestions'], [])
        self.assertEqual(result['boundary_plan']['status'], 'planned')
        self.assertEqual([(s['kind'], s['inputs']) for s in result['boundary_plan']['steps']], [('merge', ['1', '3'])])

    def test_subcell_outline_disagreement_does_not_replace_clean_drawn_line(self):
        floor = box(0, 0, 48, 40)
        half = Polygon([(0, 0), (20, 0), (21, 40), (0, 40)])
        snap, msg, names = fixture({'hallway': half, 'living_room': floor.difference(half)})
        result = reviewer.review_divisions(snap, msg, names, {}, {3: box(0, 0, 20, 40), 4: box(20, 0, 48, 40)})
        self.assertEqual(result['suggestions'], [])

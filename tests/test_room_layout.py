"""Offline validation of the published room model."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

spec = importlib.util.spec_from_file_location("room_layout", Path(__file__).resolve().parents[1] /
                                             "custom_components/vacuum_manager/room_layout.py")
layout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layout)


def region(area=None, pts=((0, 0), (60, 0), (60, 20), (20, 20), (20, 60), (0, 60))):
    return {"id": "region-test", "area_id": area, "points": [{"x": x, "y": y} for x, y in pts]}


class LayoutTests(unittest.TestCase):
    def test_concave_existing_area(self):
        expected = region("kitchen")
        regions, plans = layout.validate_layout([100, 100], [expected], [], {"kitchen": SimpleNamespace(name="New Kitchen Name")}, {})
        self.assertEqual(regions, [expected])
        self.assertEqual(plans, {})

    def test_only_referenced_new_areas_planned(self):
        pending = [{"id": "new-1", "name": " Dining Room ", "floor_id": "ground"},
                   {"id": "new-2", "name": "Unused", "floor_id": None}]
        _, plans = layout.validate_layout([100, 100], [region("new-1")], pending, {}, {"ground": object()})
        self.assertEqual(plans, {"new-1": {"name": "Dining Room", "floor_id": "ground"}})

    def test_bad_assignments_or_new_names_fail_before_registry_writes(self):
        with self.assertRaisesRegex(ValueError, "no longer exists"):
            layout.validate_layout([100, 100], [region("deleted_area")], [], {}, {})
        with self.assertRaisesRegex(ValueError, "duplicates"):
            layout.validate_layout([100, 100], [region()], [{"id": "new-1", "name": "Kitchen"}],
                                   {"existing": SimpleNamespace(name="kitchen")}, {})
        with self.assertRaisesRegex(ValueError, "floor"):
            layout.validate_layout([100, 100], [region("new-1")], [{"id": "new-1", "name": "Dining", "floor_id": "gone"}], {}, {})

    def test_bad_shapes_or_bounds_fail(self):
        for coords in (((0, 0), (110, 0), (0, 30)), ((0, 0), (30, 30), (0, 20), (50, 0)),
                       ((0, 0), (70, 0), (30, 0), (30, 50), (0, 50)), ((0, 0), (80, 0), (0, float('nan')))):
            with self.subTest(coords=coords), self.assertRaises(ValueError):
                layout.validate_layout([100, 100], [region(pts=coords)], [], {}, {})

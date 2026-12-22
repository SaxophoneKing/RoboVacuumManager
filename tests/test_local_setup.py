import importlib
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest

# Exercise pure helpers without importing Home Assistant or an actual device.
pkg = ModuleType("vm_unit")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/vacuum_manager")]
sys.modules[pkg.__name__] = pkg
settings = importlib.import_module("vm_unit.settings")
discovery = importlib.import_module("vm_unit.discovery")


def item(entity_id, device="fixture-a", config="fixture-1", platform="roborock", disabled_by=None):
    return SimpleNamespace(entity_id=entity_id, device_id=device, config_entry_id=config,
                           platform=platform, disabled_by=disabled_by, translation_key=None, original_name=None)


def fixture_points():
    return [{"map": {"x": x, "y": y}, "vacuum": {"x": x * 10, "y": -y * 10}}
            for x, y in ((10, 20), (90, 20), (10, 80))]


class LocalSetup(unittest.TestCase):
    def test_binding_stays_on_same_device_and_config(self):
        a = item("vacuum.example_a")
        b = item("vacuum.example_b", device="fixture-b")
        expected = item("image.example_a_first")
        all_entries = [a, b, expected, item("image.example_b", device="fixture-b"),
                       item("image.other_provider", platform="demo"),
                       item("image.disabled", disabled_by="user"),
                       item("image.wrong_entry", config="fixture-2")]
        self.assertEqual(discovery.robovac_entries(all_entries), [a, b])
        self.assertEqual(discovery.map_entries(a, all_entries), [expected])

    def test_semantic_discovery_does_not_choose_ambiguous_entities(self):
        a = item("select.example_active_1"); a.translation_key = "selected_map"
        b = item("select.example_active_2"); b.translation_key = "selected_map"
        self.assertEqual(discovery.discover([a], "example"), {"active_map": a.entity_id})
        self.assertEqual(discovery.discover([a, b], "example"), {})

    def test_no_default_calibration_and_preview_default_on(self):
        output, errors = settings.parse_options({})
        self.assertFalse(errors)
        self.assertTrue(output["preview_only"])
        self.assertEqual(output["calibration"], [])

    def test_local_calibration_validation(self):
        points = fixture_points()
        self.assertEqual(settings.parse_calibration(json.dumps(points)), points)
        points[2] = points[1]
        with self.assertRaises(ValueError):
            settings.parse_calibration(json.dumps(points))
        with self.assertRaises(ValueError):
            settings.parse_calibration("not JSON")

    def test_live_requires_dimensions(self):
        self.assertIn("map_width", settings.parse_options({"preview_only": False})[1])
        data, errors = settings.parse_options({"preview_only": False, "map_width": "240", "map_height": "180"})
        self.assertFalse(errors)
        self.assertEqual((data["map_width"], data["map_height"]), (240, 180))

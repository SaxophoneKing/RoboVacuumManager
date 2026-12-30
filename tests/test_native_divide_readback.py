"""Raw V1 fixtures for same-map footprint drift and split evidence."""
from dataclasses import replace
from struct import pack_into
from types import SimpleNamespace as S
import unittest

from shapely.geometry import box

from test_roborock_coverage_adapter import adapter, content
from vm_adapter_test.native_divide_test import DivideBaseline, verify_divide


class DivideReadBackTests(unittest.TestCase):
    dry = {'map_flag': 0, 'map_index': 111, 'segment': 3}

    def snapshot(self, first, second=None, **meta):
        data = content(6, 2, bytes(first + (second if second is not None else first)))
        data.map_data.rooms = {key: S() for key in (3, 6, 8, 9)}
        params = data.map_data.additional_parameters
        raw = bytearray(data.raw_api_response)
        pack_into('<II', raw, 12, *(meta.get(key) or params[key] for key in ('map_index', 'map_sequence')))
        data.raw_api_response = bytes(raw)
        params.update({k: v for k, v in meta.items() if v is not None})
        footprint = adapter.read_footprint(data)
        params.update(meta)
        return {'flag': 0, 'context': {'signature': 'frame', 'legacy_signature': 'calibration'},
                'footprint': footprint, 'content': data}

    def setUp(self):
        self.before = self.snapshot([31, 31, 31, 31, 71, 1])
        self.baseline = DivideBaseline('stamp', {3: box(0, 0, 16, 8), 8: box(16, 0, 20, 8)},
                                       [box(0, 0, 8, 8), box(8, 0, 16, 8)])

    def check(self, after):
        return verify_divide(self.before, after, self.baseline, self.dry)

    def test_same_map_exact_split_with_footprint_growth_remains_unconfirmed(self):
        after = self.snapshot([31, 31, 55, 55, 71, 71], map_sequence=52)
        self.assertNotEqual(after['footprint'].identity, self.before['footprint'].identity)
        self.assertEqual(self.check(after), {'state': 'split_observed', 'segments': [3, 6],
            'boundary': 'equivalent', 'cells_compared': 8, 'cells_changed': 0,
            'comparison_scope': 'common_floor', 'footprint': 'differs',
            'floor_lost_px2': 0, 'floor_gained_px2': 32})

    def test_same_map_shrink_and_misaligned_split_report_separately(self):
        after = self.snapshot([31, 55, 55, 55, 1, 1], [31, 55, 55, 55, 71, 1])
        evidence = self.check(after)
        self.assertEqual((evidence['state'], evidence['boundary'], evidence['cells_changed'],
                          evidence['floor_lost_px2']), ('split_observed', 'changed', 2, 16))

    def test_unrelated_segment_edit_is_not_a_confirmed_split(self):
        evidence = self.check(self.snapshot([31, 31, 55, 55, 79, 79]))
        self.assertEqual((evidence['state'], evidence['reason']), ('footprint_changed', 'unexpected'))
        self.assertNotIn('segments', evidence)

    def test_losing_one_intended_side_makes_common_floor_insufficient(self):
        after = self.snapshot([31, 31, 1, 1, 71, 1])
        evidence = self.check(after)
        self.assertEqual((evidence['state'], evidence['reason']), ('footprint_changed', 'insufficient_common_floor'))
        self.assertNotIn('boundary', evidence)

    def test_map_flag_index_frame_or_calibration_mismatch_stops_geometry(self):
        after = self.snapshot([31, 31, 55, 55, 71, 71])
        for incompatible in ({**after, 'flag': 1}, self.snapshot([31, 31, 55, 55, 71, 71], map_index=121),
                             {**after, 'footprint': replace(after['footprint'], frame=(29, 100, 6, 2, 4))},
                             {**after, 'context': {'signature': 'frame', 'legacy_signature': 'other'}}):
            with self.subTest(context=incompatible['context']):
                self.assertEqual(self.check(incompatible), {'state': 'map_changed'})

    def test_missing_identity_or_unclassified_read_cannot_verify(self):
        self.assertEqual(self.check(self.snapshot([31, 31, 55, 55, 71, 71], map_index=None)),
                         {'state': 'unavailable', 'reason': 'map_index_unavailable'})
        self.assertEqual(self.check(self.snapshot([31, 31, 55, 55, 71, 7])),
                         {'state': 'unavailable', 'reason': 'incomplete_geometry'})

    def test_unchanged_partition_on_drift_cannot_clear_a_refused_command(self):
        check = self.check(self.snapshot([31, 31, 31, 31, 71, 71]))
        self.assertEqual((check['state'], check['reason']), ('footprint_changed', 'unchanged'))

"""Plan and independently verify the one-shot native Divide hardware test."""
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
import json

from shapely import intersection, normalize, union_all
from shapely.errors import ShapelyError

from .native_cut_diagnostics import compare_rounding
from .native_finite_cut import _same_floor
from .room_coverage import _join, _polygons
from .space_plan import GRID, effective_spaces, native_shapes


TEST_KEY = 'native_divide_test'
BASELINE_KEY = 'native_divide_baseline'
_MAX_BASELINE_BYTES = 512 * 1024
CONFIRM = 'SEND ONE DIVIDE'


@dataclass(frozen=True)
class DivideBaseline:
    stamp: str
    native: dict
    expected: list


def divide_baseline(snapshot, layout, areas, floors, report):
    """Bind the reviewed split to a partition, target geometry, map, and layout."""
    dry = report['split_dry_run']
    if (layout.get(TEST_KEY) or dry['status'] != 'ready'
            or type(dry['map_index']) is not int or dry['map_index'] < 0):
        return None
    fp = snapshot['footprint']
    native = _shapes(snapshot)
    segment = dry['segment']
    if segment not in native:
        return None
    shapes = effective_spaces(fp, layout, areas, floors)
    ids = {}
    for key in shapes:
        ids.setdefault(areas[key].name, []).append(key)
    groups = report['first_edit']['candidate']['groups']
    if any(len(ids.get(name, [])) != 1 for group in groups for name in group):
        return None
    scope = native[segment]
    expected = [intersection(scope, union_all([shapes[ids[name][0]] for name in group], grid_size=GRID),
                             grid_size=GRID) for group in groups]
    if not all(shape.area for shape in expected):
        return None
    digest = sha256(json.dumps([snapshot['context']['signature'], fp.identity, dry, groups],
                               sort_keys=True, separators=(',', ':')).encode())
    for key, shape in sorted(native.items()):
        digest.update(f':{key}:'.encode())
        digest.update(normalize(shape).wkb)
    for shape in expected:
        digest.update(normalize(shape).wkb)
    return DivideBaseline(digest.hexdigest(), native, expected)


def journal_baseline(snapshot, baseline, dry):
    """Capture a bounded, local-only pre-write snapshot, not a map image or raw packet."""
    size = 0

    def pack(shape):
        nonlocal size
        data = normalize(shape).wkb
        size += len(data)
        if size > _MAX_BASELINE_BYTES:
            raise ValueError('Pre-Divide geometry exceeds the journal limit. No Divide was sent.')
        return b64encode(data).decode('ascii')

    fp, ctx = snapshot['footprint'], snapshot['context']
    return {'schema': 1, 'stamp': baseline.stamp, 'published_revision': dry['published_revision'],
            'map_flag': dry['map_flag'], 'map_index': dry['map_index'], 'target_segment': dry['segment'],
            'frame': list(fp.frame), 'binding': ctx['signature'], 'calibration': ctx.get('legacy_signature'),
            'footprint_id': fp.identity, 'floor_wkb': pack(fp.shape),
            'native_wkb': {str(key): pack(shape) for key, shape in sorted(baseline.native.items())},
            'expected_wkb': [pack(shape) for shape in baseline.expected]}


def _shapes(snapshot):
    return {key: shape for key, shape in native_shapes(snapshot['footprint'], snapshot['content']).items() if shape.area}


def verify_divide(before, after, baseline, dry):
    """Check map identity first, then report topology and alignment separately."""
    fp, prior = after['footprint'], before['footprint']
    if (before['flag'] != after['flag'] or after['flag'] != dry['map_flag']
            or after['context'] != before['context'] or fp.frame != prior.frame or fp.size != prior.size):
        return {'state': 'map_changed'}
    indexes = [snap['content'].map_data.additional_parameters.get('map_index') for snap in (before, after)]
    if any(type(index) is not int or index < 0 for index in indexes):
        return {'state': 'unavailable', 'reason': 'map_index_unavailable'}
    if any(index != dry['map_index'] for index in indexes):
        return {'state': 'map_changed'}
    if baseline is None or prior.unresolved or fp.unresolved:
        return {'state': 'unavailable', 'reason': 'incomplete_geometry'}
    try:
        return _compare_partition(before, after, baseline, dry['segment'])
    except (ValueError, ShapelyError):
        return {'state': 'unavailable', 'reason': 'geometry_check_failed'}


def _compare_partition(before, after, baseline, segment):
    fp, prior = after['footprint'], before['footprint']
    drift = fp.identity != prior.identity
    original = baseline.native
    observed = _shapes(after)
    if segment not in original or not observed:
        return {'state': 'unavailable', 'reason': 'segments_unavailable'}
    old, expected = original, baseline.expected
    evidence = {}
    if drift:
        common = intersection(prior.shape, fp.shape, grid_size=GRID)
        evidence = {'comparison_scope': 'common_floor', 'footprint': 'differs',
                    'floor_lost_px2': round(max(0, prior.shape.area - common.area), 3),
                    'floor_gained_px2': round(max(0, fp.shape.area - common.area), 3)}

        def clip(shape):
            return _join(list(_polygons(intersection(shape, common, grid_size=GRID))))

        old = {key: clip(shape) for key, shape in original.items()}
        observed = {key: clip(shape) for key, shape in observed.items()}
        observed = {key: shape for key, shape in observed.items() if shape.area}
        expected = [clip(shape) for shape in baseline.expected]
        if not old[segment].area or not all(shape.area for shape in expected):
            return {'state': 'footprint_changed', **evidence, 'reason': 'insufficient_common_floor'}

    def incomplete(reason):
        return {'state': 'footprint_changed' if drift else reason, **evidence,
                **({'reason': reason} if drift else {})}

    if old.keys() == observed.keys() and all(_same_floor(shape, observed[key]) for key, shape in old.items()):
        # Never clear even an explicitly refused command using a drifted footprint.
        return incomplete('unchanged')
    others = old.keys() - {segment}
    if any(key not in observed or not _same_floor(old[key], observed[key]) for key in others):
        return incomplete('unexpected')
    ids = sorted(observed.keys() - others)
    if len(ids) != 2:
        return incomplete('unexpected')
    a, b = (observed[key] for key in ids)
    scope = old[segment]
    if (intersection(a, b, grid_size=GRID).area
            or not _same_floor(scope, union_all([a, b], grid_size=GRID))):
        return incomplete('unexpected')
    check = compare_rounding(scope, expected, [a, b], (), fp.frame, {})
    if not drift and check['status'] == 'equivalent':
        return {'state': 'verified', 'segments': ids, 'cells_compared': check['compared']}
    return {'state': 'split_observed', 'segments': ids, 'boundary': check['status'],
            'cells_compared': check.get('compared'), 'cells_changed': check.get('changed'),
            'comparison_scope': 'full_target', 'footprint': 'matches', **evidence}

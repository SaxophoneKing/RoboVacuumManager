"""Plan and independently verify the one-shot native Divide hardware test."""
from dataclasses import dataclass
from hashlib import sha256
import json

from shapely import intersection, normalize, union_all

from .native_cut_diagnostics import compare_rounding
from .native_finite_cut import _same_floor
from .space_plan import GRID, effective_spaces, native_shapes


TEST_KEY = 'native_divide_test'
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


def _shapes(snapshot):
    return {key: shape for key, shape in native_shapes(snapshot['footprint'], snapshot['content']).items() if shape.area}


def verify_divide(before, after, baseline, dry):
    """Prove the original segment became exactly two correctly owned native zones."""
    fp = after['footprint']
    if (after['flag'] != dry['map_flag'] or fp.identity != before['footprint'].identity
            or after['context'] != before['context']
            or after['content'].map_data.additional_parameters.get('map_index') != dry['map_index']):
        return {'state': 'map_changed'}
    observed = _shapes(after)
    old = baseline.native
    if old.keys() == observed.keys() and all(_same_floor(shape, observed[key]) for key, shape in old.items()):
        return {'state': 'unchanged'}
    segment = dry['segment']
    others = old.keys() - {segment}
    if any(key not in observed or not _same_floor(old[key], observed[key]) for key in others):
        return {'state': 'unexpected'}
    ids = sorted(observed.keys() - others)
    if len(ids) != 2:
        return {'state': 'unexpected'}
    a, b = (observed[key] for key in ids)
    scope = old[segment]
    if (intersection(a, b, grid_size=GRID).area
            or not _same_floor(scope, union_all([a, b], grid_size=GRID))):
        return {'state': 'unexpected'}
    check = compare_rounding(scope, baseline.expected, [a, b], (), fp.frame, {})
    if check['status'] != 'equivalent':
        return {'state': 'unexpected'}
    return {'state': 'verified', 'segments': ids, 'cells_compared': check['compared']}

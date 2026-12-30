"""Summarize the current V1 map for recovery, without authorizing a sync or write."""
from collections import defaultdict

from shapely import intersection, union_all
from shapely.errors import GEOSException

from .native_divide_test import BASELINE_KEY, TEST_KEY
from .native_sequence_plan import sequence_preview
from .room_coverage import _polygons
from .room_operations import request_regions
from .room_recovery import recovery_preview
from .space_plan import GRID, native_shapes


def _comparison(stored, key, current):
    previous = stored.get(key)
    if previous is None or current is None:
        return 'not_recorded'
    return 'match' if previous == current else 'differs'


def _areas(layout, fp, areas, floors):
    regions, _ = request_regions(fp.size, layout['regions'], [], areas, floors, allow_missing=True)
    groups = defaultdict(list)
    for region in regions:
        if region.area_id is not None:
            groups[region.area_id].append(region.shape)
    return [(areas[key].name, union_all(parts, grid_size=GRID)) for key, parts in sorted(groups.items())]


def _overlap(shape, targets):
    rows = []
    for name, target in targets:
        area = intersection(shape, target, grid_size=GRID).area
        if area > 0:
            rows.append({'area_name': name, 'px2': round(area, 3)})
    return sorted(rows, key=lambda row: (-row['px2'], row['area_name'].casefold()))


def _receipt(published):
    receipt = published.get(TEST_KEY)
    if not isinstance(receipt, dict):
        return None
    readback = receipt.get('readback') or {}
    baseline = published.get(BASELINE_KEY)
    return {key: receipt.get(key) for key in ('state', 'status', 'segment', 'send_attempts', 'retry_ack_seen')} | {
        'readback': readback.get('state'), 'unconfirmed': published.get('native_sync') == 'unconfirmed',
        'published_revision': receipt.get('published_revision'),
        'baseline_recorded': isinstance(baseline, dict) and baseline.get('schema') == 1,
    }


def describe_native_map(snapshot, saved, published, room_names, table_ids, areas, floors, freshness):
    fp, context = snapshot['footprint'], snapshot['context']
    data = snapshot['content'].map_data
    index = data.additional_parameters.get('map_index')
    sequence = data.additional_parameters.get('map_sequence')
    sig = context['signature'] if published.get('schema') in (2, 3) else context['legacy_signature']
    checks = {
        'draft_revision': saved.get('revision'), 'published_revision': published.get('revision'),
        'draft_frame': _comparison(saved, 'signature', context['signature']),
        'draft_footprint': _comparison(saved, 'footprint', fp.identity),
        'published_frame': _comparison(published, 'signature', sig),
        'published_footprint': _comparison(published, 'footprint', fp.identity),
        'published_binding_calibration': _comparison(published, 'space_calibration', context['legacy_signature']),
        'published_size': published.get('size'),
    }
    overlaps = 'no_published_layout'
    targets = []
    if published.get('regions'):
        if (published.get('schema') not in (2, 3) or checks['published_frame'] != 'match'
                or checks['published_size'] != list(fp.size) or checks['published_binding_calibration'] != 'match'):
            overlaps = 'frame_not_verified'
        else:
            try:
                targets = _areas(published, fp, areas, floors)
                overlaps = 'compared' if targets else 'no_known_areas'
            except (ValueError, GEOSException):
                overlaps = 'unavailable'

    registered = {key for key in getattr(data, 'rooms', None) or {} if type(key) is int and 1 <= key <= 31}
    native = native_shapes(fp, snapshot['content'])
    rows = []
    for key in sorted(registered | table_ids):
        shape = native.get(key)
        pieces = list(_polygons(shape)) if shape is not None else []
        # Keep small/detached pieces visible, but bound the response size.
        pieces.sort(key=lambda part: (part.area, part.bounds))
        rows.append({
            'id': key, 'name': room_names.get(key), 'table_entry': key in table_ids,
            'map_room': key in registered, 'area_px2': round(shape.area, 3) if pieces else None,
            'component_count': len(pieces) if pieces else None,
            'published_overlaps': _overlap(shape, targets) if pieces and targets else [],
            'small_pieces': [{
                'bounds': [round(value, 2) for value in part.bounds], 'area_px2': round(part.area, 3),
                'published_overlaps': _overlap(part, targets) if targets else [],
            } for part in pieces[:8]] if len(pieces) > 1 else [],
        })

    recovery = recovery_preview(snapshot, saved, published, checks, areas, native, targets, fresh=freshness == 'refreshed')
    for reference in recovery['references'].values():
        reference['sequence'] = sequence_preview(fp, index, native, reference, fresh=freshness == 'refreshed')

    return {'active_flag': snapshot['flag'], 'map_index': index, 'map_sequence': sequence,
            'frame': list(fp.frame), 'size': list(fp.size), 'scan_cells': fp.scan, 'unknown_cells': fp.unknown,
            'comparison': checks, 'overlap_status': overlaps, 'segments': rows, 'divide_receipt': _receipt(published),
            'recovery': recovery}

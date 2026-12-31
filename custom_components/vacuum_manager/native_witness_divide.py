"""The saved-draft first Divide, with an explicit detached-floor witness."""
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite

from shapely import difference, get_num_coordinates, intersection, normalize, union_all
from shapely.geometry import Point

from .native_boundary_plan import _preview_lines
from .native_cut_diagnostics import compare_rounding
from .native_divide_test import TEST_KEY, DivideBaseline, _shapes, journal_baseline, verify_divide
from .native_finite_cut import _robot_endpoints_mm, _same_floor, _stroke_from_robot_mm
from .native_sequence_plan import sequence_preview
from .room_coverage import _join, _polygons
from .room_layout import shape_of, shape_rings
from .room_recovery import _reference
from .space_plan import GRID

WITNESS_KEY = 'native_witness_divide'
WITNESS_CONFIRM = 'SEND FIRST DIVIDE ONLY'


@dataclass(frozen=True)
class WitnessDivide:
    preview: dict
    baseline: DivideBaseline
    dry: dict
    piece: object
    owner: int


def _contains(outer, inner):
    return bool(inner.area) and difference(inner, outer, grid_size=GRID).area == 0


def _check_history(published, segment):
    prior = published.get(TEST_KEY)
    if prior is not None and (not isinstance(prior, dict) or prior.get('state') != 'complete'
                              or type(prior.get('segment')) is not int or prior['segment'] == segment):
        raise ValueError('The historical Divide is pending, invalid, or concerns the same segment.')
    if published.get('native_sync') == 'unconfirmed' and not (
            prior and prior.get('status') == 'accepted' and prior.get('send_attempts') == 1
            and (prior.get('readback') or {}).get('state') == 'map_changed'):
        raise ValueError('A different or unresolved native write blocks this test.')


def prepare_witness_divide(snap, saved, published, areas, zone, point):
    """Recompute the first step; the caller cannot nominate endpoints or a segment."""
    fp, ctx = snap['footprint'], snap['context']
    if (not saved.get('regions') or saved.get('signature') != ctx['signature']
            or saved.get('footprint') != fp.identity or not ctx.get('legacy_signature')):
        raise ValueError('Use a saved draft that matches the fresh native frame and footprint.')
    if (not isinstance(point, list) or len(point) != 2 or any(
            type(v) not in (float, int) or not 0 <= v <= bound or not isfinite(v)
            for v, bound in zip(point, fp.size, strict=True))):
        raise ValueError('Click inside the detached floor piece on the editor map.')
    if type(snap['flag']) is not int or snap['flag'] < 0:
        raise ValueError('The active native map flag is unknown.')
    index = snap['content'].map_data.additional_parameters.get('map_index')
    ref = _reference(saved, fp, areas, frame_verified=True, footprint='match')
    native = _shapes(snap)
    plan = sequence_preview(fp, index, native, ref, fresh=True)
    if plan['state'] != 'planned' or not plan['steps'] or plan['steps'][0]['kind'] != 'divide':
        raise ValueError('The saved draft does not have a complete model beginning with a Divide.')
    step = plan['steps'][0]
    inputs = step['inputs']
    segment = next((key for key in native if inputs == [f'N{key}']), None)
    groups = step['outputs_rooms']
    ends = step['endpoints_mm']
    if (type(segment) is not int or not 1 <= segment <= 31 or len(groups) != 2
            or any(len(g) != 1 for g in groups) or not ends):
        raise ValueError('The first Divide must split one existing native segment into two named draft rooms.')
    _check_history(published, segment)
    ends = [list(p) for p in ends]
    stroke = _stroke_from_robot_mm(ends, fp.frame)
    if _robot_endpoints_mm(stroke, fp.frame) != [tuple(p) for p in ends]:
        raise ValueError('The modeled endpoints could not be verified in the native frame.')

    scope = native[segment]
    components = list(_polygons(scope))
    clicked = Point(point)
    hits = [part for part in components if part.contains(clicked)]
    if (len(hits) != 1 or not any(part.area > hits[0].area for part in components)
            or stroke.intersects(hits[0])):
        raise ValueError(f'Choose inside a smaller untouched detached piece of first-step segment N{segment}.')
    piece, = hits
    if get_num_coordinates(piece) > 3000:
        raise ValueError('The detached piece is too complex to display for confirmation.')
    numbers = [g[0] for g in groups]
    rows = [ref['rooms'][i-1] for i in numbers]
    records = [saved['regions'][i-1] for i in numbers]
    names = [row['name'] for row in rows]
    if any(row['assignment'] != 'area' for row in rows) or len({name.casefold() for name in names}) != 2:
        raise ValueError('Both outputs must be assigned to distinct existing Home Assistant Areas.')
    ids = [record['id'] for record in records]
    if zone not in ids:
        raise ValueError('Select the saved room that should own the marked piece; it must be a first-step output.')
    owner = ids.index(zone)
    expected = [_join(list(_polygons(intersection(scope, shape_of(row, fp.size)[0], grid_size=GRID)))) for row in rows]
    if not _contains(expected[owner], piece) or intersection(expected[1-owner], piece, grid_size=GRID).area:
        raise ValueError(f'The saved {names[owner]} outline does not own the entire piece. Assign it in the draft and save first.')

    preview = {'segment': segment, 'map_flag': snap['flag'], 'map_index': index,
               'draft_revision': saved['revision'], 'endpoints_mm': ends, 'room_names': names,
               'room_numbers': numbers, 'marked_owner': names[owner], 'grid_only': step['grid_only'],
               'detached_pieces': step['detached_pieces'], 'piece': shape_rings(piece), 'lines': _preview_lines(stroke)}
    digest = sha256(json.dumps([ctx, fp.identity, saved, published.get(TEST_KEY), published.get('native_sync'),
                               published.get('revision'), preview, ids, zone, point], sort_keys=True, separators=(',', ':')).encode())
    for key, shape in sorted(native.items()):
        digest.update(f':{key}:'.encode())
        digest.update(normalize(shape).wkb)
    for shape in (*expected, piece):
        digest.update(normalize(shape).wkb)
    stamp = digest.hexdigest()
    dry = {'status': 'ready', 'sent': False, 'map_flag': snap['flag'], 'map_index': index,
           'published_revision': published.get('revision'), 'segment': segment, 'endpoints_mm': ends,
           'payload': {'method': 'split_segment', 'params': {'data': [segment, *ends[0], *ends[1]], 'need_retry': 1}}}
    return WitnessDivide({**preview, 'stamp': stamp}, DivideBaseline(stamp, native, expected), dry, piece, owner)


def witness_journal(snap, run):
    journal = journal_baseline(snap, run.baseline, run.dry)
    return {**journal, 'draft_revision': run.preview['draft_revision'], 'endpoints_mm': run.preview['endpoints_mm'],
            'room_names': run.preview['room_names'], 'marked_owner_index': run.owner,
            'piece_wkb': b64encode(normalize(run.piece).wkb).decode('ascii')}


def verify_witness_divide(before, after, run):
    """Report actual output IDs and whole-piece ownership independently of ACK."""
    evidence = verify_divide(before, after, run.baseline, run.dry)
    if evidence['state'] not in ('verified', 'split_observed'):
        return evidence
    # The legacy check establishes two changed labels with unchanged other
    # segments on the comparison floor. Use the main component, independently
    # of any detached assignment, to identify which label belongs to each side.
    ids = evidence['segments']
    native = _shapes(after)
    expected = run.baseline.expected
    main = max(_polygons(run.baseline.native[run.dry['segment']]), key=lambda p: p.area)
    main = intersection(main, after['footprint'].shape, grid_size=GRID)
    observed = [native[key] for key in ids]
    main_expected = [intersection(part, main, grid_size=GRID) for part in expected]
    main_observed = [intersection(part, main, grid_size=GRID) for part in observed]
    check = compare_rounding(main, main_expected, main_observed, (), after['footprint'].frame, {})
    main_verified = check.get('swapped') is not None and check['status'] == 'equivalent'
    if main_verified:
        ordered = ids[::-1] if check['swapped'] else ids
    elif all(p.area for p in [*main_expected, *main_observed]):
        # These are diagnostic labels only if the boundary moved: both main
        # halves must independently favor the same bijection. A tie stays unknown.
        overlap = [[intersection(a, b, grid_size=GRID).area for b in main_observed] for a in main_expected]
        first, second = (row[0] - row[1] for row in overlap)
        ordered = ids if first > 0 > second else ids[::-1] if second > 0 > first else None
    else:
        ordered = None
    piece = run.piece
    whole_holders = [key for key in ids if _contains(native[key], piece)]
    if len(whole_holders) == 1:
        actual, = whole_holders
        state = ('ambiguous_output' if ordered is None else 'tentative_output' if not main_verified
                 else 'verified' if actual == ordered[run.owner] else 'wrong_output')
    else:
        actual = None
        state = ('split_or_unassigned' if _contains(union_all(observed, grid_size=GRID), piece)
                 else 'missing_or_unassigned')
    verified = evidence['state'] == 'verified' and state == 'verified' and check['status'] == 'equivalent'
    return {**evidence, 'state': 'verified' if verified else 'split_observed',
            'boundary': evidence.get('boundary', 'equivalent'),
            'room_mapping': 'grid_equivalent' if main_verified else 'tentative' if ordered is not None else 'unknown',
            'output_rooms': [{'name': name, 'segment': key} for name, key in zip(run.preview['room_names'], ordered, strict=True)]
            if ordered is not None else [],
            'marked_piece': {'state': state, 'segment': actual, 'expected_room': run.preview['marked_owner']}}

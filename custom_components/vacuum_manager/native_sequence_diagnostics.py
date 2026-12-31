"""Render bounded rejection evidence after the read-only sequence search."""
from hashlib import sha256

from shapely import get_num_coordinates, intersection
from shapely.errors import ShapelyError

from .native_boundary_plan import _preview_lines
from .native_finite_cut import _crossed_floor, _same_floor
from .room_coverage import _join, _polygons
from .room_layout import shape_rings
from .space_plan import GRID

MAX_SAMPLES_PER_BLOCKER = 8
MAX_SAMPLES = 48
MAX_POINTS = 9_600


def largest_overlap(owners):
    ranked = sorted(owners, key=lambda k: (-owners[k].area, k))
    if ranked and (len(ranked) == 1 or owners[ranked[0]].area > owners[ranked[1]].area):
        return ranked[0]
    return None


def _ownership(sides, owners, groups, *, split_only=False):
    """Separate wrong-side floor from a partition with no known side assignment."""
    parts = {k: [_join(list(_polygons(intersection(shape, side, grid_size=GRID))))
                 for side in sides] for k, shape in owners.items()}
    # The sides are interchangeable. Compare both orientations against the
    # known partition (or the only possible two-room partition). Don't invent
    # a best-owner assignment when a multi-room stroke doesn't partition it.
    if not split_only and groups is None and len(owners) == 2:
        groups = [[k] for k in owners]
    if groups:
        assignments = {k: n for n, group in enumerate(groups) for k in group}
        mismatch = [sum(parts[k][1 ^ side ^ flip].area for k, side in assignments.items()) for flip in (0, 1)]
        if abs(mismatch[0]-mismatch[1]) > GRID**2:
            flip = int(mismatch[1] < mismatch[0])
            patches = []
            for k, side in assignments.items():
                i = 1 ^ side ^ flip
                if parts[k][i].area:
                    patches.append((k, i, parts[k][i]))
            return 'wrong_side', patches
    return 'split_rooms', [(k, i, patch) for k, halves in parts.items() if all(p.area > 0 for p in halves)
                           for i, patch in enumerate(halves)]


def grid_evidence(trace):
    """Keep comparison counts and one example cell per kind, not an entire raster."""
    evidence = {}
    for source, key in (('published_grid_comparison', 'unrounded'), ('grid_comparison', 'rounded')):
        if (grid := trace.get(source)) is None:
            continue
        output = {name: grid[name] for name in ('status','reason','compared','changed','ambiguous','partial') if name in grid}
        cells = {}
        for mark in grid.get('marks', []):
            cells.setdefault(mark['kind'], {k: mark[k] for k in ('row', 'column')})
        if cells:
            output['examples'] = cells
        evidence[key] = output
    return evidence


def rejection_samples(samples, total, budget):
    """Serialize evidence separately from acceptance and the plan-overlay budget."""
    def overlay(geom, kind, row):
        points = get_num_coordinates(geom)
        if not points:
            return []
        if points <= budget['points']:
            result = shape_rings(geom) if kind == 'polygon' else _preview_lines(geom)
            if result:
                budget['points'] -= points
                return result
        row['geometry_omitted'] = True
        return []

    def serialize(sample, *, followup=False):
        row = {'reason': sample['reason'], 'component': sample['component'], 'rooms': sample['rooms']}
        conditional = sample.get('conditional_detached')
        if conditional is not None:
            row['conditional_detached'] = review = dict(conditional, pieces=[], outcomes=[])
        for key in ('alternative', 'focus_room', 'target_component'):
            if sample.get(key) is not None:
                row[key] = sample[key]
        if 'stroke' in sample:
            trace = sample['trace']
            row.update(stroke=_preview_lines(sample['stroke'])[0], stage=trace['stage'])
            if trace['stage'] == 'rounded' and trace['endpoints'] != row['stroke']:
                row['rounded'] = trace['endpoints']
            if trace.get('cell'):
                row['cell'] = trace['cell']
            if (grid := grid_evidence(trace)):
                row['grid_evidence'] = grid
        if 'rounding_review' in sample:
            row['rounding_review'] = sample['rounding_review']
        try:
            if conditional is not None:
                for number, shape, owner, cells in sample['detached_inventory']:
                    piece = {'number': number, 'room': owner+1, 'cells': cells, 'px2': round(shape.area, 3),
                             'polygons': []}
                    review['pieces'].append(piece)
                for piece, (_, shape, _, _) in zip(review['pieces'], sample['detached_inventory'], strict=True):
                    piece['polygons'] = overlay(shape, 'polygon', row)
            if 'component_shape' in sample:
                shape = sample['component_shape']
                row['component_polygons'] = overlay(shape, 'polygon', row)
                if followup:
                    # Compare the actual modeled floor, not component numbers
                    # that may change as islands move between the outputs.
                    row['component_key'] = sha256(shape.normalize().wkb).hexdigest()[:12]
            if 'detached' in sample:
                status, shape, owners, groups, number, centres = sample['detached']
                if status is None:
                    if not owners:
                        status = 'no_target_room'
                    elif len(owners) > 1:
                        status = 'mixed_target_rooms'
                    else:
                        key, covered = next(iter(owners.items()))
                        status = ('target_absent_from_outputs' if all(key not in group for group in groups)
                                  and _same_floor(shape, covered) else 'inexact_coverage')
                row['detached'] = {'number': number, 'status': status, 'px2': round(shape.area, 3),
                                   'rooms': [{'room': k+1, 'px2': round(part.area, 3)} for k, part in owners.items()],
                                   'outputs_rooms': [sorted(k+1 for k in group) for group in groups],
                                   'polygons': overlay(shape, 'polygon', row)}
                largest = largest_overlap(owners)
                if largest is not None and all(largest not in group for group in groups):
                    row['detached']['largest_overlap_absent_room'] = largest+1
                if centres is not None:
                    row['detached']['cell_centres'] = {'total': centres['total'], 'ambiguous': centres['ambiguous'],
                        'rooms': [{'room': key+1, 'count': count} for key, count in centres['counts'].items()]}
                    row['detached']['cell_marks'] = {k: centres[k] for k in ('marks', 'cell_size', 'mark_count')}
            if 'crossing' in sample:
                shape, line = sample['crossing']
                row['crossings'] = overlay(_crossed_floor(shape, line), 'lines', row)
            if (detail := sample.get('side_detail')) and (sides := detail.get('sides')) is not None:
                status, patches = _ownership(sides, sample['owners'], detail['groups'],
                                             split_only=followup and sample['reason'] == 'crosses_area')
                row['ownership'] = {'status': status, 'patches': [
                    {'room': k+1, 'side': i+1, 'px2': round(geom.area, 3),
                     'polygons': overlay(geom, 'polygon', row)} for k, i, geom in patches]}
        except ShapelyError:
            row['geometry_unavailable'] = True
        if conditional is not None:
            for outcome in conditional['outcomes']:
                case = {k: v for k, v in outcome.items() if k != 'followup'}
                if (evidence := outcome.get('followup')) is not None:
                    case['followup'] = dict(serialize(evidence, followup=True),
                                            initial_output=evidence['initial_output'],
                                            prior_divides=evidence['prior_divides'])
                review['outcomes'].append(case)
        return row

    rows = [serialize(sample) for sample in samples[:budget['samples']]]
    budget['samples'] -= len(rows)
    return {'samples': rows, 'omitted': total-len(rows)}

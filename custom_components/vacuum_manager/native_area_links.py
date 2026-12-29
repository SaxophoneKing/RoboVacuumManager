"""Read-only Roborock segment discovery and deliberate Home Assistant draft edits."""
from dataclasses import replace
from hashlib import sha256

from shapely import intersection, normalize

from .native_boundary_plan import plan_boundaries
from .room_coverage import _join, _polygons
from .room_layout import MAX_VERTICES, shape_of, shape_rings
from .room_operations import describe, request_regions
from .space_plan import GRID, area_catalog, effective_spaces, matching_segments, native_shapes, resolve_names


def _native(snapshot):
    fp = snapshot['footprint']
    if fp.unresolved:
        raise ValueError('Refresh the map before using native rooms: some floor cells are unclassified.')
    return {key: _join(list(_polygons(shape))) for key, shape in native_shapes(fp, snapshot['content']).items()
            if shape.area}


def _outline_key(shape):
    return sha256(normalize(shape).wkb).hexdigest()


def inspect_links(snapshot, layout, areas, floors, publication, include_plan=False):
    """Inspect the current cached map. IDs are observations, not permanent bindings."""
    native = _native(snapshot)
    remaining = MAX_VERTICES
    segments = []
    for key, shape in sorted(native.items()):
        polygons = shape_rings(shape)
        vertices = sum(len(ring) for polygon in polygons for ring in polygon)
        fits = vertices <= remaining
        if fits:
            remaining -= vertices
        segments.append({'id': key, 'outline_key': _outline_key(shape), 'polygons': polygons if fits else []})

    links = []
    plan = None
    if publication == 'current':
        try:
            spaces = effective_spaces(snapshot['footprint'], layout, areas, floors)
        except ValueError:
            publication = 'invalid_layout'
        else:
            catalog = {key: value for key, value in area_catalog(layout, areas).items() if key in spaces}
            for key, (name, aliases) in sorted(catalog.items(), key=lambda item: (item[1][0].casefold(), item[0])):
                ids = matching_segments(spaces, native, [key])
                phrases = []
                for label in dict.fromkeys((name, *aliases)):
                    try:
                        if resolve_names(label, catalog) != [key]:
                            continue
                    except ValueError:
                        continue
                    phrases.append(f'Vacuum the {label}')
                links.append({'area_id': key, 'name': name, 'segments': ids, 'phrases': phrases})
            if include_plan:
                plan = plan_boundaries(spaces, native, snapshot['footprint'], {key: names[0] for key, names in catalog.items()})
    return {'segments': segments, 'links': links, 'publication': publication, 'boundary_plan': plan}


def adopt_outline(snapshot, msg, areas, floors, retain_empty):
    """Change only one existing draft outline, never an Area or the native map."""
    if msg.get('replace_layout'):
        raise ValueError('Restore or review the original layout before adopting a native outline.')
    fp = snapshot['footprint']
    regions, plans = request_regions(fp.size, msg['regions'], msg['new_rooms'], areas, floors)
    room = next((r for r in regions if r.id == msg.get('first')), None)
    if room is None:
        raise ValueError('Select a draft room before adopting a native outline.')
    shape = _native(snapshot).get(msg.get('native_segment'))
    if shape is None or _outline_key(shape) != msg.get('native_outline_key'):
        raise ValueError('The robot segment changed. Check native rooms again before adopting it.')
    if not intersection(shape, room.shape, grid_size=GRID).area:
        raise ValueError('That native segment does not overlap the selected draft room.')
    # Use the same polygon validator as publication, retaining the chosen Area and room ID.
    shape, _ = shape_of({'polygons': shape_rings(shape)}, fp.size)
    return describe(fp, [replace(r, shape=shape) if r.id == room.id else r for r in regions],
                    areas, plans, retain_empty=retain_empty)

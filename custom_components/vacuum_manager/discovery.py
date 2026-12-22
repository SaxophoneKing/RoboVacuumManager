"""Find upstream vacuum and map entities and resolve capability hints conservatively."""
import re

# Names vary by firmware and release. Match distinct fields, not substrings.
CANDIDATES = {
    "cleaning_mode": ("select", {"cleaning_mode"}),
    "mop_intensity": ("select", {"mop_intensity", "water_flow"}),
    "mop_route": ("select", {"mop_mode", "mop_route"}),
    "active_map": ("select", {"selected_map", "map_selected", "current_map"}),
    "battery": ("sensor", {"battery", "battery_level"}),
    "main_brush": ("sensor", {"main_brush_time_left", "main_brush_left", "main_brush_remaining"}),
    "side_brush": ("sensor", {"side_brush_time_left", "side_brush_left", "side_brush_remaining"}),
    "filter": ("sensor", {"filter_time_left", "filter_left", "filter_remaining"}),
    "sensors": ("sensor", {"sensor_time_left", "sensors_time_left", "sensor_dirty_time_left", "sensors_left", "sensor_left"}),
    "count": ("sensor", {"total_cleaning_count", "cleaning_count", "clean_count"}),
    "area": ("sensor", {"cleaning_area", "current_cleaning_area", "clean_area"}),
    "time": ("sensor", {"cleaning_time", "cleaning_duration", "current_cleaning_time", "clean_time"}),
    "progress": ("sensor", {"cleaning_progress", "clean_progress"}),
}


def normalize(value):
    return re.sub(r"[^a-z0-9]+", "_", (value or "").lower()).strip("_")


def discover(entries, vacuum_object_id):
    """Accept only a unique match per slot; never choose among ambiguous entities."""
    found = {}
    for key, (domain, aliases) in CANDIDATES.items():
        matches = set()
        for entry in entries:
            prefix, _, object_id = entry.entity_id.partition(".")
            if prefix != domain:
                continue
            keys = {normalize(entry.original_name), normalize(entry.translation_key)}
            if object_id.startswith(f"{vacuum_object_id}_"):
                keys.add(object_id[len(vacuum_object_id) + 1:])
            if keys & aliases:
                matches.add(entry.entity_id)
        if len(matches) == 1:
            found[key] = matches.pop()
    return found


def robovac_entries(entries):
    """Filter registry entries before presenting choices to an administrator."""
    return [item for item in entries
            if item.platform == "roborock" and item.entity_id.startswith("vacuum.")
            and item.device_id and not item.disabled_by]


def matching_device_entries(vacuum, entries):
    """Stay on the selected robot's device and upstream integration instance."""
    if not vacuum.device_id:
        return []
    return [item for item in entries
            if item.device_id == vacuum.device_id and item.platform == vacuum.platform
            and item.config_entry_id == vacuum.config_entry_id and not item.disabled_by]


def map_entries(vacuum, entries):
    """Use image entities on the selected device, not name assumptions."""
    return [item for item in matching_device_entries(vacuum, entries) if item.entity_id.startswith("image.")]

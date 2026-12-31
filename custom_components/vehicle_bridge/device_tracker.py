"""Optional, explicitly verified real WGS84 position only."""
try:
    from homeassistant.components.device_tracker import TrackerEntity, SourceType
except ImportError:  # HA 2025.12 compatibility
    from homeassistant.components.device_tracker.config_entry import TrackerEntity
    from homeassistant.components.device_tracker.const import SourceType
from .entity import VehicleEntity

async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    if coordinator.location:
        async_add_entities([VehicleTracker(coordinator)])

class VehicleTracker(VehicleEntity, TrackerEntity):
    _attr_name = "车辆位置"
    _attr_source_type = SourceType.GPS
    _attr_location_accuracy = 0  # HA default radius; manufacturer accuracy unknown

    def __init__(self, coordinator):
        super().__init__(coordinator, "position")

    @property
    def latitude(self):
        return (self.coordinator.data or {}).get("position", {}).get("latitude")

    @property
    def longitude(self):
        return (self.coordinator.data or {}).get("position", {}).get("longitude")


    @property
    def extra_state_attributes(self):
        return {"data_status": getattr(self.coordinator, "status", "未知"),
                "cached_snapshot": getattr(self.coordinator, "snapshot_cached", False),
                "last_successful_read": (self.coordinator.data or {}).get("fetched_time"),
                "vehicle_report_time": (self.coordinator.data or {}).get("source_time"),
                "effective_interval_minutes": self.coordinator.interval_seconds // 60}

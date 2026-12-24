"""Native app-focused sensors; legacy sources unchanged."""
from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from .entity import VehicleEntity
from .model import CHERY_APP_FIELDS, FIELDS
KEYS = {
    "geely": ("battery", "range", "odometer", "lock_code", "charge_code", "source_time", "fetched_time"),
    "chery": ("fuel", "range", "odometer", "tire_fl", "tire_fr", "tire_rl", "tire_rr",
              "lock_code", "door_fl_code", "door_fr_code", "door_rl_code", "door_rr_code", "source_time", "fetched_time"),
}
async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    if entry.data["mode"] != "chery_sdk":
        async_add_entities([VehicleSensor(coordinator, key) for key in KEYS[coordinator.brand]])
        return

    registry = er.async_get(hass)
    # Remove only experimental legacy IDs no longer exposed by this entry.
    # Keep all unrelated entries, and stable measurement IDs.
    for key in set(KEYS["chery"]) - CHERY_APP_FIELDS.keys():
        entity_id = registry.async_get_entity_id("sensor", entry.domain, f"{entry.entry_id}_{key}")
        if entity_id:
            registry.async_remove(entity_id)

    # Optional entities appear only if there is a recognised value. Existing
    # supported entities persist across reloads when the cloud is temporarily
    # unavailable, instead of being removed for a single missing snapshot.
    added = set()
    def add_supported():
        data = coordinator.data or {}
        keys = [k for k in CHERY_APP_FIELDS if k not in added and (
            k in data or registry.async_get_entity_id("sensor", entry.domain, f"{entry.entry_id}_{k}")
        )]
        if keys:
            added.update(keys)
            async_add_entities([VehicleSensor(coordinator, key) for key in keys])
    add_supported()
    async_add_entities([SnapshotStatus(coordinator)])
    entry.async_on_unload(coordinator.async_add_listener(add_supported))

class VehicleSensor(VehicleEntity, SensorEntity):
    def __init__(self, coordinator, key):
        super().__init__(coordinator, key)
        fields = CHERY_APP_FIELDS if coordinator.entry.data["mode"] == "chery_sdk" else FIELDS
        name, unit, device_class = fields[key]
        self._attr_name = name
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = SensorDeviceClass(device_class) if device_class else None
    @property
    def native_value(self):
        value = (self.coordinator.data or {}).get(self.key)
        if value is not None and self.device_class == SensorDeviceClass.TIMESTAMP:
            return datetime.fromisoformat(value)
        return value


    @property
    def extra_state_attributes(self):
        if self.coordinator.entry.data["mode"] != "chery_sdk":
            return None
        return {"data_status": self.coordinator.status,
                "cached_snapshot": self.coordinator.snapshot_cached,
                "last_successful_read": (self.coordinator.data or {}).get("fetched_time")}


class SnapshotStatus(VehicleEntity, SensorEntity):
    _attr_name = "数据状态"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:information-outline"

    def __init__(self, coordinator):
        super().__init__(coordinator, "snapshot_status")

    @property
    def available(self):
        return True

    @property
    def native_value(self):
        return self.coordinator.status

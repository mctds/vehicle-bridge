"""Read-only native sensors; unknown raw codes stay raw."""
from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from .entity import VehicleEntity
from .model import FIELDS

KEYS = {
    "geely": ("battery", "range", "odometer", "lock_code", "charge_code", "source_time", "fetched_time"),
    "chery": ("fuel", "range", "odometer", "tire_fl", "tire_fr", "tire_rl", "tire_rr",
              "lock_code", "door_fl_code", "door_fr_code", "door_rl_code", "door_rr_code", "source_time", "fetched_time"),
}

async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities([VehicleSensor(coordinator, key) for key in KEYS[coordinator.brand]])

class VehicleSensor(VehicleEntity, SensorEntity):
    def __init__(self, coordinator, key):
        super().__init__(coordinator, key)
        name, unit, device_class = FIELDS[key]
        self._attr_name = name
        self._attr_native_unit_of_measurement = "%" if key == "fuel" and coordinator.entry.data["mode"] == "chery_sdk" else unit
        self._attr_device_class = SensorDeviceClass(device_class) if device_class else None

    @property
    def native_value(self):
        value = (self.coordinator.data or {}).get(self.key)
        if value is not None and self.device_class == SensorDeviceClass.TIMESTAMP:
            return datetime.fromisoformat(value)
        return value

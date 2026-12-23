"""Shared vehicle device and entity identity."""
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import BRANDS, DOMAIN

class VehicleEntity(CoordinatorEntity):
    _attr_has_entity_name = True
    _attr_attribution = "Vehicle Bridge · 实验版"

    def __init__(self, coordinator, key):
        super().__init__(coordinator)
        self.key = key
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="吉利" if coordinator.brand == "geely" else "奇瑞",
            model=BRANDS[coordinator.brand] + (" / 模拟数据" if coordinator.demo else " / 云端只读"),
        )

    @property
    def available(self):
        return super().available and self.key in (self.coordinator.data or {})

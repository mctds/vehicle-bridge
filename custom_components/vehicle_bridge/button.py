"""Manual account check-in button for the Chery App account only."""
from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from .entity import VehicleEntity
from .chery_checkin import local_result, run_checkin

async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get("mode") == "chery_sdk":
        async_add_entities([CheryCheckinButton(entry.runtime_data)])

class CheryCheckinButton(VehicleEntity, ButtonEntity):
    _attr_name = "每日签到"
    _attr_icon = "mdi:calendar-check"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator):
        super().__init__(coordinator, "chery_checkin")

    @property
    def available(self):
        return True

    @property
    def extra_state_attributes(self):
        return local_result(self.coordinator.entry)

    async def async_press(self):
        result = await run_checkin(self.coordinator)
        if not result.accepted:
            raise HomeAssistantError(result.status)

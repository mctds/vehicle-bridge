"""Optional, disabled-by-default 09:00 China-time check-in."""
import logging
from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.event import async_track_utc_time_change
from .entity import VehicleEntity
from .chery_checkin import change_settings, local_result, run_checkin

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass, entry, async_add_entities):
    if entry.data.get("mode") != "chery_sdk":
        return
    coordinator = entry.runtime_data
    async_add_entities([CheryCheckinAuto(coordinator)])

    async def daily(_now):
        if entry.data.get("checkin_auto") is True:
            result = await run_checkin(coordinator, automatic=True)
            if not result.accepted:
                _LOGGER.debug("奇瑞每日签到未执行或未确认")
    # 01:00 UTC = 09:00 Beijing, unlike host-dependent calendar dates.
    entry.async_on_unload(async_track_utc_time_change(hass, daily, hour=1, minute=0, second=0))

class CheryCheckinAuto(VehicleEntity, SwitchEntity):
    _attr_name = "每日自动签到"
    _attr_icon = "mdi:calendar-sync"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator):
        super().__init__(coordinator, "chery_checkin_auto")

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.coordinator.entry.data.get("checkin_auto") is True

    @property
    def extra_state_attributes(self):
        return {**local_result(self.coordinator.entry), "schedule": "每天北京时间09:00"}

    async def async_turn_on(self, **kwargs):
        if self.coordinator.entry.data.get("checkin_validated") is not True:
            raise HomeAssistantError("先手动签到并在官方 App 确认成功，再开启自动签到")
        change_settings(self.coordinator, checkin_auto=True)

    async def async_turn_off(self, **kwargs):
        change_settings(self.coordinator, checkin_auto=False)

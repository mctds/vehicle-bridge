"""One async coordinator per vehicle, no MQTT or background server."""
from datetime import datetime, timedelta, timezone
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DEFAULT_INTERVAL, MIN_INTERVAL
from .model import DEMO, decode, decode_chery_sdk, number
from .chery_sdk import query_chery_sdk
from .transport import NetworkError, Rejected, TooMany, query

_LOGGER = logging.getLogger(__name__)

class VehicleCoordinator(DataUpdateCoordinator):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        self.entry = entry
        self.brand = entry.data["brand"]
        self.demo = entry.data["mode"] == "demo"
        legacy_location = "wgs84" if entry.options.get("verified_wgs84", entry.data.get("verified_wgs84", False)) is True else "off"
        self.coordinate_mode = entry.options.get("coordinate_mode", legacy_location) if entry.data["mode"] == "chery_sdk" else legacy_location
        self.location = not self.demo and self.brand == "chery" and self.coordinate_mode in ("gcj02", "wgs84")
        self.chery_coordinate_sample = None
        self.chery_online_code = None
        interval = max(MIN_INTERVAL, min(1440, int(entry.options.get("interval", entry.data.get("interval", DEFAULT_INTERVAL)))))
        self.interval_seconds = interval * 60
        super().__init__(hass, _LOGGER, name="Vehicle Bridge", config_entry=entry,
                         update_interval=timedelta(minutes=interval))

    def _save(self, **changes):
        self.hass.config_entries.async_update_entry(self.entry, data={**self.entry.data, **changes})

    async def _async_update_data(self):
        if self.demo:
            return decode(self.brand, DEMO[self.brand])
        data = self.entry.data
        if data.get("paused"):
            raise UpdateFailed("授权已停止，请在集成菜单重新配置。")
        now = datetime.now(timezone.utc).timestamp()
        if data.get("retry_after", 0) > now:
            raise UpdateFailed("车企限流，等待冷却时间结束。")
        if data.get("last_attempt", 0) + self.interval_seconds > now:
            if self.last_update_success and self.data:
                return self.data
            raise UpdateFailed("最小查询间隔内，等待下一次刷新。")
        # HA 的手动刷新和 Core 重启也不能绕过请求频率限制。
        self._save(last_attempt=now)
        try:
            if data["mode"] == "chery_sdk":
                try:
                    response = await self.hass.async_add_executor_job(query_chery_sdk, data["session"], data["vin"], data["protocol"])
                except Exception:
                    raise Rejected("SDK 载入或来源核验失败") from None
                if response.session and response.session != data["session"]:
                    self._save(session=response.session)
                if response.error:
                    raise response.error
                result = decode_chery_sdk(response.state, location=self.location, protocol=data["protocol"], coordinate=self.coordinate_mode, online_encoding=self.entry.options.get("online_encoding", "unverified"))
                # Private in-memory preview for location verification in HA's
                # options dialog only; not persisted, logged or exported.
                lat = number(response.state.get("lat"), -90, 90, 6)
                lon = number(response.state.get("lon"), -180, 180, 6)
                self.chery_coordinate_sample = (lat, lon) if lat not in (None, 0) and lon not in (None, 0) else None
                online = response.state.get("online")
                self.chery_online_code = str(online) if type(online) in (str, int) and str(online) in ("0", "1") else None
            else:
                payload = await self.hass.async_add_executor_job(query, self.brand, data["request"])
                if ("code" if self.brand == "geely" else "resultCode") not in payload:
                    raise Rejected("缺少已知响应状态码")
                result = decode(self.brand, payload, location=self.location,
                                coordinate="wgs84" if self.location else "unknown")
        except TooMany:
            self._save(retry_after=now + 3600)
            raise UpdateFailed("车企限流，至少暂停一小时。") from None
        except (Rejected, ValueError, KeyError):
            self._save(paused=True)
            raise UpdateFailed("授权或数据结构不匹配，读取已停止；请重新配置。") from None
        except NetworkError:
            raise UpdateFailed("网络或证书异常，等待下一次刷新。") from None
        return result

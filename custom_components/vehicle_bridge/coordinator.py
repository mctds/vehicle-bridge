"""One async coordinator per vehicle, no MQTT or background server."""
from datetime import datetime, timedelta, timezone
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DEFAULT_INTERVAL, MIN_INTERVAL, DEBUG_INTERVAL, DEBUG_DURATION
from .model import CHERY_APP_FIELDS, GEELY_APP_FIELDS, DEMO, decode, decode_chery_sdk, decode_geely_sdk, number
from .chery_sdk import query_chery_sdk
from .geely_sdk import poll_geely, GeelyError
from .transport import NetworkError, Rejected, TooMany, query

_LOGGER = logging.getLogger(__name__)

class VehicleCoordinator(DataUpdateCoordinator):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        self.entry = entry
        self.brand = entry.data["brand"]
        self.demo = entry.data["mode"] == "demo"
        self.sdk_mode = entry.data["mode"] in ("chery_sdk","geely_sdk")
        self.app_fields = CHERY_APP_FIELDS if self.brand=="chery" else GEELY_APP_FIELDS
        legacy_location = "wgs84" if entry.options.get("verified_wgs84", entry.data.get("verified_wgs84", False)) is True else "off"
        self.coordinate_mode = entry.options.get("coordinate_mode", entry.data.get("coordinate_mode", legacy_location)) if entry.data["mode"] == "chery_sdk" else legacy_location
        self.location = not self.demo and self.brand == "chery" and self.coordinate_mode in ("gcj02", "wgs84")
        self.chery_coordinate_sample = None
        self.chery_online_code = None
        self.status = "等待首次查询"
        self.snapshot_cached = False
        self.online_encoding = entry.options.get("online_encoding", entry.data.get("online_encoding", "unverified"))
        interval = max(MIN_INTERVAL, min(1440, int(entry.options.get("interval", entry.data.get("interval", DEFAULT_INTERVAL)))))
        self.normal_seconds = interval * 60
        self.interval_seconds = self.normal_seconds
        super().__init__(hass, _LOGGER, name="Vehicle Bridge", config_entry=entry,
                         update_interval=timedelta(minutes=interval))

    def _save(self, **changes):
        self.hass.config_entries.async_update_entry(self.entry, data={**self.entry.data, **changes})

    def _effective_interval(self, now):
        # Explicit, expiring debug opt-in only for Chery SDK. Regular/manual
        # modes remain >=30 minutes. Expiry is persisted across reload/reboot.
        deadline = self.entry.options.get("debug_until", self.entry.data.get("debug_until", 0))
        if self.sdk_mode and type(deadline) in (int, float) and now < deadline <= now + DEBUG_DURATION:
            return DEBUG_INTERVAL * 60
        return self.normal_seconds

    def _remember_snapshot(self, values):
        # Persist decoded results in HA locally. Never persist the raw OEM
        # payload, raw coordinate sample or credentials in the snapshot.
        permitted = self.app_fields.keys() | {"fetched_time"}
        snapshot = {k: v for k, v in values.items() if k in permitted}
        if self.location and "position" in values:
            snapshot["position"] = values["position"]
        self._save(last_snapshot={"values": snapshot, "coordinate_mode": self.coordinate_mode,
                                  "online_encoding": self.online_encoding})

    def _cached(self, reason):
        self.status = reason
        self.snapshot_cached = True
        if self.sdk_mode:
            saved = self.entry.data.get("last_snapshot", {})
            values = saved.get("values") if isinstance(saved, dict) else None
            if isinstance(values, dict) and values.get("fetched_time"):
                result = {k: v for k, v in values.items() if k in self.app_fields or k == "fetched_time"}
                if saved.get("online_encoding") != self.online_encoding:
                    result.pop("online", None)
                if self.location and saved.get("coordinate_mode") == self.coordinate_mode and isinstance(values.get("position"), dict):
                    result["position"] = values["position"]
                self.status = f"{reason} · 上次有效快照"
                return result
        # Preserve old behaviour for other modes and no-cache first use.
        self.snapshot_cached = False
        raise UpdateFailed(reason) from None

    async def _async_update_data(self):
        if self.demo:
            return decode(self.brand, DEMO[self.brand])
        data = self.entry.data
        now = datetime.now(timezone.utc).timestamp()
        self.interval_seconds = self._effective_interval(now)
        self.update_interval = timedelta(seconds=self.interval_seconds)
        if data.get("paused"):
            return self._cached("授权暂停，需重新配置")
        if data.get("retry_after", 0) > now:
            self.update_interval = timedelta(seconds=max(1, data["retry_after"]-now))
            return self._cached("车企限流，等待冷却")
        due = data.get("last_attempt", 0) + self.interval_seconds
        if due > now:
            self.update_interval = timedelta(seconds=max(1, due-now))
            if self.sdk_mode:
                return self._cached("查询冷却中")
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
                result = decode_chery_sdk(response.state, location=self.location, protocol=data["protocol"], coordinate=self.coordinate_mode, online_encoding=self.online_encoding)
                # Private in-memory preview for location verification in HA's
                # options dialog only; not persisted, logged or exported.
                lat = number(response.state.get("lat"), -90, 90, 6)
                lon = number(response.state.get("lon"), -180, 180, 6)
                self.chery_coordinate_sample = (lat, lon) if lat not in (None, 0) and lon not in (None, 0) else None
                online = response.state.get("online")
                self.chery_online_code = str(online) if type(online) in (str, int) and str(online) in ("0", "1") else None
            elif data["mode"]=="geely_sdk":
                response=await self.hass.async_add_executor_job(poll_geely,data["parameters"],data["device"],data["session"],data["vin"])
                if response.session and response.session!=data["session"]:
                    self._save(session=response.session)
                if response.error: raise response.error
                result=decode_geely_sdk(response.state)
            else:
                payload = await self.hass.async_add_executor_job(query, self.brand, data["request"])
                if ("code" if self.brand == "geely" else "resultCode") not in payload:
                    raise Rejected("缺少已知响应状态码")
                result = decode(self.brand, payload, location=self.location,
                                coordinate="wgs84" if self.location else "unknown")
        except TooMany:
            self._save(retry_after=now + 3600)
            self.update_interval = timedelta(hours=1)
            return self._cached("车企限流，至少暂停一小时")
        except GeelyError as e:
            self._save(paused=True)
            return self._cached(f"吉利银河读取暂停（{e.stage} / {e.code}）")
        except (Rejected, ValueError, KeyError):
            self._save(paused=True)
            return self._cached("授权或数据结构不匹配，读取已暂停")
        except NetworkError:
            return self._cached("网络或证书异常，等待下一次刷新")
        if self.sdk_mode:
            self._remember_snapshot(result)
        self.status = "成功读取云端快照"
        self.snapshot_cached = False
        return result

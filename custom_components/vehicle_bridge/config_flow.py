"""Native setup; never sends credentials until the owner selects live mode."""
import re
import time

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector, NumberSelector, NumberSelectorConfig, NumberSelectorMode,
    SelectSelector, SelectSelectorConfig, SelectSelectorMode, SelectOptionDict,
    TextSelector, TextSelectorConfig, TextSelectorType,
)

from .const import BRANDS, DEFAULT_INTERVAL, DOMAIN
from .transport import loads, validate, Rejected, TooMany, NetworkError
from .chery_sdk import login_chery, CheryAuthError, UnsupportedVehicle

class VehicleBridgeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return VehicleBridgeOptionsFlow()

    def __init__(self):
        self._selection = {}
        self._editing = None
        self._account = None

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            self._selection = {"brand": user_input["brand"], "mode": user_input["mode"]}
            identity = f"{user_input['brand']}_{user_input['mode']}"
            if self._editing and self._editing.unique_id != identity:
                return self.async_abort(reason="wrong_vehicle")
            if any(e.unique_id == identity and (not self._editing or e.entry_id != self._editing.entry_id) for e in self._async_current_entries()):
                return self.async_abort(reason="already_configured")
            if user_input["mode"] == "chery_sdk":
                if user_input["brand"] != "chery":
                    return self.async_abort(reason="chery_only")
                if any(e.unique_id == "chery_live" for e in self._async_current_entries()):
                    return self.async_abort(reason="duplicate_real_vehicle")
                return await self.async_step_chery_account()
            if user_input["brand"] == "chery" and user_input["mode"] == "live" and any(e.unique_id == "chery_chery_sdk" for e in self._async_current_entries()):
                return self.async_abort(reason="duplicate_real_vehicle")
            if user_input["mode"] == "demo":
                return await self._finish({**self._selection, "interval": DEFAULT_INTERVAL})
            return await self.async_step_authorized_query()
        defaults = self._editing.data if self._editing else {}
        schema = vol.Schema({
            vol.Required("brand", default=defaults.get("brand", "geely")):
                SelectSelector(SelectSelectorConfig(options=list(BRANDS), translation_key="brand", mode=SelectSelectorMode.DROPDOWN)),
            vol.Required("mode", default=defaults.get("mode", "demo")):
                SelectSelector(SelectSelectorConfig(options=[SelectOptionDict(value="demo", label="离线演示（不访问车辆）"), SelectOptionDict(value="live", label="授权只读查询"), SelectOptionDict(value="chery_sdk", label="奇瑞汽车 App 账号登录")], mode=SelectSelectorMode.DROPDOWN)),
        })
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_authorized_query(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                raw = user_input["request"]
                if not isinstance(raw, str) or len(raw) > 150000:
                    raise ValueError
                request = validate(self._selection["brand"], loads(raw))
            except (ValueError, TypeError, KeyError):
                errors["request"] = "invalid_request"
            else:
                return await self._finish({**self._selection, "request": request,
                                     "interval": int(user_input["interval"]),
                                     "verified_wgs84": bool(user_input.get("verified_wgs84", False)),
                                     "paused": False, "retry_after": 0,
                                     "last_attempt": self._editing.data.get("last_attempt", 0) if self._editing else 0})
        fields = {
            vol.Required("request"): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Required("interval", default=DEFAULT_INTERVAL): NumberSelector(NumberSelectorConfig(min=30, max=1440, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="min")),
        }
        if self._selection["brand"] == "chery":
            fields[vol.Optional("verified_wgs84", default=False)] = BooleanSelector()
        return self.async_show_form(step_id="authorized_query", data_schema=vol.Schema(fields), errors=errors)

    async def async_step_chery_account(self, user_input=None):
        errors = {}
        if user_input is not None:
            phone = str(user_input.get("phone", "")).strip()
            password = user_input.get("password")
            if not re.fullmatch(r"[0-9]{11}", phone):
                errors["phone"] = "invalid_phone"
            elif not isinstance(password, str) or not 1 <= len(password) <= 128:
                errors["password"] = "invalid_password"
            else:
                now = time.monotonic()
                history = self.hass.data.setdefault(DOMAIN + "_login_budget", [])
                history[:] = [t for t in history if now - t < 600]
                if len(history) >= 3 or any(now - t < 60 for t in history):
                    errors["base"] = "login_cooldown"
                else:
                    history.append(now)
                    previous = self._editing.data.get("session", {}) if self._editing else {}
                    try:
                        self._account = await self.hass.async_add_executor_job(
                            login_chery, phone, password, previous.get("device_id"))
                    except UnsupportedVehicle:
                        return self.async_abort(reason="unsupported_chery_vehicle")
                    except CheryAuthError as error:
                        return self.async_abort(reason="chery_auth_failed", description_placeholders={"code": error.code or "—"})
                    except TooMany:
                        return self.async_abort(reason="chery_rate_limit")
                    except NetworkError:
                        return self.async_abort(reason="chery_network_failed")
                    except (Rejected, ValueError, TypeError, KeyError):
                        return self.async_abort(reason="chery_sdk_failed")
                    except Exception:
                        # SDK import/provenance mismatch must never log a traceback with account data.
                        return self.async_abort(reason="chery_sdk_failed")
                    else:
                        return await self.async_step_chery_vehicle()
                    finally:
                        # Password is never copied to self, HA entry data, or the cache.
                        password = None
        return self.async_show_form(step_id="chery_account", data_schema=vol.Schema({
            vol.Required("phone"): TextSelector(TextSelectorConfig()),
            vol.Required("password"): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
        }), errors=errors)

    async def async_step_chery_vehicle(self, user_input=None):
        errors = {}
        cars = self._account.vehicles
        if user_input is not None:
            try:
                idx = int(user_input["vehicle"])
                if idx < 0:
                    raise ValueError
                car = cars[idx]
            except (KeyError, ValueError, IndexError, TypeError):
                errors["vehicle"] = "invalid_vehicle"
            else:
                if self._editing and self._editing.data.get("vin") != car["vin"]:
                    return self.async_abort(reason="wrong_vehicle")
                previous = self._editing.data if self._editing else {}
                return await self._finish({**self._selection, "vin": car["vin"], "protocol": car["platform"],
                    "session": self._account.session, "interval": int(user_input.get("interval", DEFAULT_INTERVAL)),
                    "verified_wgs84": bool(user_input.get("verified_wgs84", False)), "paused": False,
                    "last_attempt": previous.get("last_attempt", 0), "retry_after": previous.get("retry_after", 0)})
        choices = [SelectOptionDict(value=str(i), label=f"VIN ****{car['vin'][-4:]} · {'NTSP' if car['platform'] == '0' else 'DTSP'}") for i, car in enumerate(cars)]
        return self.async_show_form(step_id="chery_vehicle", data_schema=vol.Schema({
            vol.Required("vehicle", default="0" if len(cars) == 1 else vol.UNDEFINED): SelectSelector(SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)),
            vol.Required("interval", default=DEFAULT_INTERVAL): NumberSelector(NumberSelectorConfig(min=30, max=1440, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="min")),
            vol.Optional("verified_wgs84", default=False): BooleanSelector(),
        }), errors=errors)

    async def async_step_reconfigure(self, user_input=None):
        self._editing = self._get_reconfigure_entry()
        return await self.async_step_user(user_input)

    async def _finish(self, data):
        # Prevent identical snapshots from being polled by multiple config entries.
        # Only one entry per brand and mode, so IDs contain no VIN or token.
        identity = f"{data['brand']}_{data['mode']}"
        for entry in self._async_current_entries():
            if entry.unique_id == identity and (not self._editing or entry.entry_id != self._editing.entry_id):
                return self.async_abort(reason="already_configured")
        title = BRANDS[data["brand"]] + ("（演示）" if data["mode"] == "demo" else "（奇瑞汽车云端只读）" if data["mode"] == "chery_sdk" else "（只读）")
        if self._editing:
            if self._editing.unique_id != identity:
                return self.async_abort(reason="wrong_vehicle")
            # Complete replacement so old sensitive queries are removed, not merged.
            return self.async_update_reload_and_abort(self._editing, data=data, title=title)
        # HA's standard unique ID reservation also prevents concurrent duplicates.
        await self.async_set_unique_id(identity)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=title, data=data)


class VehicleBridgeOptionsFlow(config_entries.OptionsFlowWithReload):
    """Adjust existing vehicle without requesting credentials again."""
    async def async_step_init(self, user_input=None):
        entry = self.config_entry
        if entry.data["mode"] == "demo":
            return self.async_abort(reason="demo_options_unavailable")
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        fields = {
            vol.Required("interval", default=entry.options.get("interval", entry.data.get("interval", DEFAULT_INTERVAL))):
                NumberSelector(NumberSelectorConfig(min=30, max=1440, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="min")),
        }
        if entry.data["mode"] == "chery_sdk":
            legacy_location = "wgs84" if entry.options.get("verified_wgs84", entry.data.get("verified_wgs84", False)) else "off"
            fields[vol.Required("coordinate_mode", default=entry.options.get("coordinate_mode", legacy_location))] = SelectSelector(SelectSelectorConfig(
                options=[SelectOptionDict(value="off", label="关闭定位"), SelectOptionDict(value="gcj02", label="高德 GCJ-02（DTSP 建议核对）"), SelectOptionDict(value="wgs84", label="GPS WGS84")], mode=SelectSelectorMode.DROPDOWN))
            if entry.data.get("protocol") == "1":
                fields[vol.Required("online_encoding", default=entry.options.get("online_encoding", "unverified"))] = SelectSelector(SelectSelectorConfig(
                    options=[SelectOptionDict(value="unverified", label="未核实（不猜测）"), SelectOptionDict(value="0_offline", label="0=离线，1=在线"), SelectOptionDict(value="0_online", label="0=在线，1=离线")], mode=SelectSelectorMode.DROPDOWN))
        elif entry.data["brand"] == "chery":
            fields[vol.Optional("verified_wgs84", default=entry.options.get("verified_wgs84", entry.data.get("verified_wgs84", False)))] = BooleanSelector()
        sample = getattr(getattr(entry, "runtime_data", None), "chery_coordinate_sample", None)
        sample_text = f"{sample[0]:.6f}, {sample[1]:.6f}" if sample else "—"
        code = getattr(getattr(entry, "runtime_data", None), "chery_online_code", None)
        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields),
                                    description_placeholders={"coordinate_sample": sample_text, "online_code": code if code is not None else "—"})

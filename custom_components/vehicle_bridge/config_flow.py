"""Native setup; never sends credentials until the owner selects live mode."""
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.selector import (
    BooleanSelector, NumberSelector, NumberSelectorConfig, NumberSelectorMode,
    SelectSelector, SelectSelectorConfig, SelectSelectorMode,
    TextSelector, TextSelectorConfig, TextSelectorType,
)

from .const import BRANDS, DEFAULT_INTERVAL, DOMAIN
from .transport import loads, validate

class VehicleBridgeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self):
        self._selection = {}
        self._editing = None

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            self._selection = {"brand": user_input["brand"], "mode": user_input["mode"]}
            if user_input["mode"] == "demo":
                return await self._finish({**self._selection, "interval": DEFAULT_INTERVAL})
            return await self.async_step_authorized_query()
        defaults = self._editing.data if self._editing else {}
        schema = vol.Schema({
            vol.Required("brand", default=defaults.get("brand", "geely")):
                SelectSelector(SelectSelectorConfig(options=list(BRANDS), translation_key="brand", mode=SelectSelectorMode.DROPDOWN)),
            vol.Required("mode", default=defaults.get("mode", "demo")):
                SelectSelector(SelectSelectorConfig(options=["demo", "live"], translation_key="mode", mode=SelectSelectorMode.DROPDOWN)),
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
        title = BRANDS[data["brand"]] + ("（演示）" if data["mode"] == "demo" else "（只读）")
        if self._editing:
            if self._editing.unique_id != identity:
                return self.async_abort(reason="wrong_vehicle")
            # Complete replacement so old sensitive queries are removed, not merged.
            return self.async_update_reload_and_abort(self._editing, data=data, title=title)
        # HA's standard unique ID reservation also prevents concurrent duplicates.
        await self.async_set_unique_id(identity)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=title, data=data)

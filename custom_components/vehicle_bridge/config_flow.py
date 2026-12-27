"""Native setup; never sends credentials until the owner selects live mode."""
import re
import logging
import time
import uuid

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.network import get_url, NoURLAvailableError
from homeassistant.helpers.selector import (
    BooleanSelector, NumberSelector, NumberSelectorConfig, NumberSelectorMode,
    SelectSelector, SelectSelectorConfig, SelectSelectorMode, SelectOptionDict,
    TextSelector, TextSelectorConfig, TextSelectorType,
)

from .const import BRANDS, DEFAULT_INTERVAL, DOMAIN, DEBUG_DURATION
from .transport import loads, validate, Rejected, TooMany, NetworkError
from .chery_sdk import login_chery, CheryAuthError, UnsupportedVehicle
from .geely_sdk import GeelyClient, GeelyError, load_parameters, EVSE_PROFILE
from .geely_captcha import new_challenge, consume, challenge_exists, ROOT

_LOGGER=logging.getLogger(__name__)

def coordinate_selector():
    return SelectSelector(SelectSelectorConfig(options=[
        SelectOptionDict(value="off", label="关闭定位"),
        SelectOptionDict(value="gcj02", label="高德 GCJ-02（DTSP 建议核对）"),
        SelectOptionDict(value="wgs84", label="GPS WGS84")], mode=SelectSelectorMode.DROPDOWN))

def online_selector():
    return SelectSelector(SelectSelectorConfig(options=[
        SelectOptionDict(value="unverified", label="未核实（不猜测）"),
        SelectOptionDict(value="0_offline", label="0=离线，1=在线"),
        SelectOptionDict(value="0_online", label="0=在线，1=离线")], mode=SelectSelectorMode.DROPDOWN))

def debug_deadline(enabled, previous=0):
    now = time.time()
    if not enabled:
        return 0
    if type(previous) in (int, float) and now < previous <= now + DEBUG_DURATION:
        return previous
    return now + DEBUG_DURATION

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
        self._geely_params = None
        self._geely_device = None
        self._geely_phone = None
        self._geely_captcha_id = None
        self._geely_challenge = None
        self._geely_captcha_url = None
        self._geely_proof = None
        self._geely_certify = None
        self._geely_session = None
        self._geely_cars = []
        self._geely_sms_deadline = 0

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            self._selection = {"brand": user_input["brand"], "mode": user_input["mode"]}
            identity = f"{user_input['brand']}_{user_input['mode']}"
            if self._editing and self._editing.unique_id != identity:
                return self.async_abort(reason="wrong_vehicle")
            if any(e.unique_id == identity and (not self._editing or e.entry_id != self._editing.entry_id) for e in self._async_current_entries()):
                return self.async_abort(reason="already_configured")
            if user_input["mode"] == "geely_sdk":
                if user_input["brand"] != "geely":
                    return self.async_abort(reason="geely_only")
                if any(e.unique_id == "geely_live" for e in self._async_current_entries()):
                    return self.async_abort(reason="duplicate_real_vehicle")
                return await self.async_step_geely_account()
            if user_input["brand"]=="geely" and user_input["mode"]=="live" and any(e.unique_id=="geely_geely_sdk" for e in self._async_current_entries()):
                return self.async_abort(reason="duplicate_real_vehicle")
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
                SelectSelector(SelectSelectorConfig(options=[SelectOptionDict(value="demo", label="离线演示（不访问车辆）"), SelectOptionDict(value="live", label="授权只读查询"), SelectOptionDict(value="chery_sdk", label="奇瑞汽车 App 账号登录"), SelectOptionDict(value="geely_sdk", label="吉利银河 App 短信登录（实验）")], mode=SelectSelectorMode.DROPDOWN)),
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
                    "coordinate_mode": user_input.get("coordinate_mode", "off"),
                    "online_encoding": user_input.get("online_encoding", "unverified") if car["platform"]=="1" else "unverified",
                    "debug_until": debug_deadline(user_input.get("debug_enabled", False), self._editing.options.get("debug_until", previous.get("debug_until",0)) if self._editing else 0),
                    "paused": False, "last_snapshot": previous.get("last_snapshot", {}),
                    "last_attempt": previous.get("last_attempt", 0), "retry_after": previous.get("retry_after", 0)})
        choices = [SelectOptionDict(value=str(i), label=f"VIN ****{car['vin'][-4:]} · {'NTSP' if car['platform'] == '0' else 'DTSP'}") for i, car in enumerate(cars)]
        defaults = {**self._editing.data, **self._editing.options} if self._editing else {}
        legacy_mode = "wgs84" if defaults.get("verified_wgs84") else "off"
        fields = {
            vol.Required("vehicle", default="0" if len(cars) == 1 else vol.UNDEFINED): SelectSelector(SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)),
            vol.Required("interval", default=defaults.get("interval", DEFAULT_INTERVAL)): NumberSelector(NumberSelectorConfig(min=30, max=1440, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="min")),
            vol.Optional("coordinate_mode", default=defaults.get("coordinate_mode", legacy_mode)): coordinate_selector(),
            vol.Optional("debug_enabled", default=defaults.get("debug_until", 0)>time.time()): BooleanSelector(),
        }
        if any(car["platform"] == "1" for car in cars):
            fields[vol.Optional("online_encoding", default=defaults.get("online_encoding", "unverified"))] = online_selector()
        return self.async_show_form(step_id="chery_vehicle", data_schema=vol.Schema(fields), errors=errors)

    def _geely_error(self,e):
        # A stable safe identifier is visible even when HA caches outdated
        # translations. Log only the controlled stage and response code,
        # never exception repr, headers, URLs, OTP, or response payload.
        stage=e.stage
        code=e.code
        _LOGGER.warning("吉利银河流程失败：stage=%s code=%s",stage,code)
        if stage=="mobileCodeLogin" and e.diagnostic:
            # Redacted vendor message, shown only as plain-text local label.
            # which remains readable even if frontend translations are stale.
            label=f"{stage} / {code}｜{e.diagnostic}"
            return self.async_show_form(step_id="geely_failure",data_schema=vol.Schema({
                vol.Required("diagnostic",default="done"):SelectSelector(SelectSelectorConfig(
                    options=[SelectOptionDict(value="done",label=label)],mode=SelectSelectorMode.LIST)),
            }))
        return self.async_abort(reason=f"geely_failed_{stage}_{code}",description_placeholders={"stage":stage,"code":code})

    async def async_step_geely_failure(self,user_input=None):
        # Closing this page never sends a network request or restarts login.
        return self.async_abort(reason="geely_diagnostic_done")

    async def async_step_geely_account(self, user_input=None):
        errors={}
        if user_input is not None:
            phone=str(user_input.get("phone","")).strip()
            if not re.fullmatch(r"1[0-9]{10}",phone):
                errors["phone"]="invalid_phone"
            elif not user_input.get("approve_source",False):
                errors["approve_source"]="source_consent"
            else:
                now=time.monotonic()
                history=self.hass.data.setdefault(DOMAIN+"_geely_login_budget",[])
                history[:]=[t for t in history if now-t<600]
                if len(history)>=3 or any(now-t<60 for t in history):
                    errors["base"]="login_cooldown"
                else:
                    history.append(now)
                    previous=self._editing.data if self._editing else {}
                    self._geely_device=previous.get("device") or uuid.uuid4().hex
                    self._geely_phone=phone
                    try:
                        self._geely_params=await self.hass.async_add_executor_job(load_parameters)
                        def get_captcha_config():
                            self._geely_client=GeelyClient(self._geely_params,self._geely_device)
                            return self._geely_client.captcha_config()
                        self._geely_captcha_id=await self.hass.async_add_executor_job(get_captcha_config)
                        self._geely_challenge=new_challenge(self.hass,self._geely_captcha_id,self.flow_id)
                        try:
                            base=get_url(self.hass,prefer_external=False,allow_ip=True,require_current_request=True)
                        except NoURLAvailableError:
                            base=get_url(self.hass,prefer_external=False,allow_ip=True)
                        self._geely_captcha_url=base.rstrip("/") + ROOT + "/" + self._geely_challenge
                    except GeelyError as e:
                        return self._geely_error(e)
                    except TooMany:
                        return self.async_abort(reason="geely_rate_limit")
                    except NoURLAvailableError:
                        return self.async_abort(reason="geely_url_unavailable")
                    except (NetworkError,Rejected,ValueError,KeyError):
                        return self.async_abort(reason="geely_source_or_network")
                    return await self.async_step_geely_captcha()
        return self.async_show_form(step_id="geely_account",data_schema=vol.Schema({
            vol.Required("phone"): TextSelector(TextSelectorConfig()),
            vol.Required("approve_source",default=False):BooleanSelector(),
        }),errors=errors)

    async def async_step_geely_captcha(self,user_input=None):
        # Native HA external step always supplies the browser-open button,
        # independent of a cached translation or missing Markdown link.
        proof=consume(self.hass,self._geely_challenge)
        if proof is not None:
            self._geely_proof=proof
            return self.async_external_step_done(next_step_id="geely_sms_prepare")
        if not challenge_exists(self.hass,self._geely_challenge):
            return self.async_external_step_done(next_step_id="geely_sms_prepare")
        return self.async_external_step(step_id="geely_captcha",url=self._geely_captcha_url)

    async def async_step_geely_sms_prepare(self,user_input=None):
        proof=self._geely_proof
        self._geely_proof=None
        if proof is None:
            return self.async_abort(reason="geely_captcha_expired")
        try:
            def validate_and_send():
                return self._geely_client.send_sms(self._geely_phone,self._geely_captcha_id,proof)
            self._geely_certify=await self.hass.async_add_executor_job(validate_and_send)
            self._geely_sms_deadline=time.monotonic()+300
        except GeelyError as e:
            return self._geely_error(e)
        except TooMany:
            return self.async_abort(reason="geely_rate_limit")
        except (NetworkError,Rejected):
            return self.async_abort(reason="geely_source_or_network")
        return await self.async_step_geely_sms()

    async def async_step_geely_sms(self,user_input=None):
        errors={}
        if time.monotonic()>self._geely_sms_deadline:
            return self.async_abort(reason="geely_sms_expired")
        if user_input is not None:
            code=str(user_input.get("sms_code","")).strip()
            if not re.fullmatch(r"[0-9]{6}",code):
                errors["sms_code"]="invalid_sms"
            else:
                # Single real SMS submission, no automatic retry.
                self._geely_sms_deadline=0
                try:
                    def login_and_list():
                        client=self._geely_client
                        client.login(self._geely_phone,code,self._geely_certify)
                        # The reference Android integration refreshes the
                        # center token immediately after SMS before querying VC.
                        # One ordinary refresh, no repeated login or retries.
                        if self._geely_params.get("profile")!=EVSE_PROFILE:
                            client.refresh()
                        cars=client.vehicles()
                        return client.session,cars
                    self._geely_session,self._geely_cars=await self.hass.async_add_executor_job(login_and_list)
                except GeelyError as e:
                    return self._geely_error(e)
                except TooMany:
                    return self.async_abort(reason="geely_rate_limit")
                except (NetworkError,Rejected):
                    _LOGGER.warning("吉利银河短信/令牌/车辆发现阶段网络或协议错误（无敏感内容）")
                    return self.async_abort(reason="geely_source_or_network")
                except Exception:
                    return self._geely_error(GeelyError("internal"))
                finally:
                    code=None
                    self._geely_certify=None
                    self._geely_phone=None
                    self._geely_client=None
                return await self.async_step_geely_vehicle()
        return self.async_show_form(step_id="geely_sms",data_schema=vol.Schema({
            vol.Required("sms_code"):TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
        }),errors=errors)

    async def async_step_geely_vehicle(self,user_input=None):
        cars=self._geely_cars
        if user_input is not None:
            try:
                index=int(user_input["vehicle"])
                if index<0 or index>=len(cars): raise ValueError
                vin=cars[index]
            except (KeyError,ValueError,TypeError):
                return self.async_abort(reason="wrong_vehicle")
            if self._editing and self._editing.data.get("vin")!=vin:
                return self.async_abort(reason="wrong_vehicle")
            prior=self._editing.data if self._editing else {}
            return await self._finish({**self._selection,"vin":vin,"session":self._geely_session,
                "parameters":self._geely_params,"device":self._geely_device,
                "interval":int(user_input.get("interval",DEFAULT_INTERVAL)),
                "debug_until":debug_deadline(user_input.get("debug_enabled",False),prior.get("debug_until",0)),
                "last_attempt":prior.get("last_attempt",0),"retry_after":prior.get("retry_after",0),
                "last_snapshot":prior.get("last_snapshot",{}),"paused":False})
        return self.async_show_form(step_id="geely_vehicle",data_schema=vol.Schema({
            vol.Required("vehicle",default="0" if len(cars)==1 else vol.UNDEFINED):
                SelectSelector(SelectSelectorConfig(options=[SelectOptionDict(value=str(i),label=f"VIN ****{v[-4:]}") for i,v in enumerate(cars)],mode=SelectSelectorMode.DROPDOWN)),
            vol.Required("interval",default=DEFAULT_INTERVAL):NumberSelector(NumberSelectorConfig(min=30,max=1440,step=1,mode=NumberSelectorMode.BOX,unit_of_measurement="min")),
            vol.Optional("debug_enabled",default=False):BooleanSelector(),
        }))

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
        title = BRANDS[data["brand"]] + ("（演示）" if data["mode"] == "demo" else "（奇瑞汽车云端只读）" if data["mode"] == "chery_sdk" else "（吉利银河云端只读）" if data["mode"] == "geely_sdk" else "（只读）")
        if self._editing:
            if self._editing.unique_id != identity:
                return self.async_abort(reason="wrong_vehicle")
            # Complete replacement so old sensitive queries are removed, not merged.
            if data["mode"] == "chery_sdk":
                opts = {**self._editing.options, **{k:data[k] for k in ("interval","coordinate_mode","online_encoding","debug_until")}}
                # Same verified account retains its explicit existing preference;
                # never infer opt-in from login or restore a disabled preference.
                old_session = self._editing.data.get("session", {})
                old_phone = old_session.get("phone")
                same_account = isinstance(old_phone, str) and bool(old_phone) and old_phone == data.get("session", {}).get("phone")
                prior = self._editing.data
                data.update(checkin_auto=same_account and prior.get("checkin_auto") is True and prior.get("checkin_validated") is True,
                    checkin_validated=same_account and prior.get("checkin_validated") is True,
                    checkin_day=prior.get("checkin_day") if same_account else None,
                    checkin_result=prior.get("checkin_result", "尚未签到") if same_account else "尚未签到")
                for key in ("checkin_auto_evaluated_at", "checkin_auto_evaluation_reason",
                            "checkin_auto_result", "checkin_auto_attempt_at"):
                    data[key] = prior.get(key) if same_account else None
                snapshot = data.get("last_snapshot", {})
                if isinstance(snapshot, dict) and isinstance(snapshot.get("values"), dict):
                    values = dict(snapshot["values"])
                    if snapshot.get("coordinate_mode") != data["coordinate_mode"] or data["coordinate_mode"] == "off":
                        values.pop("position", None)
                    if snapshot.get("online_encoding") != data["online_encoding"]:
                        values.pop("online", None)
                    data["last_snapshot"] = {**snapshot, "values":values}
                return self.async_update_reload_and_abort(self._editing, data=data, options=opts, title=title)
            if data["mode"]=="geely_sdk":
                return self.async_update_reload_and_abort(self._editing,data=data,options={**self._editing.options,"interval":data["interval"],"debug_until":data["debug_until"]},title=title)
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
            if entry.data["mode"]=="geely_sdk":
                previous=entry.options.get("debug_until",entry.data.get("debug_until",0))
                user_input={**user_input}
                user_input["debug_until"]=debug_deadline(user_input.pop("debug_enabled",False),previous)
            if entry.data["mode"] == "chery_sdk":
                previous = entry.options.get("debug_until", entry.data.get("debug_until", 0))
                user_input = {**user_input}
                user_input["debug_until"] = debug_deadline(user_input.pop("debug_enabled", False), previous)
                # Reuse the already-received preview when changing settings:
                # no new request and no persistent raw coordinates.
                coordinator = getattr(entry, "runtime_data", None)
                current = getattr(coordinator, "data", None)
                if isinstance(current, dict) and current.get("fetched_time"):
                    from .model import CHERY_APP_FIELDS
                    values = {k:v for k,v in current.items() if k in CHERY_APP_FIELDS or k=="fetched_time"}
                    point = getattr(coordinator, "chery_coordinate_sample", None)
                    mode = user_input.get("coordinate_mode", "off")
                    if point and mode in ("gcj02", "wgs84"):
                        if mode == "gcj02":
                            from .coordinate import gcj2wgs_exact
                            point=gcj2wgs_exact(*point)
                        values["position"]={"latitude": round(point[0],6), "longitude": round(point[1],6)}
                    elif mode != "off" and mode == getattr(coordinator,"coordinate_mode",None) and "position" in current:
                        values["position"]=current["position"]
                    code=getattr(coordinator,"chery_online_code",None)
                    encoding=user_input.get("online_encoding","unverified")
                    if code in ("0","1") and encoding in ("0_offline","0_online"):
                        values["online"]="在线" if code == ("1" if encoding=="0_offline" else "0") else "离线"
                    elif encoding != getattr(coordinator,"online_encoding","unverified"):
                        values.pop("online",None)
                    self.hass.config_entries.async_update_entry(entry,data={**entry.data,"last_snapshot":{
                        "values": values,"coordinate_mode":mode,"online_encoding":encoding}})
                elif user_input.get("coordinate_mode")=="off" and isinstance(entry.data.get("last_snapshot"),dict):
                    snapshot=entry.data["last_snapshot"]
                    values={k:v for k,v in snapshot.get("values",{}).items() if k!="position"}
                    self.hass.config_entries.async_update_entry(entry,data={**entry.data,"last_snapshot":{**snapshot,"values":values}})
            return self.async_create_entry(title="", data=user_input)
        fields = {
            vol.Required("interval", default=entry.options.get("interval", entry.data.get("interval", DEFAULT_INTERVAL))):
                NumberSelector(NumberSelectorConfig(min=30, max=1440, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="min")),
        }
        if entry.data["mode"] == "chery_sdk":
            legacy_location = "wgs84" if entry.options.get("verified_wgs84", entry.data.get("verified_wgs84", False)) else "off"
            fields[vol.Required("coordinate_mode", default=entry.options.get("coordinate_mode", entry.data.get("coordinate_mode", legacy_location)))] = coordinate_selector()
            if entry.data.get("protocol") == "1":
                fields[vol.Required("online_encoding", default=entry.options.get("online_encoding", entry.data.get("online_encoding","unverified")))] = online_selector()
            fields[vol.Optional("debug_enabled", default=entry.options.get("debug_until", entry.data.get("debug_until",0))>time.time())] = BooleanSelector()
        elif entry.data["mode"] == "geely_sdk":
            fields[vol.Optional("debug_enabled",default=entry.options.get("debug_until",entry.data.get("debug_until",0))>time.time())]=BooleanSelector()
        elif entry.data["brand"] == "chery":
            fields[vol.Optional("verified_wgs84", default=entry.options.get("verified_wgs84", entry.data.get("verified_wgs84", False)))] = BooleanSelector()
        sample = getattr(getattr(entry, "runtime_data", None), "chery_coordinate_sample", None)
        sample_text = f"{sample[0]:.6f}, {sample[1]:.6f}" if sample else "—"
        code = getattr(getattr(entry, "runtime_data", None), "chery_online_code", None)
        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields),
                                    description_placeholders={"coordinate_sample": sample_text, "online_code": code if code is not None else "—"})

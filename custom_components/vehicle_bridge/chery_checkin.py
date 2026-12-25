"""Optional Chery account daily check-in; no vehicle operation or new login.

Protocol reference (independent implementation): fmz200/wool_scripts,
Scripts/chery/cheryAppSignin.js (December 2026); reuse the pinned SDK's
standard app encryption. No reference script is imported or executed.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import base64
import math
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request

from homeassistant.core import callback

from .chery_sdk import _sdk, _filtered_cache
from .const import DOMAIN
from .transport import NoRedirect, loads

URL = "https://mobile-consumer-sapp.chery.cn/web/event/trigger"
ORIGIN = "https://hybrid-sapp.chery.cn"
CHINA = ZoneInfo("Asia/Shanghai")

@dataclass(frozen=True)
class CheckinResult:
    accepted: bool
    status: str

def sign_chery(session, *, opener=None):
    """One explicitly requested check-in, with the existing app account token.
    Never refresh, request SMS, log credentials, follow redirects, or retry.
    """
    try:
        _sdk()  # Verify exact installed package provenance.
        from chery_vehicle_sdk import Config
        from chery_vehicle_sdk.crypto import app_encrypt, compact
        from chery_vehicle_sdk.models import is_expired
        account = _filtered_cache(session)["app"]
        token = account.get("accessToken")
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32}", token):
            return CheckinResult(False, "签到会话格式未确认，未发送请求")
        expiry = account.get("expireAt")
        try:
            stamp = float(expiry)
            if not math.isfinite(stamp):
                raise ValueError
        except (TypeError, ValueError):
            try:
                candidate = datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
                if candidate.tzinfo is None:
                    raise ValueError
            except (TypeError, ValueError):
                return CheckinResult(False, "签到会话有效期未确认，未发送请求")
        if is_expired(expiry):
            return CheckinResult(False, "签到会话已过期，等待正常车况轮询")
        config = Config.bundled()
        if config.bff_base.rstrip("/") != urllib.parse.urlsplit(URL).scheme + "://" + urllib.parse.urlsplit(URL).netloc:
            return CheckinResult(False, "签到接口来源未确认")
        key = base64.b64decode(config.app_body_key_base64, validate=True)
        query = app_encrypt("access_token=" + token + "&", key)
        payload = app_encrypt(compact({"eventCode":"SJ10002"}), key).encode("ascii")
        request = urllib.request.Request(URL + "?" + urllib.parse.urlencode({"encryptParam":query}),
            data=payload, method="POST", headers={
            "Content-Type":"application/json", "Accept":"*/*", "Authorization":"Bearer "+token,
            "encryptflag":"true", "Accept-Language":"zh-CN,zh", "Origin":ORIGIN,
            "Referer":ORIGIN+"/", "User-Agent":"VehicleBridge/0.4.0b9"})
        network = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ssl.create_default_context()), NoRedirect())
        with network.open(request, timeout=20) as response:
            raw = response.read(65537)
            if not 200 <= response.status < 300 or len(raw) > 65536:
                return CheckinResult(False, "签到响应异常，停止")
            data = loads(raw)
            if not isinstance(data, dict):
                return CheckinResult(False, "签到响应格式异常")
            code = data.get("status")
            if str(code) == "200":
                return CheckinResult(True, "签到请求成功（积分以官方 App 为准）")
            # Never display provider text or raw data; only bounded numeric code.
            if type(code) in (str, int) and re.fullmatch(r"[0-9]{1,6}", str(code)):
                return CheckinResult(False, f"签到业务拒绝（{code}）")
            return CheckinResult(False, "签到业务拒绝")
    except urllib.error.HTTPError as exc:
        return CheckinResult(False, f"签到 HTTP {exc.code}，停止")
    except (urllib.error.URLError, TimeoutError, OSError):
        return CheckinResult(False, "签到连接异常，结果未知，不自动重试")
    except Exception:
        return CheckinResult(False, "签到协议或会话未通过检查")

def china_day():
    return datetime.now(timezone.utc).astimezone(CHINA).date().isoformat()

def local_result(entry):
    return {"last_attempt_day": entry.data.get("checkin_day"),
            "last_result": entry.data.get("checkin_result", "尚未签到")}

def can_sign(entry):
    return entry.data.get("mode") == "chery_sdk" and not entry.data.get("paused") and \
        entry.data.get("retry_after", 0) <= datetime.now(timezone.utc).timestamp()

@callback
def change_settings(coordinator, **values):
    coordinator._save(**values)
    coordinator.async_update_listeners()

async def run_checkin(coordinator, *, automatic=False):
    """Persist a per-account daily attempt before I/O; no retries after uncertainty."""
    entry = coordinator.entry
    if automatic and entry.data.get("checkin_auto") is not True:
        return CheckinResult(False, "自动签到未开启")
    if not can_sign(entry):
        return CheckinResult(False, "账号暂停或处于冷却期，不签到")
    session = entry.data.get("session") or {}
    identity = session.get("phone")
    if not isinstance(identity, str) or not re.fullmatch(r"[0-9]{11}", identity):
        return CheckinResult(False, "未确认奇瑞账号")
    today = china_day()
    for other in coordinator.hass.config_entries.async_entries(DOMAIN):
        if (other.data.get("mode") == "chery_sdk" and
            (other.data.get("session") or {}).get("phone") == identity and
            other.data.get("checkin_day") == today):
            return CheckinResult(False, "该账号今日已尝试签到，请在官方 App 核对")
    # No await between duplicate check and persisted attempt.
    change_settings(coordinator, checkin_day=today, checkin_result="签到请求待确认")
    result = await coordinator.hass.async_add_executor_job(sign_chery, session)
    changes = {"checkin_result": result.status}
    if not result.accepted:
        changes["checkin_auto"] = False
    elif not automatic:
        changes["checkin_validated"] = True
    change_settings(coordinator, **changes)
    return result

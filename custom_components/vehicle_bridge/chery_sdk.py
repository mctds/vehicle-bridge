"""Chery App read-only adapter with a mandatory, exact HTTP allowlist.

SDK is a pinned upstream MIT dependency. No OEM signing parameters are copied,
no captcha solver, remote-control API, credential export or service is exposed.
"""
from dataclasses import dataclass, field
import json
import math
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

from .transport import loads, NoRedirect, NetworkError, Rejected, TooMany

_SECRET = ("POST", "https://uaa2c.chery.cn/api/v1/common/secret")
_LOGIN = ("POST", "https://uaa2c.chery.cn/api/v1/uaa/mobile/token/secret/app")
_REFRESH = ("POST", "https://uaa2c.chery.cn/api/v1/uaa/oauth/refresh-token")
_VEHICLES = ("GET", "https://mobile-consumer-sapp.chery.cn/web/chery/car-service/v2/car-manage/list")
_SDK_TOKEN = ("POST", "https://mobile-consumer-sapp.chery.cn/web/chery/car-service/v2/car-appsdk/getTspSdkToken")
_NTSP = ("POST", "https://app-lioncloud.mychery.com/asd/v1/rt/data")
_DTSP = ("POST", "https://cloudrivechery.mychery.com:443/cheryAppData/vehicleRealtimeData/getVehicleConditionData")
_AUTH_ROUTES = {_SECRET, _LOGIN, _REFRESH, _VEHICLES}
_POLL_ROUTES = {_REFRESH, _VEHICLES, _SDK_TOKEN, _NTSP, _DTSP}
_APP_ROUTES = _AUTH_ROUTES | {_SDK_TOKEN}
_APP_HEADERS = {"accept", "content-type", "accept-language", "agent", "request-channel", "appversion", "appversioncode", "encryptflag"}
_NTSP_HEADERS = {"userid", "authorization", "x-app-id", "x-app-sys", "x-app-sys-version", "x-mobile-model", "timestamp", "nonce", "sign"}
_DTSP_HEADERS = {"userid", "access_token", "timestamp", "nonce"}
_VIN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")
_SDK_COMMIT = "3d699805c94abed0b42eb2e20bd9855fb22baea4"


_ROUTE_STAGE = {_SECRET: "login_secret", _LOGIN: "login", _REFRESH: "app_refresh",
                _VEHICLES: "vehicle_list", _SDK_TOKEN: "sdk_token",
                _NTSP: "vehicle_state", _DTSP: "vehicle_state"}
_STAGES = set(_ROUTE_STAGE.values()) | {"authentication","restore","input","login_or_vehicle_list","state","vehicle_api","sdk_load","unknown"}


class CheryAuthError(Rejected):
    def __init__(self, stage="authentication", code=None, *, kind="auth"):
        # Use only fixed stage and error labels; do not expose vendor messages.
        self.stage = stage if isinstance(stage,str) and stage in _STAGES else "unknown"
        self.code = str(code) if code is not None and re.fullmatch(r"(?:[0-9]{1,6}|[A-Z]{1,2}[0-9]{3,6})", str(code)) else None
        self.kind = kind if isinstance(kind,str) and kind in {"http_auth", "auth", "business", "protocol", "guard"} else "guard"
        super().__init__("奇瑞账号认证或车型读取未确认")


class UnsupportedVehicle(Rejected):
    pass


class _Response:
    def __init__(self, status, value):
        self.status_code = status
        self._value = value

    def json(self):
        return self._value


class GuardedHTTP:
    """Injected SDK transport, no direct requests.Session or fallback network path."""

    def __init__(self, stage, vin=None, opener=None, platform=None):
        if stage not in ("login", "poll") or (stage == "poll" and not _VIN.fullmatch(vin or "")):
            raise ValueError("invalid stage or vehicle")
        self.stage, self.vin, self.platform = stage, vin, platform
        self._counts = Counter()
        self.last_route = None
        self._opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            NoRedirect(),
        )

    def close(self):
        pass

    def request(self, method, url, **kwargs):
        route = (method, url)
        allowed = _AUTH_ROUTES if self.stage == "login" else _POLL_ROUTES
        if route not in allowed or (route == _NTSP and self.platform != "0") or (route == _DTSP and self.platform != "1"):
            raise Rejected("SDK 发起非批准的网络请求，已阻止")
        if set(kwargs) - {"headers", "timeout", "allow_redirects", "params", "data", "json"}:
            raise Rejected("SDK 使用非批准的网络参数，已阻止")
        if kwargs.get("allow_redirects") is not False:
            raise Rejected("禁止重定向")
        headers = kwargs.get("headers")
        if not isinstance(headers, dict):
            raise Rejected("无效请求头")
        checked = {}
        header_allow = _APP_HEADERS if route in _APP_ROUTES else _NTSP_HEADERS if route == _NTSP else _DTSP_HEADERS
        for key, value in headers.items():
            if (not isinstance(key, str) or key.lower() not in header_allow or key.lower() in checked
                    or not isinstance(value, str) or len(value) > 12000
                    or any(not 32 <= ord(c) <= 126 for c in value)):
                raise Rejected("非批准或无效请求头")
            checked[key.lower()] = value
        params = kwargs.get("params")
        raw, body = kwargs.get("data"), kwargs.get("json")
        if route in _APP_ROUTES:
            if (not isinstance(params, dict) or set(params) != {"encryptParam"}
                    or not isinstance(params["encryptParam"], str) or not 0 < len(params["encryptParam"]) <= 16000
                    or body is not None):
                raise Rejected("无效应用请求")
            if route == _VEHICLES:
                if raw is not None:
                    raise Rejected("车辆列表只允许 GET")
                payload = None
            else:
                if not isinstance(raw, str) or not 0 < len(raw) <= 65000:
                    raise Rejected("无效认证请求")
                payload = raw.encode("ascii")
            url = url + "?" + urllib.parse.urlencode(params)
        else:
            if params is not None or raw is not None or not isinstance(body, dict):
                raise Rejected("只允许指定车辆车况读取")
            if route == _NTSP:
                inner = body
            else:
                if set(body) != {"appId", "data", "requestId", "version", "sign"} or not all(isinstance(value, str) for value in body.values()):
                    raise Rejected("无效 DTSP 查询封装")
                try:
                    inner = loads(body["data"])
                except ValueError:
                    raise Rejected("无效 DTSP 查询") from None
            if not isinstance(inner, dict) or inner != {"vin": self.vin}:
                raise Rejected("仅允许当前已选车辆的状态查询")
            payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            checked["content-type"] = "application/json"
        # SDK's documented single retry after token refresh may repeat the vehicle list
        # or token exchange, but never the vehicle state request nor password submission.
        limit = 2 if route in (_VEHICLES, _SDK_TOKEN) else 1
        if self._counts[route] >= limit or sum(self._counts.values()) >= 6:
            raise Rejected("查询认证次数超限，已停止")
        self._counts[route] += 1
        self.last_route = route
        request = urllib.request.Request(url, data=payload, headers=checked, method=method)
        try:
            with self._opener.open(request, timeout=20) as response:
                if not 200 <= response.status < 300:
                    raise Rejected("异常响应")
                content = response.read(1024 * 1024 + 1)
                if len(content) > 1024 * 1024:
                    raise Rejected("响应过大")
                value = loads(content)
                if not isinstance(value, dict):
                    raise Rejected("响应格式错误")
                return _Response(response.status, value)
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                # Return a redacted status so upstream can perform its single allowed
                # refresh on read-only App list/token exchange; no other retries.
                return _Response(401, {})
            if exc.code == 429:
                raise TooMany("车企限流") from None
            if 300 <= exc.code < 500:
                raise CheryAuthError(_ROUTE_STAGE.get(route,"unknown"), exc.code, kind="http_auth") from None
            raise NetworkError("车企服务器异常") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise NetworkError("网络或证书异常") from None
        except (UnicodeError, ValueError):
            raise Rejected("响应格式不正确") from None


def _sdk():
    """Import only inside an executor, pin version and inspect installed provenance."""
    from importlib.metadata import distribution
    dist = distribution("chery-vehicle-sdk")
    if dist.version != "0.17.4":
        raise Rejected("奇瑞 SDK 版本不匹配")
    # PEP 610 install receipt is written by pip/uv for direct archive installs.
    # Comparing the exact archive URL prevents accidental use of a different same-version wheel.
    receipt = json.loads(dist.read_text("direct_url.json") or "{}")
    expected = f"https://github.com/q10283245/chery-cloud-sdk/archive/{_SDK_COMMIT}.zip"
    if receipt.get("url") != expected or receipt.get("subdirectory") != "python":
        raise Rejected("奇瑞 SDK 来源未通过核验")
    from chery_vehicle_sdk import CheryClient, Session, MemoryStore, AuthenticationError, BusinessError, ProtocolError, UnsupportedFeature, TransportError
    return CheryClient, Session, MemoryStore, AuthenticationError, BusinessError, ProtocolError, UnsupportedFeature, TransportError


def _filtered_cache(value):
    """Do not retain any password, verification, personal profile, or app secret."""
    if not isinstance(value, dict) or value.get("version") != 1:
        raise Rejected("SDK 会话格式不匹配")
    phone, device = value.get("phone"), value.get("device_id")
    if not isinstance(phone, str) or not re.fullmatch(r"[0-9]{11}", phone) or not isinstance(device, str) or not re.fullmatch(r"[a-f0-9-]{36}", device):
        raise Rejected("SDK 会话标识不合规")
    cleaned = {"version": 1, "phone": phone, "device_id": device}
    for group, keys in (("app", {"accessToken", "refreshToken", "expireAt", "refreshExpireAt"}),
                        ("sdk", {"sdk_token", "sdk_token_expire", "userId", "dtspUserId"})):
        source = value.get(group) or {}
        if not isinstance(source, dict):
            raise Rejected("SDK 会话结构异常")
        cleaned[group] = {
            k: v for k, v in source.items() if k in keys and (
                isinstance(v, str) and len(v) <= 16000 and all(ord(c) >= 32 for c in v)
                or type(v) in (int, float) and math.isfinite(v)
            )
        }
    if not cleaned["app"].get("accessToken"):
        raise Rejected("SDK 不含有效登录凭证")
    return cleaned


def _sdk_error(error, classes, stage, route=None):
    AuthError, BusinessError, ProtocolError, UnsupportedFeature, TransportError = classes[3:]
    if isinstance(error, (TooMany, NetworkError, CheryAuthError, UnsupportedVehicle)):
        return error
    stage = _ROUTE_STAGE.get(route, stage)
    if isinstance(error, Rejected):
        return CheryAuthError(stage, kind="guard")
    if isinstance(error, UnsupportedFeature):
        return UnsupportedVehicle("车辆协议不在已允许的 NTSP/DTSP 范围")
    if isinstance(error, TransportError):
        return NetworkError("车企服务暂不可用")
    if isinstance(error, BusinessError):
        return CheryAuthError(stage, error.code, kind="business")
    if isinstance(error, AuthError):
        # The pinned SDK raises exactly this string on HTTP 401. A business
        # error or malformed response is not evidence of token expiry.
        if str(error) == "HTTP 401":
            return CheryAuthError(stage, "401", kind="http_auth")
        if str(error) == "App business status 401":
            return CheryAuthError(stage, "401", kind="business")
        return CheryAuthError(stage, kind="auth")
    if isinstance(error, (ProtocolError, ValueError, TypeError, KeyError)):
        return CheryAuthError(stage, kind="protocol")
    return CheryAuthError(stage, kind="guard")


@dataclass(repr=False)
class AccountResult:
    session: dict = field(repr=False)
    vehicles: list = field(repr=False)


@dataclass(repr=False)
class PollResult:
    state: dict | None = field(repr=False, default=None)
    session: dict | None = field(repr=False, default=None)
    error: Exception | None = field(repr=False, default=None)


def login_chery(phone, password, previous_device=None, *, opener=None):
    if not isinstance(phone, str) or not re.fullmatch(r"[0-9]{11}", phone) or not isinstance(password, str) or not 1 <= len(password) <= 128:
        raise CheryAuthError("input")
    classes = _sdk()
    Client, Session, Store = classes[:3]
    client = Client(store=Store(), http=GuardedHTTP("login", opener=opener))
    try:
        if previous_device:
            client.session = Session(device_id=previous_device)
        client.login(phone, password)
        cars = client.vehicles()
        result = []
        for car in cars:
            vin, platform = car.get("vin"), str(car.get("platform"))
            if isinstance(vin, str) and _VIN.fullmatch(vin) and platform in ("0", "1") and not any(item["vin"] == vin for item in result):
                result.append({"vin": vin, "platform": platform})
        if not result:
            raise UnsupportedVehicle("未找到已绑定的 NTSP/DTSP 车辆")
        return AccountResult(_filtered_cache(client.session.to_cache()), result)
    except Exception as error:
        raise _sdk_error(error, classes, "login_or_vehicle_list") from None
    finally:
        client.close()


def query_chery_sdk(session, vin, platform, *, opener=None):
    """Read selected previously discovered vehicle. Refresh only via allowed OEM paths."""
    classes = _sdk()
    Client, _, Store = classes[:3]
    client = None
    guard = None
    try:
        if platform not in ("0", "1") or not _VIN.fullmatch(vin or ""):
            raise UnsupportedVehicle("车辆类型无效")
        store = Store()
        store.save(_filtered_cache(session))
        guard = GuardedHTTP("poll", vin, opener, platform)
        client = Client(store=store, http=guard)
        if not client.restore():
            raise CheryAuthError("restore")
        # state() re-checks that VIN is in the authorized account's list and validates
        # returned VIN. Unsupported platform 2 is blocked by transport before sending.
        state = client.state(vin).values
        if not isinstance(state, dict) or state.get("vin") != vin:
            raise Rejected("返回车辆不匹配")
        return PollResult(state=state, session=_filtered_cache(client.session.to_cache()))
    except Exception as error:
        # If a token was successfully refreshed before a later request failed,
        # preserve the rotated credential locally rather than reusing the old token.
        cache = None
        if client is not None:
            try:
                cache = _filtered_cache(client.session.to_cache())
            except (Rejected, ValueError, TypeError, KeyError):
                pass
        return PollResult(session=cache, error=_sdk_error(error, classes, "state", guard.last_route if guard else None))
    finally:
        if client is not None:
            client.close()

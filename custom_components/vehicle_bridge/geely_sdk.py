"""Geely Galaxy owner's SMS session and *cached* vehicle status only.

Protocol facts from MIT lyj5812/geely-galaxy (pinned commit below) and
jiusanzhou/evse-hub-ha (documented security config). No upstream code is
executed; no fixed OEM signing values are distributed by this integration.
The two public client parameters are read from reviewed, hash-pinned source
as inert literals upon explicit setup. Actual authentication still requires
the official human challenge and the owner's SMS code.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import ast
import base64
import hashlib
import hmac
import http.cookiejar
import json
import re
import ssl
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from .transport import loads, NetworkError, NoRedirect, Rejected, TooMany

SOURCE = "https://raw.githubusercontent.com/lyj5812/geely-galaxy/6e4af415c32c07c5e4f5c22b8fdcd37c7b0e44e9/custom_components/geely_galaxy/api.py"
SOURCE_SHA256 = "71b82471cd37d3e97406f4cf568a9b6abe51fab2f261b15135fd13481c71cc1c"
EVSE_ROOT = "https://raw.githubusercontent.com/jiusanzhou/evse-hub-ha/4f50760cc2f73afb0c6c6be95062e2826296c200/custom_components/evse_hub/"
EVSE_AUTH_SHA256 = "cef75fb270829170abe9b4a5e8939c86b8580266c868ed5e8ed5dcc388db5559"
EVSE_PROFILE = "evse_center"
USER = "https://galaxy-user-api.geely.com"
VC = "https://galaxy-vc.geely.com"
CONFIG = "/api/v1/security/config"
VALIDATE = "/api/v1/security/geeTestV4/validate"
SMS = "/api/v1/login/sendSms"
LOGIN = "/api/v1/login/mobileCodeLogin"
REFRESH = "/api/v1/login/refresh"
LIST = "/vc/app/v1/vehicle/control/myList"
STATUS = "/vc/app/v1/vehicle/control/status"
VIN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")
SAFE = re.compile(r"[\x21-\x7e]{1,16000}")
PROOF_KEYS = {"lot_number", "captcha_output", "pass_token", "gen_time"}

class GeelyError(Rejected):
    def __init__(self, stage, code=None, diagnostic=None):
        self.diagnostic = diagnostic
        self.stage = stage if isinstance(stage,str) and re.fullmatch(r"[A-Za-z0-9_]{1,40}",stage) else "unknown"
        self.code = str(code) if code is not None and re.fullmatch(r"[A-Za-z0-9_]{1,12}", str(code)) else "unknown"
        super().__init__("吉利银河认证或车况读取未确认")

class _AuthCookiePolicy(http.cookiejar.DefaultCookiePolicy):
    """Keep ephemeral authentication cookies on the exact user API origin."""
    @staticmethod
    def _is_user_origin(request):
        return urllib.parse.urlsplit(request.full_url).scheme == "https" and (
            urllib.parse.urlsplit(request.full_url).netloc == "galaxy-user-api.geely.com"
        )

    def set_ok(self, cookie, request):
        return self._is_user_origin(request) and super().set_ok(cookie, request)

    def return_ok(self, cookie, request):
        return self._is_user_origin(request) and super().return_ok(cookie, request)


def _opener(auth_cookies=False):
    handlers=[urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()), NoRedirect()]
    if auth_cookies:
        handlers.append(urllib.request.HTTPCookieProcessor(
            http.cookiejar.CookieJar(policy=_AuthCookiePolicy())))
    return urllib.request.build_opener(*handlers)


def _response_error(response):
    # Do not propagate server free text (it may contain private details).
    if not isinstance(response,dict): return "unknown"
    code=str(response.get("code","unknown"))
    if code.lower()=="fail":
        msg=" ".join(v[:512].lower() for k in ("msg","message") if isinstance(v:=response.get(k),str))
        categories=(
            ("sms_expired", ("验证码过期","验证码已过期","验证码已失效","verification code expired","sms code expired")),
            ("sms_invalid", ("验证码错误","验证码不正确","验证码无效","invalid verification code","incorrect verification code")),
            ("rate_limited", ("频繁","次数过多","too many","frequent")),
            ("risk_denied", ("风控","风险","安全校验","risk control")),
            ("session_bad", ("会话失效","会话过期","session expired","invalid session")),
            ("app_version", ("版本过低","升级app","upgrade app","app version")),
        )
        for label, markers in categories:
            if any(marker in msg for marker in markers): return label
        return "fail"
    return _safe_business_code(code) or "unknown"

# Only the vendor's named error-message fields are rendered, never the
# response object. Protect known credentials and common secret patterns.
_ERROR_TEXT_FIELDS=("msg","message","errorMsg","errorMessage","error_description","reason","description","detail","desc","errMsg","error_description")
_ERROR_CODE_FIELDS=("code","errorCode","error_code","errCode","bizCode","businessCode","subCode","resultCode","statusCode","error")
_ERROR_CONTAINERS=("data","error","result","details","detail")

def _safe_business_code(value):
    if isinstance(value,(str,int)) and not isinstance(value,bool):
        code=str(value)
        if code.lower() in ("fail","failed","failure","error","success","unknown"):
            return code.lower()
        if re.fullmatch(r"(?:[A-Z]{1,3}[0-9]{3,6}|[0-9]{1,5})",code):
            return code
    return None

def _redact_error_message(value,sensitive=()):
    """Preserve explanatory text for the owner's local HA form, not logs."""
    if not isinstance(value,str): return ""
    # Bound output (not a complete payload dump); ordinary messages are
    # preserved in full. Remove control characters and neutralize markup.
    truncated=len(value)>4096
    value=value[:4096]
    for private in sorted({v for v in sensitive if isinstance(v,str) and len(v)>=4},key=len,reverse=True):
        value=value.replace(private,"[敏感值已隐藏]")
        encoded=urllib.parse.quote(private,safe="")
        if encoded!=private: value=value.replace(encoded,"[敏感值已隐藏]")
    value=re.sub(r"(?i)https?://[^\s<>，；。]+","[URL已隐藏]",value)
    value=re.sub(r"(?i)[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}","[邮箱已隐藏]",value)
    # Explicit credential field labels, including quoted JSON values.
    value=re.sub(r"""(?ix)(["']?(?:access[_-]?token|refresh[_-]?token|center[_-]?token|token|authorization|bearer|cookie|session[_-]?id|certify[_-]?id|device[_-]?(?:id|sn)|signature|password|app[_-]?secret|mobile|phone|verification[_-]?code|otp|vin|latitude|longitude|手机号|验证码|令牌|密码|车架号|经度|纬度)["']?\s*[:=：]\s*)(?:"[A-Za-z0-9._=+/%~-]+"|'[A-Za-z0-9._=+/%~-]+'|[A-Za-z0-9._=+/%~-]+)""",
                 lambda m:m.group(1)+"[敏感值已隐藏]",value)
    value=re.sub(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/-]+=*","[认证值已隐藏]",value)
    value=re.sub(r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d(?:[ -]?\d){8}(?!\d)","[手机号已隐藏]",value)
    value=re.sub(r"(?<!\d)\d{6,}(?!\d)","[长数字已隐藏]",value)
    value=re.sub(r"(?i)\b(?:[A-F0-9]{16,}|[A-Z0-9_-]{4,}-token|(?:[A-Z0-9_-]{12,}\.){2}[A-Z0-9_-]{8,})\b","[标识已隐藏]",value)
    value=re.sub(r"(?<![A-Za-z0-9])[A-Za-z0-9_+/-]{24,}={0,2}(?![A-Za-z0-9])","[长标识已隐藏]",value)
    value=" ".join(value.split())
    value="".join(ch for ch in value if not unicodedata.category(ch).startswith("C"))
    return value.replace("<","‹").replace(">","›")+(" [说明过长，后续省略]" if truncated else "")

def _response_diagnostic(response,profile,*,sensitive=()):
    if not isinstance(response,dict):
        return "HTTP 200｜响应不是 JSON 对象"
    envelopes=[("top",response)]
    for key in _ERROR_CONTAINERS:
        item=response.get(key)
        if isinstance(item,dict):
            envelopes.append((key,item))
            for child in _ERROR_CONTAINERS:
                sub=item.get(child)
                if isinstance(sub,dict):
                    envelopes.append((key+"."+child,sub))
    codes=[]; messages=[]; fields=[]
    for loc,env in envelopes:
        for key in _ERROR_CODE_FIELDS:
            value=_safe_business_code(env.get(key))
            if value and value not in codes: codes.append(value)
        for key in _ERROR_TEXT_FIELDS:
            value=env.get(key)
            if not isinstance(value,str) or not value.strip(): continue
            field=loc+"."+key
            if field in fields: continue
            fields.append(field)
            reason=_redact_error_message(value,sensitive)
            if reason and all(reason!=m[1] for m in messages): messages.append((field,reason))
    profile_name="中心授权候选" if profile==EVSE_PROFILE else "原安卓授权"
    code_text=" / ".join(codes[:5]) or "无"
    reason_text="；".join(f"{field}: {msg}" for field,msg in messages[:8]) or "未返回错误说明"
    if len(messages)>8: reason_text+=" [另有错误说明字段省略]"
    return f"HTTP 200｜协议={profile_name}｜业务码={code_text}｜错误说明={reason_text}"


def _read(request, opener, limit=1024*1024):
    try:
        with opener.open(request, timeout=20) as response:
            if response.status != 200:
                raise Rejected("请求未获许可")
            data = response.read(limit + 1)
            if len(data) > limit:
                raise Rejected("响应过大")
            return data
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise TooMany("车企限流") from None
        if 300 <= exc.code < 500:
            raise GeelyError("http", exc.code) from None
        raise NetworkError("服务器暂不可用") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise NetworkError("网络或证书异常") from None

def parameters_from_source(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        raise Rejected("固定协议来源校验失败")
    tree = ast.parse(raw.decode("utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
            key=node.targets[0].id
            if key in {"APP_SECRETS", "APP_KEYS"}:
                if not isinstance(node.value, ast.Dict):
                    raise Rejected("协议参数格式错误")
                # APP_KEYS also includes an unrelated name reference. Parse
                # only user/vc literal entries, never eval/exec/import code.
                found[key] = {}
                for k,v in zip(node.value.keys,node.value.values):
                    if isinstance(k,ast.Constant) and isinstance(k.value,str) and isinstance(v,ast.Constant) and isinstance(v.value,str):
                        found[key][k.value]=v.value
    keys, secrets=found["APP_KEYS"],found["APP_SECRETS"]
    return validate_parameters({scope:{"key":keys[scope],"parameter":secrets[keys[scope]]} for scope in ("user","vc")})

def validate_parameters(params):
    if not isinstance(params,dict) or set(params) not in ({"user","vc"},{"user","vc","profile"}) or ("profile" in params and params["profile"]!=EVSE_PROFILE):
        raise Rejected("协议参数不合规")
    for group in (params["user"],params["vc"]):
        if not isinstance(group,dict) or set(group)!={"key","parameter"} or not re.fullmatch(r"[0-9]{9}",group["key"]) or not re.fullmatch(r"[\x21-\x7e]{16,128}",group["parameter"]):
            raise Rejected("协议参数不合规")
    return params

def _literal(raw,expected_hash,name):
    if hashlib.sha256(raw).hexdigest()!=expected_hash:
        raise Rejected("固定协议来源校验失败")
    for node in ast.parse(raw.decode("utf-8")).body:
        targets=node.targets if isinstance(node,ast.Assign) else [node.target] if isinstance(node,ast.AnnAssign) else []
        if any(isinstance(t,ast.Name) and t.id==name for t in targets):
            if isinstance(node.value,ast.Constant) and isinstance(node.value.value,str):
                return node.value.value
    raise Rejected("固定协议参数缺失")

def evse_parameters(original,auth_source):
    # Reference source is never imported or executed. Only the single
    # user-API client identifier and literal parameter are extracted.
    return validate_parameters({"user":{
        "key":_literal(auth_source,EVSE_AUTH_SHA256,"GALAXY_KEY"),
        "parameter":_literal(auth_source,EVSE_AUTH_SHA256,"_DEFAULT_GEELY_GALAXY_SECRET")},
        "vc":original["vc"],"profile":EVSE_PROFILE})

def load_parameters(opener=None):
    # Two fixed source-file GETs, no user data, auth cookies, or execution.
    op=opener or _opener()
    def get(url):
        return _read(urllib.request.Request(url,headers={"Accept":"text/plain"},method="GET"),op,limit=512*1024)
    return evse_parameters(parameters_from_source(get(SOURCE)),
        get(EVSE_ROOT+"provider/geely/sms_auth.py"))

def _safe(value):
    return isinstance(value,str) and bool(SAFE.fullmatch(value))

def _epoch(value):
    try:
        x=float(value)
        if x>1e11: x/=1000
        if 0 < x < 4102444800: return x
    except (TypeError,ValueError,OverflowError): pass
    return 0

def _token_session(token_data, previous=None):
    if not isinstance(token_data,dict): raise GeelyError("token_response_shape")
    previous=previous or {}
    token=token_data.get("token")
    refresh=token_data.get("refreshToken") or previous.get("refresh_token")
    if not _safe(token): raise GeelyError("access_token_missing")
    if not _safe(refresh): raise GeelyError("refresh_token_missing")
    return {"token":token,"refresh_token":refresh,
            "expires_at":_epoch(token_data.get("expireAt")) or time.time()+1800,
            "refresh_expires_at":_epoch(token_data.get("refreshExpireAt")) or previous.get("refresh_expires_at",0)}

def validate_proof(proof):
    if not isinstance(proof,dict) or set(proof)!=PROOF_KEYS or not all(_safe(v) for v in proof.values()):
        raise GeelyError("captcha")
    return proof

class GeelyClient:
    """No generic remote endpoint or vehicle command; exact stage-bound routes."""
    def __init__(self,params,device,session=None,opener=None):
        self.params=validate_parameters(params)
        if not isinstance(device,str) or not re.fullmatch(r"[a-f0-9]{32}",device): raise Rejected("设备标识不合规")
        self.device=device
        self.session=dict(session or {})
        self.opener=opener or _opener(auth_cookies=True)
        self.counts={}
        self.bound_vin=None
        self._sms_authorization=None

    def _headers(self,scope,method,path,body):
        if scope=="user" and self.params.get("profile")==EVSE_PROFILE:
            return self._center_headers(method,path,body)
        now=datetime.now(timezone.utc).replace(microsecond=0)
        date=format_datetime(now,usegmt=True)
        timestamp=str(int(now.timestamp())*1000)
        nonce=str(uuid.uuid4())
        key=self.params[scope]["key"]
        content_type="application/json; charset=utf-8" if method=="POST" else "application/x-www-form-urlencoded; charset=utf-8"
        digest=base64.b64encode(hashlib.md5(body).digest()).decode() if method=="POST" else ""
        accept="application/json; charset=utf-8"
        appcode="usp-gateway-code" if scope=="vc" else None
        base,sep,q=path.partition("?")
        canonical=base+("?"+"&".join(sorted(q.split("&"))) if sep else "")
        parts=[method,accept,digest,content_type,date]
        if appcode: parts.append("x-ca-appcode:"+appcode)
        parts.extend(["x-ca-key:"+key,"x-ca-nonce:"+nonce,"x-ca-timestamp:"+timestamp,canonical])
        signature=base64.b64encode(hmac.new(self.params[scope]["parameter"].encode(),"\n".join(parts).encode(),hashlib.sha256).digest()).decode()
        headers={"date":date,"x-ca-signature":signature,"x-ca-nonce":nonce,"x-ca-key":key,
                 "ca_version":"1","accept":accept,"usetoken":"true" if scope=="user" else "1",
                 "x-ca-timestamp":timestamp,"x-ca-signature-headers":"x-ca-key,x-ca-nonce,x-ca-timestamp" if scope=="user" else "x-ca-appcode,x-ca-nonce,x-ca-timestamp,x-ca-key",
                 "content-type":content_type,"user-agent":"ALIYUN-ANDROID-UA","deviceSN":self.device,
                 "txCookie":"","appId":"galaxy-app","appVersion":"1.46.0","platform":"Android","Cache-Control":"no-cache"}
        if method=="POST":
            headers.update({"content-md5":digest,"x-ca-appcode":appcode or "SWGeelyCode","sweet_security_info":'{"appVersion":"1.46.0","platform":"android"}',"methodtype":"6","contenttype":"application/json"})
        if scope=="user":
            headers.update({"tenantid":"569001701001","svcsid":"","gl_dev_id":self.device,"gl_dev_model":"HomeAssistant","gl_dev_brand":"HomeAssistant","gl_dev_platform":"android","gl_app_version":"1.46.0","gl_os_version":"33","gl_app_build":"146000098"})
        else:
            headers["x-refresh-token"]="true"
        if self.session.get("token"):
            if not _safe(self.session["token"]): raise GeelyError("token")
            headers["token"]=self.session["token"]
        return headers

    def _center_headers(self,method,path,body):
        # The alternative reference covers only center authentication.
        # No recharge OAuth, exchange, charging or control API is included.
        now=datetime.now(timezone(timedelta(hours=8)))
        date=now.strftime("%a, %d %b %Y %H:%M:%S GMT+8")
        digest=base64.b64encode(hashlib.md5(body).digest()).decode()
        accept="application/json"
        content_type="application/json; charset=UTF-8"
        fields=[
            ("X-Ca-Key",self.params["user"]["key"]),
            ("X-Ca-Nonce",str(uuid.uuid4()).upper()),
            ("X-Ca-Signature-Method","HmacSHA256"),
            ("X-Ca-Timestamp",str(int(now.timestamp()*1000))),
            ("X-Ca-Version","1"),
            ("gl_user_id",""),
        ]
        parts=[method,accept,digest,content_type,date]+[f"{k}:{v}" for k,v in fields]+[path]
        sig=base64.b64encode(hmac.new(self.params["user"]["parameter"].encode(),"\n".join(parts).encode(),hashlib.sha256).digest()).decode()
        return {"Host":"galaxy-user-api.geely.com","User-Agent":"CA_iOS_SDK_2.0","Accept":accept,
            "Content-Type":content_type,"Date":date,"Content-MD5":digest,
            "X-Ca-Signature":sig,"X-Ca-Signature-Headers":",".join(k for k,_ in fields),
            "appId":"galaxy-app","appVersion":"1.53.0","gl_app_version":"1.53.0","gl_app_build":"15300087",
            "platform":"IOS","deviceType":"IOS","gl_dev_platform":"iOS","gl_dev_brand":"Apple",
            "gl_dev_model":"iPhone 14 Pro","gl_os_version":"26.5","tenantId":"569001701001",
            "Accept-Language":"zh-CN,zh-Hans;q=0.9",**dict(fields)}

    def _request(self,route,body=None,params=None):
        allowed={CONFIG:("user","GET"),VALIDATE:("user","POST"),SMS:("user","POST"),LOGIN:("user","POST"),
                 REFRESH:("user","GET"),LIST:("vc","POST"),STATUS:("vc","POST")}
        alternate=self.params.get("profile")==EVSE_PROFILE
        if alternate and route==REFRESH:
            raise GeelyError("refresh_unverified")
        if route not in allowed or self.counts.get(route,0)>=1: raise Rejected("非批准或重复请求")
        if route==CONFIG and (body is not None or params!={"type":"GEE_TEST_V4"}): raise Rejected("非批准配置请求")
        if route==REFRESH and (body is not None or params!={"refreshToken":self.session.get("refresh_token")}): raise Rejected("非批准刷新请求")
        if route==LIST and (body!={} or params is not None): raise Rejected("非批准车辆列表请求")
        if route==STATUS and (params is not None or not self.bound_vin or body!={"clientType":2,"statusType":"local","dataTypeList":["all"],"vin":self.bound_vin}): raise Rejected("仅准许绑定车辆缓存状态")
        if route==VALIDATE and (params is not None or not isinstance(body,dict) or set(body)!=({"lotNumber","captchaOutput","passToken","genTime","captchaId","clientType"} if alternate else {"lotNumber","captchaOutput","passToken","genTime","captchaId"})): raise Rejected("非批准验证请求")
        if route==SMS and (params is not None or not isinstance(body,dict) or set(body)!={"mobile","certifyId"}): raise Rejected("非批准短信请求")
        if route==LOGIN:
            if alternate:
                if body is not None or not isinstance(params,dict) or set(params)!={"mobile","verificationCode"} or not self._sms_authorization or params["mobile"]!=self._sms_authorization[0]:
                    raise Rejected("仅允许经本次官方人工验证后发送的短信登录")
            elif body!={} or not isinstance(params,dict) or set(params)!={"mobile","verificationCode","certifyId","deviceType","appVersion","deviceId","deviceModel"}:
                raise Rejected("非批准登录请求")
        self.counts[route]=1
        scope,method=allowed[route]
        path=route+("?" + urllib.parse.urlencode(params) if params else "")
        raw=(b"" if alternate and route==LOGIN else json.dumps(body or {},separators=(",",":"),ensure_ascii=True).encode()) if method=="POST" else b""
        request=urllib.request.Request((USER if scope=="user" else VC)+path,
            data=raw if method=="POST" else None,headers=self._headers(scope,method,path,raw),method=method)
        try:
            response=loads(_read(request,self.opener))
        except GeelyError as error:
            raise GeelyError(route.rsplit("/",1)[-1],error.code) from None
        except (ValueError,UnicodeError):
            raise GeelyError(route.rsplit("/",1)[-1],"bad_response") from None
        if not isinstance(response,dict) or str(response.get("code")).lower() not in ("0","success"):
            raise GeelyError(route.rsplit("/",1)[-1],_response_error(response),
                             diagnostic=_response_diagnostic(response,self.params.get("profile"),
                                 sensitive=tuple((params or {}).get(k) for k in ("mobile","verificationCode","certifyId","deviceId"))+
                                 tuple(self._sms_authorization or ())+(
                                     self.device,self.params["user"]["key"],self.params["user"]["parameter"],
                                     self.params["vc"]["key"],self.params["vc"]["parameter"])) if route==LOGIN else None)
        return response.get("data")

    def captcha_config(self):
        config=self._request(CONFIG,params={"type":"GEE_TEST_V4"})
        captcha_id=config.get("captchaId") if isinstance(config,dict) else None
        if not isinstance(captcha_id,str) or not re.fullmatch(r"[a-f0-9]{32}",captcha_id): raise GeelyError("captcha_config")
        return captcha_id

    def send_sms(self,phone,captcha_id,proof):
        if not re.fullmatch(r"1[0-9]{10}",phone) or not re.fullmatch(r"[a-f0-9]{32}",captcha_id): raise GeelyError("input")
        validate_proof(proof)
        result=self._request(VALIDATE,{"lotNumber":proof["lot_number"],"captchaOutput":proof["captcha_output"],
                   "passToken":proof["pass_token"],"genTime":proof["gen_time"],"captchaId":captcha_id,
                   **({"clientType":"ios"} if self.params.get("profile")==EVSE_PROFILE else {})})
        # Only server-verified human proof may lead to SMS. No automatic
        # fallback to a lot number or guessing a missing certification ID.
        if not isinstance(result,dict) or result.get("pass") is not True or not _safe(result.get("certifyId")):
            raise GeelyError("captcha_rejected")
        certify=result["certifyId"]
        self._request(SMS,{"mobile":phone,"certifyId":certify})
        self._sms_authorization=(phone,certify)
        return certify

    def login(self,phone,code,certify):
        if not re.fullmatch(r"1[0-9]{10}",phone) or not re.fullmatch(r"[0-9]{6}",code) or not _safe(certify):
            raise GeelyError("input")
        if self.params.get("profile")==EVSE_PROFILE:
            if self._sms_authorization!=(phone,certify):
                raise GeelyError("proof_required")
            try:
                data=self._request(LOGIN,None,{"mobile":phone,"verificationCode":code})
            finally:
                self._sms_authorization=None
            dto=data.get("centerTokenDto") if isinstance(data,dict) else None
            if not isinstance(dto,dict): raise GeelyError("token_response_shape")
            token=dto.get("token")
            if not _safe(token): raise GeelyError("access_token_missing")
            # The EVSE reference proves only the short-lived center token,
            # not the VC refresh protocol. Keep the verified access token,
            # do not persist or exchange any unrelated refresh credential.
            expiry=_epoch(dto.get("expireAt"))
            self.session={"token":token,"expires_at":min(expiry or time.time()+1500,time.time()+1500)}
            return self.session
        data=self._request(LOGIN,{},{"mobile":phone,"verificationCode":code,"certifyId":certify,
                    "deviceType":"android","appVersion":"1.46.0","deviceId":hashlib.md5(self.device.encode()).hexdigest(),"deviceModel":"HomeAssistant"})
        self.session=_token_session(data.get("centerTokenDto") if isinstance(data,dict) else None)
        return self.session

    def refresh(self):
        if self.params.get("profile")==EVSE_PROFILE: raise GeelyError("refresh_unverified")
        if not _safe(self.session.get("refresh_token")): raise GeelyError("refresh")
        if self.session.get("refresh_expires_at",0) and self.session["refresh_expires_at"]<=time.time(): raise GeelyError("refresh_expired")
        data=self._request(REFRESH,params={"refreshToken":self.session["refresh_token"]})
        self.session=_token_session(data.get("centerTokenDto") if isinstance(data,dict) else None,self.session)

    def vehicles(self):
        if not _safe(self.session.get("token")): raise GeelyError("token")
        cars=self._request(LIST,{})
        if not isinstance(cars,list): raise GeelyError("vehicle_list_shape")
        result=[]
        for car in cars:
            vin=car.get("vin") if isinstance(car,dict) else None
            if isinstance(vin,str) and VIN.fullmatch(vin) and vin not in result: result.append(vin)
        if not result: raise GeelyError("no_vehicle")
        return result

    def read_bound(self,vin):
        if not isinstance(vin,str) or not VIN.fullmatch(vin): raise GeelyError("vin")
        if not _safe(self.session.get("token")) or self.session.get("expires_at",0)<=time.time()+120:
            self.refresh()
        if vin not in self.vehicles(): raise GeelyError("unbound_vehicle")
        self.bound_vin=vin
        result=self._request(STATUS,{"clientType":2,"statusType":"local","dataTypeList":["all"],"vin":vin})
        if not isinstance(result,dict) or not result: raise GeelyError("status")
        if "vin" in result and result["vin"]!=vin: raise GeelyError("wrong_vehicle")
        return {"code":0,"data":result}

@dataclass(repr=False)
class GeelyPoll:
    state: dict | None = field(repr=False,default=None)
    session: dict | None = field(repr=False,default=None)
    error: Exception | None = field(repr=False,default=None)

def poll_geely(params,device,session,vin,*,opener=None):
    client=None
    try:
        client=GeelyClient(params,device,session,opener)
        state=client.read_bound(vin)
        return GeelyPoll(state=state,session=client.session)
    except (Rejected,TooMany,NetworkError) as error:
        return GeelyPoll(session=client.session if client else None,error=error)
    except Exception:
        return GeelyPoll(session=client.session if client else None,error=GeelyError("sdk"))

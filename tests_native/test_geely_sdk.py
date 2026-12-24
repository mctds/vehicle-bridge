"""Synthetic network / consent / captcha handoff; no real account or vehicle."""
import hashlib
import io
import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
import time
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry
from custom_components.vehicle_bridge.const import DOMAIN
from custom_components.vehicle_bridge.geely_sdk import (
    GeelyClient, GeelyError, GeelyPoll, poll_geely, parameters_from_source,
    CONFIG, VALIDATE, SMS, LOGIN, REFRESH, LIST, STATUS, USER, VC
)
from custom_components.vehicle_bridge.transport import Rejected

PARAMS={"user":{"key":"123456789","parameter":"synthetic-parameter-user"},"vc":{"key":"987654321","parameter":"synthetic-parameter-vehicle"}}
DEVICE="0"*32
VIN="SYNTHETXC12345678"
OTHER="SYNTHETXC87654321"
PHONE="13900000000"
CAPTCHA="a"*32
PROOF={"lot_number":"synthetic-lot","captcha_output":"synthetic-proof","pass_token":"synthetic-pass","gen_time":"123"}
SESSION={"token":"synthetic-token","refresh_token":"synthetic-refresh","expires_at":time.time()+3600,"refresh_expires_at":time.time()+7200}
STATUS_PAYLOAD={"basicVehicleStatus":{"distanceToEmptyOnBatteryOnly":320,"odometer":8910},
               "vehicleBatteryStatus":{"chargeLevel":62},
               "vehicleDoorCoverStatus":{"doorLockStatusDriver":"2"},
               "vehicleEnvironmentStatus":{"interiorTemp":17,"exteriorTemp":9},
               "vehicleRunningStatus":{"averPowerConsumption":12.1},
               "vehicleClimateStatus":{"preClimateActive":False}}

class Response:
    status=200
    def __init__(self, value): self.body=io.BytesIO(json.dumps(value).encode())
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self,count):return self.body.read(count)

class MockOpener:
    def __init__(self,*replies):self.replies=list(replies);self.calls=[]
    def open(self,req,timeout):
        assert timeout==20
        path=urlsplit(req.full_url).path
        self.calls.append((path,req))
        expected,value=self.replies.pop(0)
        assert path==expected
        assert urlsplit(req.full_url).hostname in ("galaxy-user-api.geely.com","galaxy-vc.geely.com")
        return Response(value)

def ok(data): return {"code":"success","data":data}

def test_source_parameters_literal_only():
    source=b'APP_SECRETS={"123456789":"synthetic-parameter-user","987654321":"synthetic-parameter-vehicle"}\nAPP_KEYS={"user":"123456789","vc":"987654321","sign":SOMETHING}\nraise RuntimeError("must never execute")\n'
    with patch("custom_components.vehicle_bridge.geely_sdk.SOURCE_SHA256",hashlib.sha256(source).hexdigest()):
        assert parameters_from_source(source)==PARAMS
        with pytest.raises(Rejected):parameters_from_source(source+b"malicious")

def test_sms_chain_and_bound_cached_read():
    network=MockOpener((CONFIG,ok({"captchaId":CAPTCHA})),(VALIDATE,ok({"pass":True,"certifyId":"certified"})),(SMS,ok(None)),
                       (LOGIN,ok({"centerTokenDto":{"token":SESSION["token"],"refreshToken":SESSION["refresh_token"],"expireAt":int(time.time()*1000)+3600000}})),
                       (LIST,ok([{"vin":VIN,"name":"ignored"}])))
    client=GeelyClient(PARAMS,DEVICE,opener=network)
    assert client.captcha_config()==CAPTCHA
    certify=client.send_sms(PHONE,CAPTCHA,PROOF)
    session=client.login(PHONE,"123456",certify)
    assert client.vehicles()==[VIN]
    assert PHONE not in json.dumps(session) and "123456" not in json.dumps(session)
    assert not network.replies
    status=MockOpener((LIST,ok([{"vin":VIN}])),(STATUS,ok(STATUS_PAYLOAD)))
    result=poll_geely(PARAMS,DEVICE,session,VIN,opener=status)
    assert result.error is None and result.state["data"]==STATUS_PAYLOAD
    assert json.loads(status.calls[-1][1].data)=={"clientType":2,"statusType":"local","dataTypeList":["all"],"vin":VIN}

def test_captcha_and_unsupported_fail_closed():
    net=MockOpener((VALIDATE,ok({"pass":False,"certifyId":"unverified"})))
    with pytest.raises(GeelyError): GeelyClient(PARAMS,DEVICE,opener=net).send_sms(PHONE,CAPTCHA,PROOF)
    assert [c[0] for c in net.calls]==[VALIDATE]
    net=MockOpener((LIST,ok([{"vin":OTHER}])))
    result=poll_geely(PARAMS,DEVICE,SESSION,VIN,opener=net)
    assert result.error and [c[0] for c in net.calls]==[LIST]
    client=GeelyClient(PARAMS,DEVICE,SESSION,MockOpener())
    with pytest.raises(Rejected):client._request("/vc/app/v1/vehicle/control/door",{})
    with pytest.raises(Rejected):client._request(STATUS,{"vin":VIN,"statusType":"remote"})

def test_rotated_token_preserved():
    old={**SESSION,"expires_at":1}
    net=MockOpener((REFRESH,ok({"centerTokenDto":{"token":"new-access","refreshToken":"new-refresh","expireAt":int(time.time()*1000)+3600000}})),
                   (LIST,ok([{"vin":VIN}])),(STATUS,{"code":"B00000"}))
    result=poll_geely(PARAMS,DEVICE,old,VIN,opener=net)
    assert result.error and result.error.code=="B00000"
    assert result.session["refresh_token"]=="new-refresh"

@pytest.mark.asyncio
async def test_native_geely_login_and_entities(hass):
    flow=await hass.config_entries.flow.async_init(DOMAIN,context={"source":SOURCE_USER})
    form=await hass.config_entries.flow.async_configure(flow["flow_id"],{"brand":"geely","mode":"geely_sdk"})
    assert form["step_id"]=="geely_account"
    with patch("custom_components.vehicle_bridge.config_flow.load_parameters",return_value=PARAMS),patch("custom_components.vehicle_bridge.config_flow.GeelyClient") as cls,patch("custom_components.vehicle_bridge.config_flow.new_challenge",return_value="synthetic-challenge"),patch("custom_components.vehicle_bridge.config_flow.consume",side_effect=[None,PROOF]),patch("custom_components.vehicle_bridge.config_flow.challenge_exists",return_value=True),patch("custom_components.vehicle_bridge.config_flow.get_url",return_value="http://ha.local:8123"):
        client=cls.return_value
        client.captcha_config.return_value=CAPTCHA
        client.send_sms.return_value="certified"
        client.login.return_value=SESSION
        client.session=SESSION
        client.vehicles.return_value=[VIN]
        form=await hass.config_entries.flow.async_configure(flow["flow_id"],{"phone":PHONE,"approve_source":True})
        assert form["step_id"]=="geely_captcha"
        assert form["type"]==FlowResultType.EXTERNAL_STEP
        assert form["url"]=="http://ha.local:8123/api/vehicle_bridge/geely_captcha/synthetic-challenge"
        form=await hass.config_entries.flow.async_configure(flow["flow_id"])
        assert form["type"]==FlowResultType.EXTERNAL_STEP_DONE
        assert client.send_sms.call_count==0
        form=await hass.config_entries.flow.async_configure(flow["flow_id"])
        assert form["step_id"]=="geely_sms"
        form=await hass.config_entries.flow.async_configure(flow["flow_id"],{"sms_code":"123456"})
        assert form["step_id"]=="geely_vehicle"
        assert client.send_sms.call_count==1 and client.login.call_count==1
        assert client.refresh.call_count==1 and client.vehicles.call_count==1
        assert cls.call_count==1
    with patch("custom_components.vehicle_bridge.coordinator.poll_geely",return_value=GeelyPoll(state=ok(STATUS_PAYLOAD),session=SESSION)) as query:
        result=await hass.config_entries.flow.async_configure(flow["flow_id"],{"vehicle":"0","interval":30,"debug_enabled":False})
        assert result["type"]==FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        entry=result["result"]
        assert PHONE not in json.dumps(dict(entry.data))
        assert any(s.state=="62.0" for s in hass.states.async_all("sensor"))
        assert any(s.state=="已锁车" for s in hass.states.async_all("sensor"))
        assert not hass.states.async_all("device_tracker")
        assert query.call_count==1
        await entry.runtime_data.async_refresh()
        assert query.call_count==1

@pytest.mark.asyncio
async def test_local_captcha_capability_once_and_origin(hass):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock,MagicMock
    from homeassistant.components.http import KEY_HASS
    from custom_components.vehicle_bridge.geely_captcha import GeelyCaptchaView, new_challenge, consume, STORE
    with patch.object(hass,"http",MagicMock(),create=True):
        challenge=new_challenge(hass,CAPTCHA)
    view=GeelyCaptchaView()
    common={"app":{KEY_HASS:hass},"scheme":"http","host":"ha.local:8123"}
    page=await view.get(SimpleNamespace(**common,query={}),challenge)
    assert page.status==200 and 'sandbox="allow-scripts"' in page.text
    assert "captcha4.geely.com/www/gt4.js" not in page.text
    widget=await view.get(SimpleNamespace(**common,query={"widget":"1"}),challenge)
    assert "https://captcha4.geely.com/www/gt4.js" in widget.text
    assert "sandbox allow-scripts" in widget.headers["Content-Security-Policy"]
    def req(origin):
        return SimpleNamespace(**common,headers={"Origin":origin},content_type="application/json",
                               content_length=1000,json=AsyncMock(return_value=PROOF))
    assert (await view.post(req("https://example.org"),challenge)).status==403
    assert consume(hass,challenge) is None
    assert (await view.post(req("http://ha.local:8123"),challenge)).status==204
    assert (await view.post(req("http://ha.local:8123"),challenge)).status==404
    assert consume(hass,challenge)==PROOF
    assert consume(hass,challenge) is None
    assert (await view.get(SimpleNamespace(**common,query={}),challenge)).status==404
    with patch.object(hass,"http",MagicMock(),create=True):
        expired=new_challenge(hass,CAPTCHA)
    hass.data[STORE][expired]["expires"]=0
    assert (await view.get(SimpleNamespace(**common,query={}),expired)).status==404


@pytest.mark.asyncio
async def test_callback_advances_only_linked_flow(hass):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from homeassistant.components.http import KEY_HASS
    from custom_components.vehicle_bridge.geely_captcha import GeelyCaptchaView,new_challenge
    with patch.object(hass,"http",MagicMock(),create=True):
        cap=new_challenge(hass,CAPTCHA,"flow-only-1")
    request=SimpleNamespace(app={KEY_HASS:hass},scheme="http",host="ha.local:8123",
        headers={"Origin":"http://ha.local:8123"},content_type="application/json",content_length=128,json=AsyncMock(return_value=PROOF))
    with patch.object(hass.config_entries.flow,"async_configure",AsyncMock(return_value={"type":FlowResultType.EXTERNAL_STEP_DONE})) as advance:
        assert (await GeelyCaptchaView().post(request,cap)).status==204
        advance.assert_awaited_once_with(flow_id="flow-only-1")
        assert (await GeelyCaptchaView().post(request,cap)).status==404
        assert advance.await_count==1

def test_login_refresh_before_vc_and_error_stage():
    client=GeelyClient(PARAMS,DEVICE,opener=MockOpener(
        (LOGIN,ok({"centerTokenDto":{"token":"first-access","refreshToken":"first-refresh"}})),
        (REFRESH,ok({"centerTokenDto":{"token":"fresh-access","refreshToken":"fresh-refresh"}})),
        (LIST,ok([{"vin":VIN}]))))
    client.login(PHONE,"123456","certified")
    client.refresh()
    assert client.vehicles()==[VIN]
    assert client.session["token"]=="fresh-access"
    assert client.opener.calls[-1][1].get_header("Token")=="fresh-access"
    denied=GeelyClient(PARAMS,DEVICE,opener=MockOpener((LOGIN,{"code":"A00004","data":None})))
    with pytest.raises(GeelyError) as caught:
        denied.login(PHONE,"123456","certified")
    assert caught.value.stage=="mobileCodeLogin" and caught.value.code=="A00004"
    assert PHONE not in str(caught.value) and "123456" not in str(caught.value)
    missing=GeelyClient(PARAMS,DEVICE,opener=MockOpener((LOGIN,ok({"centerTokenDto":{"token":"first-access"}}))))
    with pytest.raises(GeelyError) as caught:
        missing.login(PHONE,"123456","certified")
    assert caught.value.stage=="refresh_token_missing"

@pytest.mark.asyncio
async def test_sms_failure_visible_without_translation(hass,caplog):
    flow=await hass.config_entries.flow.async_init(DOMAIN,context={"source":SOURCE_USER})
    await hass.config_entries.flow.async_configure(flow["flow_id"],{"brand":"geely","mode":"geely_sdk"})
    with patch("custom_components.vehicle_bridge.config_flow.load_parameters",return_value=PARAMS),patch("custom_components.vehicle_bridge.config_flow.GeelyClient") as cls,patch("custom_components.vehicle_bridge.config_flow.new_challenge",return_value="synthetic-challenge"),patch("custom_components.vehicle_bridge.config_flow.consume",side_effect=[None,PROOF]),patch("custom_components.vehicle_bridge.config_flow.challenge_exists",return_value=True),patch("custom_components.vehicle_bridge.config_flow.get_url",return_value="http://ha.local:8123"):
        c=cls.return_value
        c.captcha_config.return_value=CAPTCHA
        c.send_sms.return_value="certified"
        c.login.side_effect=GeelyError("mobileCodeLogin","A00004")
        await hass.config_entries.flow.async_configure(flow["flow_id"],{"phone":PHONE,"approve_source":True})
        await hass.config_entries.flow.async_configure(flow["flow_id"])
        await hass.config_entries.flow.async_configure(flow["flow_id"])
        result=await hass.config_entries.flow.async_configure(flow["flow_id"],{"sms_code":"123456"})
        assert result["type"]==FlowResultType.ABORT
        assert result["reason"]=="geely_failed_mobileCodeLogin_A00004"
        assert c.login.call_count==1
        assert c.refresh.call_count==0
        assert PHONE not in caplog.text and "123456" not in caplog.text


def test_auth_cookie_origin_only_and_not_persisted():
    from custom_components.vehicle_bridge.geely_sdk import _AuthCookiePolicy
    from http.cookiejar import CookieJar, Cookie
    from urllib.request import Request
    jar=CookieJar(policy=_AuthCookiePolicy())
    cookie=Cookie(0,"session","synthetic-cookie",None,False,".geely.com",True,True,"/",True,True,
                  None,True,None,None,{},False)
    auth=Request(USER+SMS)
    assert jar._policy.set_ok(cookie,auth)
    jar.set_cookie(cookie)
    jar.add_cookie_header(auth)
    assert auth.get_header("Cookie")=="session=synthetic-cookie"
    for url in (VC+LIST, "https://raw.githubusercontent.com/example", "http://galaxy-user-api.geely.com"+LOGIN):
        other=Request(url)
        jar.add_cookie_header(other)
        assert other.get_header("Cookie") is None
        assert not jar._policy.set_ok(cookie,other)
    client=GeelyClient(PARAMS,DEVICE,opener=MockOpener())
    assert "cookie" not in json.dumps(client.session).lower()

@pytest.mark.parametrize("message,expected", [
    ("验证码已过期：13900000000","sms_expired"),
    ("验证码错误：123456","sms_invalid"),
    ("操作太频繁","rate_limited"),
    ("风控拒绝","risk_denied"),
    ("会话过期","session_bad"),
    ("版本过低","app_version"),
    ("unrecognized sensitive content 13900000000","fail"),
])
def test_safe_fail_category(message, expected):
    network=MockOpener((LOGIN,{"code":"fail","msg":message}))
    client=GeelyClient(PARAMS,DEVICE,opener=network)
    with pytest.raises(GeelyError) as caught:
        client.login(PHONE,"123456","certified")
    assert caught.value.code==expected
    assert caught.value.stage=="mobileCodeLogin"
    assert message not in str(caught.value)
    assert len(network.calls)==1
    assert list(parse_qs(urlsplit(network.calls[0][1].full_url).query))==[
        "mobile","verificationCode","certifyId","deviceType","appVersion","deviceId","deviceModel"]


def test_evse_profile_pinned_literals_and_no_refresh():
    from custom_components.vehicle_bridge.geely_sdk import EVSE_PROFILE,evse_parameters
    auth=b'GALAXY_KEY="123456789"\n_DEFAULT_GEELY_GALAXY_SECRET: str = "synthetic-parameter-user"\nraise RuntimeError("never execute")'
    with patch("custom_components.vehicle_bridge.geely_sdk.EVSE_AUTH_SHA256",hashlib.sha256(auth).hexdigest()):
        params=evse_parameters(PARAMS,auth)
        assert params["profile"]==EVSE_PROFILE
        assert params["vc"]==PARAMS["vc"]
        with pytest.raises(Rejected): evse_parameters(PARAMS,auth+b"modified")
    net=MockOpener((CONFIG,ok({"captchaId":CAPTCHA})),(VALIDATE,ok({"pass":True,"certifyId":"certified"})),
        (SMS,ok(None)),(LOGIN,ok({"centerTokenDto":{"token":"center-only"}})),(LIST,ok([{"vin":VIN}])))
    c=GeelyClient(params,DEVICE,opener=net)
    with pytest.raises(GeelyError): c.login(PHONE,"123456","certified")
    assert len(net.calls)==0
    assert c.captcha_config()==CAPTCHA
    certify=c.send_sms(PHONE,CAPTCHA,PROOF)
    with pytest.raises(GeelyError): c.login(PHONE,"123456","wrong-proof")
    session=c.login(PHONE,"123456",certify)
    assert session["token"]=="center-only" and "refresh_token" not in session
    assert session["expires_at"]<=time.time()+1500
    assert [x[0] for x in net.calls]==[CONFIG,VALIDATE,SMS,LOGIN]
    request=net.calls[-1][1]
    assert request.data==b""
    assert set(parse_qs(urlsplit(request.full_url).query))=={"mobile","verificationCode"}
    assert json.loads(net.calls[1][1].data)["clientType"]=="ios"
    assert c.vehicles()==[VIN]
    assert not net.replies
    with pytest.raises(GeelyError): c.refresh()
    with pytest.raises(GeelyError): c.login(PHONE,"123456",certify)
    assert [x[0] for x in net.calls]==[CONFIG,VALIDATE,SMS,LOGIN,LIST]
    denied=poll_geely(params,DEVICE,{**session,"expires_at":1},VIN,opener=MockOpener())
    assert denied.error.stage=="refresh_unverified"

@pytest.mark.asyncio
async def test_alternate_flow_never_calls_unverified_refresh(hass):
    from custom_components.vehicle_bridge.geely_sdk import EVSE_PROFILE
    flow=await hass.config_entries.flow.async_init(DOMAIN,context={"source":SOURCE_USER})
    await hass.config_entries.flow.async_configure(flow["flow_id"],{"brand":"geely","mode":"geely_sdk"})
    with patch("custom_components.vehicle_bridge.config_flow.load_parameters",return_value={**PARAMS,"profile":EVSE_PROFILE}),patch("custom_components.vehicle_bridge.config_flow.GeelyClient") as cls,patch("custom_components.vehicle_bridge.config_flow.new_challenge",return_value="synthetic-challenge"),patch("custom_components.vehicle_bridge.config_flow.consume",side_effect=[None,PROOF]),patch("custom_components.vehicle_bridge.config_flow.challenge_exists",return_value=True),patch("custom_components.vehicle_bridge.config_flow.get_url",return_value="http://ha.local:8123"):
        c=cls.return_value
        c.captcha_config.return_value=CAPTCHA
        c.send_sms.return_value="certified"
        c.session={"token":"center-only","expires_at":time.time()+1500}
        c.vehicles.return_value=[VIN]
        await hass.config_entries.flow.async_configure(flow["flow_id"],{"phone":PHONE,"approve_source":True})
        await hass.config_entries.flow.async_configure(flow["flow_id"])
        await hass.config_entries.flow.async_configure(flow["flow_id"])
        result=await hass.config_entries.flow.async_configure(flow["flow_id"],{"sms_code":"123456"})
        assert result["step_id"]=="geely_vehicle"
        assert c.refresh.call_count==0
        assert c.login.call_count==1 and c.vehicles.call_count==1


def test_failure_diagnostics_allowlisted_nested_fields_and_no_private_text():
    from custom_components.vehicle_bridge.geely_sdk import _response_diagnostic, EVSE_PROFILE
    response={"code":"fail","msg":"登录失败 13900000000 123456 synthetic-secret-token",
              "data":{"errorCode":"A00004","message":"客户端版本过低 请升级 app 13900000000",
              "details":{"errorMsg":"设备信息校验失败 http://private.example abcdefghijkl",
                         "subCode":"123456","token":"private-token"},"vin":"SYNTHETXC12345678"},
              "private":"示例姓名"}
    result=_response_diagnostic(response,EVSE_PROFILE,sensitive=("abcdefghijkl",))
    assert "A00004" in result and "客户端版本" in result and "版本过低" in result
    assert "HTTP 200" in result and "中心授权候选" in result and "data.message" in result
    for private in ("13900000000","123456","synthetic-secret-token","private.example","private-token","SYNTHETXC12345678","示例姓名","abcdefghijkl"):
        assert private not in result
    generic=_response_diagnostic({"code":"fail","data":None},EVSE_PROFILE)
    assert "未返回错误说明" in generic and "业务码=fail" in generic

def test_login_failure_attaches_only_controlled_diagnostic():
    network=MockOpener((LOGIN,{"code":"fail","data":{"errorCode":"A00004","message":"设备异常：123456 private-token"}}))
    with pytest.raises(GeelyError) as caught:
        GeelyClient(PARAMS,DEVICE,opener=network).login(PHONE,"123456","certified")
    assert "设备异常" in caught.value.diagnostic and "A00004" in caught.value.diagnostic
    assert "private-token" not in caught.value.diagnostic and "123456" not in caught.value.diagnostic
    assert len(network.calls)==1

@pytest.mark.asyncio
async def test_native_diagnostic_form_close_never_retries(hass,caplog):
    from custom_components.vehicle_bridge.geely_sdk import _response_diagnostic,EVSE_PROFILE
    flow=await hass.config_entries.flow.async_init(DOMAIN,context={"source":SOURCE_USER})
    await hass.config_entries.flow.async_configure(flow["flow_id"],{"brand":"geely","mode":"geely_sdk"})
    diagnostic=_response_diagnostic({"code":"fail","data":{"errorCode":"A00004","message":"设备异常 13900000000 123456 private-token"}},EVSE_PROFILE)
    with patch("custom_components.vehicle_bridge.config_flow.load_parameters",return_value={**PARAMS,"profile":EVSE_PROFILE}),patch("custom_components.vehicle_bridge.config_flow.GeelyClient") as cls,patch("custom_components.vehicle_bridge.config_flow.new_challenge",return_value="synthetic-challenge"),patch("custom_components.vehicle_bridge.config_flow.consume",side_effect=[None,PROOF]),patch("custom_components.vehicle_bridge.config_flow.challenge_exists",return_value=True),patch("custom_components.vehicle_bridge.config_flow.get_url",return_value="http://ha.local:8123"):
        c=cls.return_value
        c.captcha_config.return_value=CAPTCHA
        c.send_sms.return_value="certified"
        c.login.side_effect=GeelyError("mobileCodeLogin","fail",diagnostic=diagnostic)
        await hass.config_entries.flow.async_configure(flow["flow_id"],{"phone":PHONE,"approve_source":True})
        await hass.config_entries.flow.async_configure(flow["flow_id"])
        await hass.config_entries.flow.async_configure(flow["flow_id"])
        result=await hass.config_entries.flow.async_configure(flow["flow_id"],{"sms_code":"123456"})
        assert result["type"]==FlowResultType.FORM and result["step_id"]=="geely_failure"
        selector=next(iter(result["data_schema"].schema.values()))
        label=selector.config["options"][0]["label"]
        assert "A00004" in label
        assert "设备异常" in label
        assert "private-token" not in label
        assert not result.get("description_placeholders")
        finished=await hass.config_entries.flow.async_configure(flow["flow_id"],{"diagnostic":"done"})
        assert finished["type"]==FlowResultType.ABORT and finished["reason"]=="geely_diagnostic_done"
        assert c.login.call_count==1 and c.send_sms.call_count==1 and c.refresh.call_count==0 and c.vehicles.call_count==0
        for private in (PHONE,"123456","private-token"): assert private not in caplog.text

def test_actual_vendor_message_is_preserved_without_phrase_list():
    from custom_components.vehicle_bridge.geely_sdk import _response_diagnostic, EVSE_PROFILE
    # Wording deliberately not covered by the old phrase vocabulary.
    message="该事项暂不能在当前入口办理，请从手机客户端的账户中心继续。"
    result=_response_diagnostic({"code":"fail","message":message},EVSE_PROFILE)
    assert "top.message: "+message in result
    english="The verification context has been superseded by a previous submission."
    result=_response_diagnostic({"code":"fail","message":english},EVSE_PROFILE)
    assert english in result

def test_message_redaction_known_secret_and_markup():
    from custom_components.vehicle_bridge.geely_sdk import _redact_error_message
    message="具体失败原因：自定义说明。验证码：无效；mobile=13900000000 otp=123456 token=shortsecret https://private.example/<evil> secretvalue ABCDEFGH12345678901234 private@example.com"
    redacted=_redact_error_message(message,("secretvalue",))
    assert "具体失败原因：自定义说明。验证码：无效" in redacted
    for v in ("13900000000","123456","shortsecret","private.example","secretvalue","ABCDEFGH12345678901234","private@example.com","<evil>"):
        assert v not in redacted

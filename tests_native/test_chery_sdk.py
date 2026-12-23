"""Fake OEM responses only; no internet or car calls."""
import io
import json
import urllib.error
from unittest.mock import patch
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.vehicle_bridge.chery_sdk import (
    AccountResult, PollResult, GuardedHTTP, login_chery, query_chery_sdk,
    _SECRET, _LOGIN, _REFRESH, _VEHICLES, _SDK_TOKEN, _NTSP, _DTSP,
)
from custom_components.vehicle_bridge.const import DOMAIN
from custom_components.vehicle_bridge.transport import Rejected, TooMany

VIN = "SYNTHETXC12345678"
PHONE = "13900000000"
PASSWORD = "test-not-a-real-password"
DEVICE = "00000000-0000-4000-8000-000000000001"
FUTURE = 4102444800
APP = {"accessToken": "synthetic-access", "refreshToken": "synthetic-refresh", "expireAt": FUTURE}
SDK = {"sdk_token": "synthetic-sdk", "userId": "123", "dtspUserId": "456", "sdk_token_expire": FUTURE}
SESSION = {"version": 1, "phone": PHONE, "device_id": DEVICE, "app": APP, "sdk": SDK}
RAW = {"vin": VIN, "oilSurplus": 43, "mileageSurplus": 482, "odometer": 28315,
       "leftFrontTyrekPa": 234, "doorLock": 1, "lat": 30.123, "lon": 104.123}

def app_ok(data):
    return {"status": "200", "data": data}

class Response:
    status = 200
    def __init__(self, value):
        self.body = io.BytesIO(json.dumps(value).encode())
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, count): return self.body.read(count)

class MockOpener:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
    def open(self, request, timeout):
        assert timeout == 20
        route = (request.method, request.full_url.split("?")[0])
        self.calls.append((route, request))
        if not self.responses:
            raise AssertionError("unexpected network request")
        expected, data = self.responses.pop(0)
        assert expected == route
        if isinstance(data, int):
            raise urllib.error.HTTPError(request.full_url, data, "test", {}, None)
        return Response(data)

@pytest.mark.parametrize("platform,route,response",[("0",_NTSP,{"code":"000000","body":RAW}),("1",_DTSP,{"resultCode":"200","data":RAW})])
def test_sdk_actual_read_path(platform, route, response):
    # Real upstream code, direct transport replaced with fake responses.
    network = MockOpener((_VEHICLES,app_ok([{"vin":VIN,"platform":platform}])), (route,response))
    with patch("requests.sessions.Session.request",side_effect=AssertionError("unrestricted transport forbidden")):
        out = query_chery_sdk(SESSION, VIN, platform, opener=network)
    assert out.error is None
    assert out.state["vin"] == VIN
    assert len(network.calls) == 2
    body = json.loads(network.calls[-1][1].data)
    assert (body if platform=="0" else json.loads(body["data"])) == {"vin":VIN}
    assert "appSecret" not in out.session["sdk"]

def test_sdk_actual_login_and_no_password_persistence():
    network=MockOpener((_SECRET,app_ok({"random":"0123456789abcdef","iv":"abcdefghijklmnop"})),
        (_LOGIN,app_ok({**APP,"ignoredField":"not cached"})),
        (_VEHICLES,app_ok([{"vin":VIN,"platform":"1","owner":"private","plate":"private"}])))
    with patch("requests.sessions.Session.request",side_effect=AssertionError("unrestricted transport forbidden")):
        account=login_chery(PHONE,PASSWORD,opener=network)
    assert account.vehicles == [{"vin":VIN,"platform":"1"}]
    assert account.session["app"] == APP
    assert PASSWORD not in json.dumps(account.session)
    assert all(PASSWORD not in (r.data or b"").decode() for _,r in network.calls)
    assert all(PHONE not in r.full_url for _,r in network.calls)

def test_sdk_rotated_token_not_lost_on_state_failure():
    expired={**SESSION,"app":{**APP,"expireAt":1},"sdk":{}}
    new_app={**APP,"refreshToken":"synthetic-new-refresh"}
    network=MockOpener((_REFRESH,app_ok(new_app)),(_VEHICLES,app_ok([{"vin":VIN,"platform":"1"}])),
        (_SDK_TOKEN,app_ok({**SDK,"appSecret":"ignored-vendor-parameter"})),(_DTSP,429))
    out=query_chery_sdk(expired,VIN,"1",opener=network)
    assert isinstance(out.error, TooMany)
    assert out.session["app"]["refreshToken"] == "synthetic-new-refresh"
    assert "appSecret" not in out.session["sdk"]
    assert not network.responses

def test_guard_denies_control_external_redirect_wrong_vin():
    network=MockOpener()
    guard=GuardedHTTP("poll",VIN,network,"0")
    for method,url,body in [
        ("POST","https://app-lioncloud.mychery.com/remote/control",{"vin":VIN}),
        ("POST","https://example.com/asd/v1/rt/data",{"vin":VIN}),
        ("POST",_LOGIN[1],{}),
        ("POST",_NTSP[1],{"vin":VIN,"controlType":1}),
        ("POST",_NTSP[1],{"vin":"SYNTHETXC87654321"}),
        ("POST",_DTSP[1],{"vin":VIN}),
    ]:
        with pytest.raises(Rejected):
            guard.request(method,url,headers={},json=body,allow_redirects=False)
    with pytest.raises(Rejected):
        guard.request(*_NTSP,headers={},json={"vin":VIN},allow_redirects=True)
    with pytest.raises(Rejected):
        guard.request(*_NTSP,headers={"x-Rc-Pwd":"synthetic"},json={"vin":VIN},allow_redirects=False)
    assert not network.calls

def test_guard_no_repeat_status_and_reject_redirect():
    network=MockOpener((_NTSP,302))
    guard=GuardedHTTP("poll",VIN,network,"0")
    with pytest.raises(Rejected): guard.request(*_NTSP,headers={},json={"vin":VIN},allow_redirects=False)
    with pytest.raises(Rejected): guard.request(*_NTSP,headers={},json={"vin":VIN},allow_redirects=False)
    assert len(network.calls)==1

def test_wrong_vehicle_response_fails_closed():
    raw={**RAW,"vin":"SYNTHETXC87654321"}
    network=MockOpener((_VEHICLES,app_ok([{"vin":VIN,"platform":"0"}])),(_NTSP,{"code":"000000","body":raw}))
    out=query_chery_sdk(SESSION,VIN,"0",opener=network)
    assert out.error is not None
    assert out.state is None

@pytest.mark.asyncio
async def test_native_chery_flow(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN,context={"source":SOURCE_USER})
    form=await hass.config_entries.flow.async_configure(flow["flow_id"],{"brand":"chery","mode":"chery_sdk"})
    assert form["step_id"]=="chery_account"
    with patch("custom_components.vehicle_bridge.config_flow.login_chery",return_value=AccountResult(SESSION,[{"vin":VIN,"platform":"1"}])) as login:
        form=await hass.config_entries.flow.async_configure(flow["flow_id"],{"phone":PHONE,"password":PASSWORD})
        assert login.call_count==1
        assert form["step_id"]=="chery_vehicle"
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",return_value=PollResult(state=RAW,session=SESSION)) as query:
        result=await hass.config_entries.flow.async_configure(flow["flow_id"],{"vehicle":"0","interval":30})
        assert result["type"]==FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        entry=result["result"]
        assert PASSWORD not in json.dumps(dict(entry.data))
        assert len(hass.states.async_all("sensor"))==14
        assert any(s.state=="43.0" and s.attributes.get("unit_of_measurement")=="%" for s in hass.states.async_all("sensor"))
        assert not hass.states.async_all("device_tracker")
        await entry.runtime_data.async_refresh()
        assert query.call_count==1

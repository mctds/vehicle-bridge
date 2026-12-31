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
        assert len(hass.states.async_all("sensor"))==6
        assert any(s.state=="43.0" and s.attributes.get("unit_of_measurement")=="%" for s in hass.states.async_all("sensor"))
        assert not hass.states.async_all("device_tracker")
        await entry.runtime_data.async_refresh()
        assert query.call_count==1

def test_app_fields_dtsp_and_unknowns():
    from custom_components.vehicle_bridge.model import decode_chery_sdk
    sample = {**RAW, "time":"2026-01-02 08:32:00", "averageFuel":"7.3",
        "doorLock":"0", "engineState":"0", "airState":"1",
        "frontLeftDoor":"0", "frontRightDoor":"0", "backLeftDoor":"0", "backRightDoor":"0",
        "frontLeftWindowState":"2", "frontRightWindowState":"2", "backLeftWindowState":"2", "backRightWindowState":"2",
        "trunkDoor":"0", "hood":"0", "sunroofState":"1", "online":False,
        "leftFrontTyrekPa":"240", "rFrontTyre":"2.5", "lRearTyre":"2.6", "rRearTyre":"2.7",
        "lFrontTyreTemp":"16", "rFrontTyreTemp":"17", "lRearTyreTemp":"18", "rRearTyreTemp":"19"}
    result=decode_chery_sdk(sample,protocol="1")
    assert result["tire_fl"] == 2.4
    assert result["tire_fr"] == 2.5
    assert result["temp_fr"] == 17
    assert result["average_fuel"] == 7.3
    assert result["source_time"]=="2026-01-02T00:32:00+00:00"
    assert result["online"]=="离线"
    assert result["lock_status"]=="已锁车"
    assert all(result[k]=="已关" for k in ("doors_status","windows_status","sunroof_status","trunk_status","hood_status"))
    assert "lock_code" not in result and "door_fl_code" not in result
    assert "position" not in result
    missing=decode_chery_sdk({**sample,"backRightDoor":"255","sunroofState":"65535","leftFrontTyrekPa":None,"online":0,"averageFuel":None})
    assert not {"doors_status","sunroof_status","tire_fl","online","average_fuel"} & missing.keys()
    assert decode_chery_sdk({**sample,"backRightDoor":"1"})["doors_status"]=="已开"
    assert "doors_status" not in decode_chery_sdk(sample,protocol="0")
    assert decode_chery_sdk(sample,location=True)["position"] == {"latitude":30.123,"longitude":104.123}

@pytest.mark.asyncio
async def test_app_entity_upgrade_and_optional_fields(hass):
    from pytest_homeassistant.common import MockConfigEntry
    from homeassistant.helpers import entity_registry as er
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":SESSION,"interval":30})
    entry.add_to_hass(hass)
    registry=er.async_get(hass)
    obsolete=registry.async_get_or_create("sensor",DOMAIN,f"{entry.entry_id}_lock_code",config_entry=entry)
    kept=registry.async_get_or_create("sensor",DOMAIN,f"{entry.entry_id}_odometer",config_entry=entry)
    sample={**RAW,"lFrontTyreTemp":12,"time":"2026-01-02 08:30:00","averageFuel":"7.1"}
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",return_value=PollResult(state=sample,session=SESSION)) as query:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert registry.async_get(obsolete.entity_id) is None
        assert registry.async_get(kept.entity_id) is not None
        sensors=hass.states.async_all("sensor")
        assert any(s.attributes.get("unit_of_measurement")=="bar" and s.state=="2.34" for s in sensors)
        assert any(s.attributes.get("unit_of_measurement")=="°C" and s.state=="12.0" for s in sensors)
        assert not registry.async_get_entity_id("sensor",DOMAIN,f"{entry.entry_id}_hood_status")
        values={**entry.runtime_data.data,"hood_status":"已关"}
        entry.runtime_data.async_set_updated_data(values)
        await hass.async_block_till_done()
        assert registry.async_get_entity_id("sensor",DOMAIN,f"{entry.entry_id}_hood_status")
        assert query.call_count==1

@pytest.mark.asyncio
async def test_options_without_relogin_and_private_coordinates(hass):
    from pytest_homeassistant.common import MockConfigEntry
    from custom_components.vehicle_bridge.diagnostics import async_get_config_entry_diagnostics
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":SESSION,"interval":30})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",return_value=PollResult(state={**RAW,"online":"0"},session=SESSION)) as query:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        diag=await async_get_config_entry_diagnostics(hass,entry)
        assert diag["location_sample_available"] is True
        assert diag["online_code_unverified"]=="0"
        assert str(RAW["lat"]) not in json.dumps(diag)
        assert not hass.states.async_all("device_tracker")
        flow=await hass.config_entries.options.async_init(entry.entry_id)
        assert flow["type"]==FlowResultType.FORM
        assert flow["description_placeholders"]["coordinate_sample"]=="30.123000, 104.123000"
        with patch("custom_components.vehicle_bridge.config_flow.login_chery") as login:
            result=await hass.config_entries.options.async_configure(flow["flow_id"],{"interval":45,"coordinate_mode":"off","online_encoding":"unverified"})
            assert result["type"]==FlowResultType.CREATE_ENTRY
            await hass.async_block_till_done()
            assert not login.called
        assert query.call_count==1
        assert entry.options["interval"]==45


def test_location_conversion_and_online_mapping():
    from custom_components.vehicle_bridge.coordinate import wgs2gcj
    from custom_components.vehicle_bridge.model import decode_chery_sdk
    # Synthetic known point round-trip; never use an owner's actual location.
    raw_lat, raw_lon = wgs2gcj(31.2, 121.5)
    sample = {**RAW, "lat": raw_lat, "lon": raw_lon, "online":"0"}
    result=decode_chery_sdk(sample, location=True, coordinate="gcj02", online_encoding="0_offline")
    assert abs(result["position"]["latitude"] - 31.2) < 0.000002
    assert abs(result["position"]["longitude"] - 121.5) < 0.000002
    assert result["online"] == "离线"
    assert decode_chery_sdk({**sample,"online":"1"},online_encoding="0_offline")["online"] == "在线"
    assert decode_chery_sdk(sample,online_encoding="0_online")["online"] == "在线"
    assert "online" not in decode_chery_sdk(sample)
    assert "position" not in decode_chery_sdk(sample)
    assert "position" not in decode_chery_sdk({**sample,"lat":0},location=True,coordinate="gcj02")
    assert "position" not in decode_chery_sdk(sample,location=True,coordinate="unknown")

@pytest.mark.asyncio
async def test_native_gcj_tracker_and_numeric_online(hass):
    from pytest_homeassistant.common import MockConfigEntry
    from custom_components.vehicle_bridge.coordinate import wgs2gcj
    lat, lon = wgs2gcj(31.2, 121.5)
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":SESSION,"interval":30},
        options={"coordinate_mode":"gcj02","online_encoding":"0_offline","interval":30})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",
               return_value=PollResult(state={**RAW,"lat":lat,"lon":lon,"online":"1"},session=SESSION)) as query:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        tracker=hass.states.async_all("device_tracker")
        assert len(tracker)==1
        assert abs(tracker[0].attributes["latitude"]-31.2)<0.000002
        assert abs(tracker[0].attributes["longitude"]-121.5)<0.000002
        assert any(s.state=="在线" for s in hass.states.async_all("sensor"))
        assert query.call_count==1

@pytest.mark.asyncio
async def test_cached_snapshot_on_reload_failure_and_partial_success(hass):
    from pytest_homeassistant.common import MockConfigEntry
    from custom_components.vehicle_bridge.transport import NetworkError
    from datetime import datetime, timezone
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":SESSION,"interval":30})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",
               return_value=PollResult(state=RAW,session=SESSION)) as query:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.data["last_snapshot"]["values"]["fuel"]==43.0
        assert "position" not in entry.data["last_snapshot"]["values"]
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator=entry.runtime_data
        assert query.call_count==1
        assert coordinator.data["fuel"]==43.0
        assert coordinator.snapshot_cached
        assert 0 < coordinator.update_interval.total_seconds() <= 1800
        # Simulate prior interval elapsed without making actual network calls.
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":0})
        query.return_value=PollResult(session=SESSION,error=NetworkError("test"))
        await coordinator.async_refresh()
        assert coordinator.data["fuel"]==43.0
        assert "网络" in coordinator.status and coordinator.snapshot_cached
        assert any(s.state=="43.0" for s in hass.states.async_all("sensor"))
        # Successful partial data must invalidate just the missing measurement.
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":0})
        query.return_value=PollResult(state={"vin":VIN,"oilSurplus":"44","odometer":"12345"},session=SESSION)
        await coordinator.async_refresh()
        assert coordinator.data["fuel"]==44.0 and "range" not in coordinator.data
        assert not coordinator.snapshot_cached
        assert any(s.state=="unavailable" and "剩余续航" in s.name for s in hass.states.async_all("sensor"))
        # An explicit limit leaves cached state but makes no extra request.
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":0})
        query.return_value=PollResult(session=SESSION,error=TooMany("test"))
        await coordinator.async_refresh()
        calls=query.call_count
        await coordinator.async_refresh()
        assert query.call_count==calls
        assert coordinator.data["fuel"]==44.0 and coordinator.snapshot_cached

@pytest.mark.asyncio
async def test_first_setup_location_online_debug_and_expiry(hass):
    import time
    flow=await hass.config_entries.flow.async_init(DOMAIN,context={"source":SOURCE_USER})
    form=await hass.config_entries.flow.async_configure(flow["flow_id"],{"brand":"chery","mode":"chery_sdk"})
    with patch("custom_components.vehicle_bridge.config_flow.login_chery",return_value=AccountResult(SESSION,[{"vin":VIN,"platform":"1"}])):
        form=await hass.config_entries.flow.async_configure(flow["flow_id"],{"phone":PHONE,"password":PASSWORD})
    assert form["step_id"]=="chery_vehicle"
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",return_value=PollResult(state={**RAW,"online":"1"},session=SESSION)) as query:
        result=await hass.config_entries.flow.async_configure(flow["flow_id"],
            {"vehicle":"0","interval":30,"coordinate_mode":"gcj02","online_encoding":"0_online","debug_enabled":True})
        await hass.async_block_till_done()
        entry=result["result"]
        coordinator=entry.runtime_data
        assert entry.data["coordinate_mode"]=="gcj02"
        assert entry.data["online_encoding"]=="0_online"
        assert time.time()<entry.data["debug_until"]<=time.time()+1800
        assert coordinator.interval_seconds==300
        assert coordinator._effective_interval(entry.data["debug_until"]+1)==1800
        assert coordinator.data["online"]=="离线" and "position" in coordinator.data
        assert query.call_count==1
        await coordinator.async_refresh()
        assert query.call_count==1
        # At 4 minutes still respect cooldown, at 6 minutes use new coordinates.
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":time.time()-240})
        await coordinator.async_refresh()
        assert query.call_count==1
        first_tracker=hass.states.async_all("device_tracker")[0]
        query.return_value=PollResult(state={**RAW,"lat":31.456,"lon":105.456,"time":"2026-12-31T08:00:00+00:00"},session=SESSION)
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":time.time()-360})
        await coordinator.async_refresh()
        assert query.call_count==2
        tracker=hass.states.async_all("device_tracker")[0]
        assert tracker.attributes["latitude"]!=first_tracker.attributes["latitude"]
        assert tracker.attributes["effective_interval_minutes"]==5
        assert tracker.attributes["vehicle_report_time"]=="2026-12-31T08:00:00+00:00"
        # A 429 during the fast window must preserve the last location and block further calls.
        query.return_value=PollResult(session=SESSION,error=TooMany("synthetic"))
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":time.time()-360})
        await coordinator.async_refresh()
        assert query.call_count==3 and entry.data["retry_after"]>time.time()+3500
        assert coordinator.snapshot_cached
        assert hass.states.async_all("device_tracker")[0].attributes["latitude"]==tracker.attributes["latitude"]
        await coordinator.async_refresh()
        assert query.call_count==3
        hass.config_entries.async_update_entry(entry,data={**entry.data,"retry_after":0})
        # Debug expiry restores 30-min restriction; do not issue an early read.
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":time.time()-660,"debug_until":time.time()-1})
        await coordinator.async_refresh()
        assert query.call_count==3 and coordinator.interval_seconds==1800

@pytest.mark.asyncio
async def test_change_map_and_status_without_second_request(hass):
    from pytest_homeassistant.common import MockConfigEntry
    from custom_components.vehicle_bridge.coordinate import wgs2gcj
    lat,lon=wgs2gcj(31.2,121.5)
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":SESSION,"interval":30})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",
               return_value=PollResult(state={**RAW,"lat":lat,"lon":lon,"online":"1"},session=SESSION)) as query:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert not hass.states.async_all("device_tracker")
        flow=await hass.config_entries.options.async_init(entry.entry_id)
        result=await hass.config_entries.options.async_configure(flow["flow_id"],
            {"interval":30,"coordinate_mode":"gcj02","online_encoding":"0_online","debug_enabled":False})
        assert result["type"]==FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert query.call_count==1
        tracker=hass.states.async_all("device_tracker")[0]
        assert abs(tracker.attributes["latitude"]-31.2)<0.000002
        assert abs(tracker.attributes["longitude"]-121.5)<0.000002
        assert any(s.state=="离线" for s in hass.states.async_all("sensor"))
        assert entry.runtime_data.snapshot_cached
        assert entry.runtime_data.data["fuel"]==43.0
        flow=await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(flow["flow_id"],
            {"interval":30,"coordinate_mode":"off","online_encoding":"0_online","debug_enabled":False})
        await hass.async_block_till_done()
        assert "position" not in entry.data["last_snapshot"]["values"]
        assert query.call_count==1

def test_sdk_401_stage_and_renewal_are_distinct():
    from custom_components.vehicle_bridge.chery_sdk import CheryAuthError
    vehicle_list=app_ok([{"vin":VIN,"platform":"1"}])
    rejected=MockOpener((_VEHICLES,vehicle_list),(_DTSP,401))
    out=query_chery_sdk(SESSION,VIN,"1",opener=rejected)
    assert isinstance(out.error,CheryAuthError)
    assert (out.error.stage,out.error.kind,out.error.code)==("vehicle_state","http_auth","401")
    assert len(rejected.calls)==2
    recovered=MockOpener((_VEHICLES,vehicle_list),(_SDK_TOKEN,app_ok(SDK)),(_DTSP,{"resultCode":"200","data":RAW}))
    out=query_chery_sdk({**SESSION,"sdk":{}},VIN,"1",opener=recovered)
    assert out.error is None and out.state["vin"]==VIN
    assert len(recovered.calls)==3
    expired={**SESSION,"app":{**APP,"expireAt":1}}
    failed_refresh=MockOpener((_REFRESH,401))
    out=query_chery_sdk(expired,VIN,"1",opener=failed_refresh)
    assert (out.error.stage,out.error.kind,out.error.code)==("app_refresh","http_auth","401")
    assert len(failed_refresh.calls)==1
    business=MockOpener((_VEHICLES,vehicle_list),(_DTSP,{"resultCode":"A08980","resultMessage":PHONE}))
    out=query_chery_sdk(SESSION,VIN,"1",opener=business)
    assert (out.error.stage,out.error.kind,out.error.code)==("vehicle_state","business","A08980")
    assert PHONE not in str(out.error)

@pytest.mark.asyncio
async def test_sdk_recovery_normal_interval_and_persistent_failure(hass):
    from pytest_homeassistant.common import MockConfigEntry
    from custom_components.vehicle_bridge.chery_sdk import CheryAuthError
    from custom_components.vehicle_bridge.diagnostics import async_get_config_entry_diagnostics
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":SESSION,"interval":30})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",
               return_value=PollResult(state=RAW,session=SESSION)) as query:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator=entry.runtime_data
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":0})
        query.return_value=PollResult(session=SESSION,error=CheryAuthError("vehicle_state","401",kind="http_auth"))
        await coordinator.async_refresh()
        assert not entry.data.get("paused") and entry.data["chery_sdk_recovery_pending"]
        assert entry.data["session"]["sdk"]=={}
        assert coordinator.snapshot_cached and coordinator.data["fuel"]==43.0
        await coordinator.async_refresh()
        assert query.call_count==2
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator=entry.runtime_data
        assert query.call_count==2
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":0})
        await coordinator.async_refresh()
        assert query.call_count==3
        assert entry.data["paused"]
        assert "401" in coordinator.status and "车辆状态查询" in coordinator.status
        await coordinator.async_refresh()
        assert query.call_count==3 and "401" in coordinator.status
        diag=await async_get_config_entry_diagnostics(hass,entry)
        assert "401" in diag["authorization_failure"]
        assert PHONE not in json.dumps(diag)
        assert "synthetic" not in json.dumps(diag)

@pytest.mark.asyncio
async def test_sdk_recovery_success_resets_guard(hass):
    from pytest_homeassistant.common import MockConfigEntry
    from custom_components.vehicle_bridge.chery_sdk import CheryAuthError
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":SESSION,"interval":30})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",
               return_value=PollResult(state=RAW,session=SESSION)) as query:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator=entry.runtime_data
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":0})
        query.return_value=PollResult(session=SESSION,error=CheryAuthError("vehicle_state","401",kind="http_auth"))
        await coordinator.async_refresh()
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":0})
        query.return_value=PollResult(state=RAW,session=SESSION)
        await coordinator.async_refresh()
        assert not entry.data["chery_sdk_recovery_pending"]
        assert not entry.data["chery_failure"]
        assert not coordinator.snapshot_cached
        assert query.call_count==3
        # Rejected APP refresh is not eligible for SDK recovery.
        hass.config_entries.async_update_entry(entry,data={**entry.data,"last_attempt":0})
        query.return_value=PollResult(session=SESSION,error=CheryAuthError("app_refresh","401",kind="http_auth"))
        await coordinator.async_refresh()
        assert entry.data["paused"]
        assert "APP 会话续期" in coordinator.status and "401" in coordinator.status
        assert not entry.data["chery_sdk_recovery_pending"]

def test_engine_assessment_never_guesses_from_motion():
    from datetime import datetime, timezone, timedelta
    from custom_components.vehicle_bridge.model import decode_chery_sdk, engine_assessment
    now = datetime(2026, 12, 27, 5, tzinfo=timezone.utc)
    fresh = {**RAW, "time": now.isoformat(), "engineState": "0", "speedCar": "35"}
    values = decode_chery_sdk(fresh)
    assert values["engine_status"] == "熄火"
    assert values["engine_raw_code"] == 0
    assert engine_assessment(values, now_time=now)["engine_assessment"] == "motion_conflict"
    assert engine_assessment(values, True, now_time=now)["engine_assessment"] == "motion_conflict"
    assert engine_assessment(values, now_time=now + timedelta(minutes=31))["engine_assessment"] == "motion_conflict"
    assert engine_assessment(values, now_time=now + timedelta(minutes=31))["engine_report_freshness"] == "stale_cloud_report"
    running = decode_chery_sdk({**fresh, "engineState": "1", "speedCar": 0})
    assert running["engine_status"] == "运行"
    assert engine_assessment(running, now_time=now)["engine_assessment"] == "cloud_snapshot_only"
    for bad in (None, True, "65535", "text", 2, 0.0001):
        unknown = decode_chery_sdk({**fresh, "engineState": bad})
        assert "engine_status" not in unknown
        assert engine_assessment(unknown, now_time=now)["engine_assessment"] == "code_unverified"
        assert "无法判断" in engine_assessment(unknown, now_time=now)["发动机状态说明"]
    assert engine_assessment(decode_chery_sdk({**fresh, "time": None, "speedCar": 0}), now_time=now)["engine_assessment"] == "report_time_unverified"
    assert engine_assessment(decode_chery_sdk({**fresh, "speedCar": 255}), now_time=now)["engine_assessment"] == "cloud_snapshot_only"


@pytest.mark.asyncio
async def test_engine_native_entity_and_cache_diagnostics(hass):
    from datetime import datetime, timezone
    from pytest_homeassistant.common import MockConfigEntry
    from homeassistant.helpers import entity_registry as er
    from custom_components.vehicle_bridge.diagnostics import async_get_config_entry_diagnostics
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":SESSION,"interval":30})
    entry.add_to_hass(hass)
    sample={**RAW, "time":datetime.now(timezone.utc).isoformat(), "engineState":0, "speedCar":51}
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",return_value=PollResult(state=sample,session=SESSION)) as query:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        eid=er.async_get(hass).async_get_entity_id("sensor",DOMAIN,f"{entry.entry_id}_engine_status")
        assert eid
        state=hass.states.get(eid)
        assert state.state=="待核实"
        assert state.attributes["engine_last_observed"]=="熄火"
        assert state.attributes["engine_assessment"]=="motion_conflict"
        assert "待核实" in state.attributes["发动机状态说明"]
        diag=await async_get_config_entry_diagnostics(hass,entry)
        assert diag["engine"]["engine_raw_code"]==0
        assert "speedCar" not in repr(diag) and VIN not in repr(diag)
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert query.call_count==1
        state=hass.states.get(eid)
        assert state.state=="待核实" and state.attributes["engine_assessment"]=="motion_conflict"
        assert state.attributes["cached_snapshot"] is True
        assert state.attributes["engine_last_observed"]=="熄火"


@pytest.mark.parametrize("engine,speed,age,expected,reason,freshness", [
    (0, 0, 16529, "熄火（上次上报）", "stale_cloud_report", "stale_cloud_report"),
    (1, 0, 16529, "运行（上次上报）", "stale_cloud_report", "stale_cloud_report"),
    (0, 0, 60, "熄火", "cloud_snapshot_only", "cloud_snapshot_only"),
    (1, 35, 60, "运行", "cloud_snapshot_only", "cloud_snapshot_only"),
    (0, 35, 16529, "待核实", "motion_conflict", "stale_cloud_report"),
    (0, 35, None, "待核实", "motion_conflict", "report_time_unverified"),
    (0, 0, None, "熄火（上次上报）", "report_time_unverified", "report_time_unverified"),
    (1, 0, -3600, "运行（上次上报）", "report_time_unverified", "report_time_unverified"),
])
@pytest.mark.asyncio
async def test_engine_native_historical_and_conflict_display(hass, engine, speed, age, expected, reason, freshness):
    from datetime import datetime, timezone, timedelta
    from pytest_homeassistant.common import MockConfigEntry
    from homeassistant.helpers import entity_registry as er
    entry = MockConfigEntry(domain=DOMAIN, unique_id="chery_chery_sdk", title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":SESSION,"interval":30})
    entry.add_to_hass(hass)
    report = None if age is None else (datetime.now(timezone.utc)-timedelta(seconds=age)).isoformat()
    sample = {**RAW, "time":report, "engineState":engine, "speedCar":speed}
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk", return_value=PollResult(state=sample,session=SESSION)) as query:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        eid = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_engine_status")
        state = hass.states.get(eid)
        assert state.state == expected
        assert state.attributes["engine_assessment"] == reason
        assert state.attributes["engine_report_freshness"] == freshness
        assert state.attributes["engine_raw_code"] == engine
        assert state.attributes["engine_last_observed"] == ("熄火" if engine == 0 else "运行")
        assert state.attributes["cached_snapshot"] is False
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert query.call_count == 1
        state = hass.states.get(eid)
        assert state.attributes["cached_snapshot"] is True
        assert state.attributes["engine_report_freshness"] == freshness
        if reason == "motion_conflict":
            assert state.state == "待核实"
            assert state.attributes["engine_assessment"] == "motion_conflict"
        else:
            assert state.state == ("熄火（上次上报）" if engine == 0 else "运行（上次上报）")
            assert state.attributes["engine_assessment"] == "cached_snapshot"

"""Check-in tests: synthetic account and fake HTTP only."""
from copy import deepcopy
from urllib.parse import urlsplit, parse_qs
from unittest.mock import patch
import base64
import json
import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry
from custom_components.vehicle_bridge.chery_checkin import URL, sign_chery, CheckinResult
from custom_components.vehicle_bridge.chery_sdk import PollResult
from custom_components.vehicle_bridge.const import DOMAIN
from test_chery_sdk import SESSION, RAW, VIN, MockOpener, app_ok, _VEHICLES

TOKEN = "synthetic" + "A"*23

def session():
    data = deepcopy(SESSION)
    data["app"]["accessToken"] = TOKEN
    return data

def unseal(value):
    from chery_vehicle_sdk import Config
    key = base64.b64decode(Config.bundled().app_body_key_base64)
    blob = base64.b64decode(value.replace("-", "+"))
    cipher = Cipher(algorithms.AES(key), modes.CBC(blob[:16])).decryptor()
    plain = cipher.update(blob[16:]) + cipher.finalize()
    p = PKCS7(128).unpadder()
    return (p.update(plain) + p.finalize()).decode()

def test_checkin_single_allowed_request():
    net=MockOpener((("POST",URL),app_ok({"private":"not returned"})))
    with patch("requests.sessions.Session.request",side_effect=AssertionError("unrestricted transport forbidden")):
        result = sign_chery(session(),opener=net)
    assert result.accepted
    assert len(net.calls)==1
    _, req=net.calls[0]
    assert urlsplit(req.full_url).hostname=="mobile-consumer-sapp.chery.cn"
    assert unseal(parse_qs(urlsplit(req.full_url).query)["encryptParam"][0])=="access_token="+TOKEN+"&"
    assert json.loads(unseal(req.data.decode()))=={"eventCode":"SJ10002"}
    assert req.get_header("Authorization")=="Bearer "+TOKEN
    assert TOKEN not in repr(result) and TOKEN not in req.full_url

@pytest.mark.parametrize("response",[401,429,302,{"status":"403","message":"secret "+TOKEN}])
def test_checkin_reject_no_retry(response):
    net=MockOpener((("POST",URL),response))
    result=sign_chery(session(),opener=net)
    assert not result.accepted and len(net.calls)==1
    assert TOKEN not in result.status

def test_checkin_invalid_session_no_request():
    for data in [SESSION,{**session(),"app":{**session()["app"],"expireAt":1}}]:
        net=MockOpener()
        assert not sign_chery(data,opener=net).accepted
        assert not net.calls

@pytest.mark.asyncio
async def test_button_and_auto_switch_native(hass):
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":session(),"interval":30})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",return_value=PollResult(state=RAW,session=session())) as read, \
         patch("custom_components.vehicle_bridge.chery_checkin.sign_chery",return_value=CheckinResult(True,"签到请求成功")) as sign, \
         patch("custom_components.vehicle_bridge.switch.async_track_utc_time_change",return_value=lambda: None) as track, \
         patch("custom_components.vehicle_bridge.chery_checkin.china_day",return_value="2026-12-24") as date:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        btn=hass.states.async_all("button")[0]
        sw=hass.states.async_all("switch")[0]
        daily=track.call_args.args[1]
        assert track.call_args.kwargs=={"hour":1,"minute":0,"second":0}
        assert sw.state=="off" and sign.call_count==0
        await daily(None)
        assert sign.call_count==0
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call("switch","turn_on",{"entity_id":sw.entity_id},blocking=True)
        await hass.services.async_call("button","press",{"entity_id":btn.entity_id},blocking=True)
        await hass.async_block_till_done()
        assert sign.call_count==1
        assert entry.data["checkin_day"]=="2026-12-24"
        assert entry.data["checkin_validated"] is True
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call("button","press",{"entity_id":btn.entity_id},blocking=True)
        await hass.services.async_call("switch","turn_on",{"entity_id":sw.entity_id},blocking=True)
        await daily(None)
        assert sign.call_count==1
        date.return_value="2026-12-25"
        await daily(None)
        assert sign.call_count==2
        await daily(None)
        assert sign.call_count==2
        date.return_value="2026-12-26"
        sign.return_value=CheckinResult(False,"签到 HTTP 429，停止")
        await daily(None)
        assert sign.call_count==3 and entry.data["checkin_auto"] is False
        assert entry.data["paused"] is False if "paused" in entry.data else True
        assert read.call_count==1
        assert not any(TOKEN in repr(s.attributes) for s in hass.states.async_all())
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

@pytest.mark.asyncio
async def test_catchup_reload_and_schedule_dedup(hass):
    from datetime import datetime, timezone
    from asyncio import gather
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":session(),
              "interval":30,"checkin_auto":True,"checkin_validated":True})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",return_value=PollResult(state=RAW,session=session())) as read, \
         patch("custom_components.vehicle_bridge.chery_checkin.sign_chery",return_value=CheckinResult(True,"签到请求成功")) as sign, \
         patch("custom_components.vehicle_bridge.switch.async_track_utc_time_change",return_value=lambda:None) as track, \
         patch("custom_components.vehicle_bridge.chery_checkin.datetime", wraps=datetime) as clock:
        # Before 09:00 China, no catch-up. A later HA reload inside the normal
        # vehicle cooldown may catch up once, without a second vehicle request.
        clock.now.return_value=datetime(2026,12,27,0,30,tzinfo=timezone.utc)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert sign.call_count==0
        assert "尚未到" in entry.data["checkin_auto_evaluation_reason"]
        assert await hass.config_entries.async_unload(entry.entry_id)
        clock.now.return_value=datetime(2026,12,27,5,30,tzinfo=timezone.utc)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert read.call_count==1 and sign.call_count==1
        assert entry.data["checkin_day"]=="2026-12-27"
        assert entry.data["checkin_auto_result"]=="签到请求成功"
        # Scheduler racing a refresh must not duplicate a request.
        clock.now.return_value=datetime(2026,12,28,1,0,tzinfo=timezone.utc)
        await gather(track.call_args.args[1](None), entry.runtime_data.async_refresh())
        assert sign.call_count==2
        assert entry.data["checkin_day"]=="2026-12-28"
        assert entry.data["checkin_auto_result"]=="签到请求成功"
        assert read.call_count==1
        await track.call_args.args[1](None)
        assert sign.call_count==2
        assert "今日已尝试" in entry.data["checkin_auto_evaluation_reason"]


@pytest.mark.asyncio
async def test_auto_skip_expired_or_paused_and_unknown_no_retry(hass):
    from datetime import datetime, timezone
    expired={**session(),"app":{**session()["app"],"expireAt":1}}
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":expired,
              "interval":30,"checkin_auto":True,"checkin_validated":True})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",return_value=PollResult(state=RAW,session=expired)) as read, \
         patch("custom_components.vehicle_bridge.chery_checkin.sign_chery",return_value=CheckinResult(False,"结果未知，不自动重试")) as sign, \
         patch("custom_components.vehicle_bridge.switch.async_track_utc_time_change",return_value=lambda:None) as track, \
         patch("custom_components.vehicle_bridge.chery_checkin.datetime", wraps=datetime) as clock:
        clock.now.return_value=datetime(2026,12,27,5,30,tzinfo=timezone.utc)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert sign.call_count==0 and not entry.data.get("checkin_day")
        assert "过期" in entry.data["checkin_auto_evaluation_reason"]
        hass.config_entries.async_update_entry(entry,data={**entry.data,"session":session(),"paused":True})
        await track.call_args.args[1](None)
        assert sign.call_count==0 and "暂停" in entry.data["checkin_auto_evaluation_reason"]
        hass.config_entries.async_update_entry(entry,data={**entry.data,"paused":False})
        await track.call_args.args[1](None)
        assert sign.call_count==1 and entry.data["checkin_auto"] is False
        assert entry.data["checkin_day"]=="2026-12-27"
        assert "未知" in entry.data["checkin_auto_result"]
        await track.call_args.args[1](None)
        assert sign.call_count==1 and read.call_count==1


@pytest.mark.asyncio
@pytest.mark.parametrize("same_account,enabled",[(True,True),(True,False),(False,True)])
async def test_reconfigure_preserves_only_same_account_consent(hass,same_account,enabled):
    from datetime import datetime, timezone
    from homeassistant.config_entries import SOURCE_RECONFIGURE
    from homeassistant.data_entry_flow import FlowResultType
    from test_chery_sdk import AccountResult, PHONE, PASSWORD
    prior=session()
    new={**prior,"phone":PHONE if same_account else "13900000001"}
    entry=MockConfigEntry(domain=DOMAIN,unique_id="chery_chery_sdk",title="Chery",
        data={"brand":"chery","mode":"chery_sdk","vin":VIN,"protocol":"1","session":prior,
              "interval":30,"checkin_auto":enabled,"checkin_validated":True,
              "checkin_day":"2026-12-27","checkin_result":"签到已记录","checkin_auto_result":"旧结果"})
    entry.add_to_hass(hass)
    with patch("custom_components.vehicle_bridge.coordinator.query_chery_sdk",return_value=PollResult(state=RAW,session=prior)) as read, \
         patch("custom_components.vehicle_bridge.config_flow.login_chery",return_value=AccountResult(new,[{"vin":VIN,"platform":"1"}])), \
         patch("custom_components.vehicle_bridge.chery_checkin.sign_chery") as sign, \
         patch("custom_components.vehicle_bridge.chery_checkin.datetime", wraps=datetime) as clock:
        clock.now.return_value=datetime(2026,12,27,5,30,tzinfo=timezone.utc)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        flow=await hass.config_entries.flow.async_init(DOMAIN,context={"source":SOURCE_RECONFIGURE,"entry_id":entry.entry_id})
        await hass.config_entries.flow.async_configure(flow["flow_id"],{"brand":"chery","mode":"chery_sdk"})
        await hass.config_entries.flow.async_configure(flow["flow_id"],{"phone":new["phone"],"password":PASSWORD})
        result=await hass.config_entries.flow.async_configure(flow["flow_id"],{"vehicle":"0","interval":30})
        assert result["type"]==FlowResultType.ABORT
        await hass.async_block_till_done()
        assert entry.data["checkin_auto"] is (same_account and enabled)
        assert entry.data["checkin_validated"] is same_account
        assert entry.data["checkin_day"]==("2026-12-27" if same_account else None)
        assert entry.data["checkin_auto_result"]==("旧结果" if same_account else None)
        assert sign.call_count==0

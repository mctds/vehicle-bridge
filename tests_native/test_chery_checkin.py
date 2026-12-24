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

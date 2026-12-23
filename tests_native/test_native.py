import json
from unittest.mock import patch
import pytest
from homeassistant.config_entries import SOURCE_USER, SOURCE_RECONFIGURE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.const import STATE_UNAVAILABLE
from pytest_homeassistant.common import MockConfigEntry
from custom_components.vehicle_bridge.const import DOMAIN
from custom_components.vehicle_bridge.transport import TARGETS, Rejected, TooMany, validate
from custom_components.vehicle_bridge.model import DEMO

pytestmark = pytest.mark.asyncio

def geely_req():
    return {"url": TARGETS["geely"], "method": "POST",
            "headers": {"content-type": "application/json", "token": "synthetic-only"},
            "body": json.dumps({"clientType":2,"statusType":"local","dataTypeList":["all"],"vin":"SYNTHETXC12345678"})}

def chery_req():
    return {"url": TARGETS["chery"], "method": "POST",
            "headers": {"content-type": "application/json", "access_token": "synthetic-only"},
            "body": json.dumps({"appId":"demo","data":json.dumps({"vin":"SYNTHETXC12345678"}),"requestId":"demo","version":"1","sign":"synthetic-only"})}

async def add_demo(hass, brand):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source":SOURCE_USER})
    assert flow["type"] == FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"brand":brand,"mode":"demo"})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return result["result"]

async def test_demo_entities(hass):
    with patch("custom_components.vehicle_bridge.coordinator.query") as query:
        geely = await add_demo(hass, "geely")
        chery = await add_demo(hass, "chery")
        assert len(hass.states.async_all("sensor")) == 21
        assert any(s.state == "78.0" for s in hass.states.async_all("sensor"))
        assert any(s.state == "482.0" for s in hass.states.async_all("sensor"))
        assert not hass.states.async_all("device_tracker")
        assert not query.called
        assert geely.unique_id == "geely_demo"
        assert chery.unique_id == "chery_demo"
        assert await hass.config_entries.async_unload(geely.entry_id)
        assert not query.called

async def test_duplicate_demo(hass):
    await add_demo(hass, "geely")
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source":SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"brand":"geely","mode":"demo"})
    assert result["type"] == FlowResultType.ABORT

async def test_live_validation_flow(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source":SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"brand":"geely","mode":"live"})
    assert result["step_id"] == "authorized_query"
    request = geely_req()
    request["url"] = "https://example.com/command"
    with patch("custom_components.vehicle_bridge.coordinator.query") as query:
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"request":json.dumps(request),"interval":30})
        assert result["errors"]["request"] == "invalid_request"
        assert not query.called

async def build_live(hass, brand="geely", **kwargs):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=brand+"_live", title=brand,
            data={"brand":brand,"mode":"live","interval":30,"request":geely_req() if brand=="geely" else chery_req(),**kwargs})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry

async def test_live_refresh_limit_and_diagnostics(hass):
    with patch("custom_components.vehicle_bridge.coordinator.query",return_value=DEMO["geely"]) as query:
        entry = await build_live(hass)
        assert query.call_count == 1
        await entry.runtime_data.async_refresh()
        assert query.call_count == 1
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert query.call_count == 1
        from custom_components.vehicle_bridge.diagnostics import async_get_config_entry_diagnostics
        diag = await async_get_config_entry_diagnostics(hass,entry)
        assert "synthetic-only" not in json.dumps(diag)
        assert "request" not in diag

async def test_auth_pause_persists(hass):
    with patch("custom_components.vehicle_bridge.coordinator.query",side_effect=Rejected("sensitive info")) as query:
        entry = await build_live(hass)
        assert entry.data["paused"]
        await entry.runtime_data.async_refresh()
        assert query.call_count == 1
        assert all(s.state == STATE_UNAVAILABLE for s in hass.states.async_all("sensor"))

async def test_rate_limit(hass):
    with patch("custom_components.vehicle_bridge.coordinator.query",side_effect=TooMany("sensitive info")) as query:
        entry = await build_live(hass)
        assert entry.data["retry_after"] > 0
        await entry.runtime_data.async_refresh()
        assert query.call_count == 1

async def test_tracker_only_when_confirmed(hass):
    with patch("custom_components.vehicle_bridge.coordinator.query",return_value=DEMO["chery"]):
        entry = await build_live(hass, "chery", verified_wgs84=True)
        trackers = hass.states.async_all("device_tracker")
        assert len(trackers) == 1
        assert trackers[0].attributes["latitude"] == 30.123
        assert trackers[0].attributes["longitude"] == 104.123

async def test_reconfigure(hass):
    with patch("custom_components.vehicle_bridge.coordinator.query",side_effect=Rejected("sensitive info")):
        entry = await build_live(hass)
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source":SOURCE_RECONFIGURE,"entry_id":entry.entry_id})
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"brand":"geely","mode":"live"})
    assert result["step_id"] == "authorized_query"
    request = geely_req()
    request["headers"]["token"] = "new-synthetic-only"
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"request":json.dumps(request),"interval":30})
    assert result["type"] == FlowResultType.ABORT
    await hass.async_block_till_done()
    assert entry.data["request"]["headers"]["token"] == "new-synthetic-only"
    assert entry.data["paused"] is False
    assert entry.data["last_attempt"] > 0

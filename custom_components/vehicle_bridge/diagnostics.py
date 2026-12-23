"""Never expose the query, VIN, coordinates, or vehicle data in diagnostics."""
async def async_get_config_entry_diagnostics(hass, entry):
    return {"version": "0.3.0b1", "brand": entry.data["brand"],
            "mode": entry.data["mode"], "paused": bool(entry.data.get("paused")),
            "interval": entry.data.get("interval", 30)}

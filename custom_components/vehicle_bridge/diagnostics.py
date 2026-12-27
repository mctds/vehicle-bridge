"""Never expose the query, VIN, coordinates, or actual measurement values."""
async def async_get_config_entry_diagnostics(hass, entry):
    result = {"version": "0.4.0b10", "brand": entry.data["brand"],
              "mode": entry.data["mode"], "paused": bool(entry.data.get("paused")),
              "interval": entry.options.get("interval", entry.data.get("interval", 30))}
    if entry.data["mode"] == "geely_sdk":
        coordinator=getattr(entry,"runtime_data",None)
        result["snapshot_cached"]=bool(getattr(coordinator,"snapshot_cached",False))
        result["data_status"]=getattr(coordinator,"status","未初始化")
        result["effective_interval"]=getattr(coordinator,"interval_seconds",1800)//60
    if entry.data["mode"] == "chery_sdk":
        coordinator = getattr(entry, "runtime_data", None)
        # Only the unconfirmed 0/1 online enum for the owner to compare with
        # the App; never include actual coordinates/measurements or credentials.
        result["online_code_unverified"] = getattr(coordinator, "chery_online_code", None)
        result["location_sample_available"] = bool(getattr(coordinator, "chery_coordinate_sample", None))
        result["snapshot_cached"] = bool(getattr(coordinator,"snapshot_cached",False))
        result["data_status"] = getattr(coordinator,"status","未初始化")
        result["effective_interval"] = getattr(coordinator,"interval_seconds",1800)//60
        from .model import engine_assessment
        from .chery_checkin import local_result
        values = getattr(coordinator, "data", None) or {}
        result["engine"] = {**engine_assessment(values, result["snapshot_cached"]),
                            "last_successful_read": values.get("fetched_time")}
        result["checkin"] = local_result(entry)
        result["sdk_recovery_pending"] = bool(entry.data.get("chery_sdk_recovery_pending"))
        result["authorization_failure"] = coordinator._chery_failure_label() if coordinator and entry.data.get("chery_failure") else None
    return result

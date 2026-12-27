"""Independent schema adapter; deliberately only accepts known, bounded read fields."""
import json, math
from datetime import datetime, timezone, timedelta
import re

FIELDS = {
 'battery': ('动力电量','%','battery'), 'fuel': ('剩余油量',None,None),
 'range': ('剩余续航','km','distance'), 'odometer': ('总里程','km','distance'),
 'tire_fl': ('左前胎压','kPa','pressure'), 'tire_fr': ('右前胎压','kPa','pressure'),
 'tire_rl': ('左后胎压','kPa','pressure'), 'tire_rr': ('右后胎压','kPa','pressure'),
 'lock_code': ('车锁原始状态码',None,None), 'door_fl_code': ('左前门原始码',None,None),
 'door_fr_code': ('右前门原始码',None,None), 'door_rl_code': ('左后门原始码',None,None),
 'door_rr_code': ('右后门原始码',None,None), 'charge_code': ('充电原始状态码',None,None),
 'source_time': ('车辆上报时间',None,'timestamp'), 'fetched_time': ('读取时间',None,'timestamp'),
}
def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')
def number(v,lo,hi,precision=3):
 if isinstance(v,bool): return None
 try:
  x=float(v)
  return round(x,precision) if math.isfinite(x) and lo<=x<=hi else None
 except (ValueError,TypeError,OverflowError): return None

def code(v):
 if isinstance(v,bool): return int(v)
 x=number(v,0,255)
 return int(x) if x is not None and int(x)==x else None

def stamp(v):
 try:
  if isinstance(v,(int,float)) and not isinstance(v,bool):
   if v>1e11: v=v/1000
   d=datetime.fromtimestamp(v,tz=timezone.utc)
  elif isinstance(v,str):
   d=datetime.fromisoformat(v.replace('Z','+00:00'))
   if d.tzinfo is None: return None
  else: return None
  if not 2000 <= d.year <= 2100: return None
  return d.astimezone(timezone.utc).isoformat(timespec='seconds')
 except (ValueError,TypeError,OverflowError,OSError):return None

def obj(v):
 if isinstance(v,str):
  try: v=json.loads(v)
  except ValueError: return {}
 return v if isinstance(v,dict) else {}

def decode(brand,payload,location=False,coordinate='unknown'):
 if not isinstance(payload,dict):raise ValueError('不是有效车况 JSON')
 # API success is checked separately from response parsing; naked sample supported offline.
 if brand=='geely':
  if 'code' in payload and str(payload['code']).lower() not in ('0','success'): raise ValueError('车企拒绝请求；请检查授权')
  raw=obj(payload.get('data',payload)); basic=obj(raw.get('basicVehicleStatus')); batt=obj(raw.get('vehicleBatteryStatus')); door=obj(raw.get('vehicleDoorCoverStatus'))
  out={'battery':number(batt.get('chargeLevel'),0,100),'range':number(basic.get('distanceToEmptyOnBatteryOnly'),0,2000),'odometer':number(basic.get('odometer'),0,3000000),'lock_code':code(door.get('doorLockStatusDriver')),'charge_code':code(batt.get('chargingStatus')),'source_time':stamp(raw.get('time') or raw.get('timestamp'))}
  # No speculative decoding of encrypted/unknown Geely coordinates.
  lat=lon=None
 elif brand=='chery':
  if 'resultCode' in payload and str(payload['resultCode']) not in ('0','200'): raise ValueError('车企拒绝请求；请检查授权')
  raw=obj(payload.get('data',payload));out={'range':number(raw.get('mileageSurplus'),0,2000),'odometer':number(raw.get('odometer'),0,3000000),'fuel':number(raw.get('oilSurplus'),0,200),'lock_code':code(raw.get('doorLock')),'source_time':stamp(raw.get('time'))}
  for k,f in [('tire_fl','leftFrontTyrekPa'),('tire_fr','rightFrontTyrekPa'),('tire_rl','leftRearTyrekPa'),('tire_rr','rightRearTyrekPa')]:out[k]=number(raw.get(f),0,1000)
  for k,f in [('door_fl_code','frontLeftDoor'),('door_fr_code','frontRightDoor'),('door_rl_code','backLeftDoor'),('door_rr_code','backRightDoor')]:out[k]=code(raw.get(f))
  lat,lon=number(raw.get('lat'),-90,90,6),number(raw.get('lon'),-180,180,6)
 else:raise ValueError('未知品牌')
 result={k:v for k,v in out.items() if v is not None}
 # Unknown coordinate system won't be presented as a real HA position.
 if location and coordinate=='wgs84' and lat not in (None,0) and lon not in (None,0):result['position']={'latitude':lat,'longitude':lon}
 if not result or set(result)<= {'source_time'}:raise ValueError('没有识别到已验证结构的状态字段')
 result['fetched_time']=now();return result

DEMO={
 'geely':{'code':0,'data':{'vehicleBatteryStatus':{'chargeLevel':78},'basicVehicleStatus':{'distanceToEmptyOnBatteryOnly':326,'odometer':12840},'vehicleDoorCoverStatus':{'doorLockStatusDriver':'2'}}},
 'chery':{'resultCode':0,'data':{'mileageSurplus':482,'odometer':28315,'oilSurplus':43,'leftFrontTyrekPa':234,'rightFrontTyrekPa':236,'leftRearTyrekPa':240,'rightRearTyrekPa':239,'doorLock':1,'frontLeftDoor':0,'frontRightDoor':0,'lat':30.123,'lon':104.123}}
}

# SDK mode has its own user-facing schema matching the China Chery App.
# Legacy demo/manual and Geely fields are intentionally unaffected.
CHERY_APP_FIELDS = {
    "fuel": ("剩余油量", "%", None),
    "range": ("剩余续航", "km", "distance"),
    "odometer": ("总里程", "km", "distance"),
    "average_fuel": ("百公里耗油", "L/100km", None),
    "source_time": ("车辆最后上报时间", None, "timestamp"),
    "online": ("车辆在线状态", None, None),
    "lock_status": ("车锁状态", None, None),
    "doors_status": ("车门状态", None, None),
    "windows_status": ("车窗状态", None, None),
    "sunroof_status": ("天窗状态", None, None),
    "trunk_status": ("尾门状态", None, None),
    "hood_status": ("前车盖状态", None, None),
    "engine_status": ("发动机状态", None, None),
    "air_status": ("空调状态", None, None),
}
for wheel, label in (("fl", "左前"), ("fr", "右前"), ("rl", "左后"), ("rr", "右后")):
    CHERY_APP_FIELDS[f"tire_{wheel}"] = (f"{label}胎压", "bar", "pressure")
    CHERY_APP_FIELDS[f"temp_{wheel}"] = (f"{label}胎温", "°C", "temperature")

def chery_stamp(value):
    # China App presents local wall time; timezone-bearing and epoch timestamps
    # retain their explicit timezone. Treat a bare China App wall time as CST.
    if isinstance(value, str) and re.fullmatch(r"[0-9]{10}|[0-9]{13}", value):
        return stamp(int(value))
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?", value):
        try:
            value = datetime.fromisoformat(value).replace(tzinfo=timezone(timedelta(hours=8))).isoformat()
        except ValueError:
            return None
    return stamp(value)

def state_enum(raw, key, mapping):
    value = raw.get(key)
    # No bool-to-code conversion, no guessing unusual codes.
    if isinstance(value, bool):
        return None
    return mapping.get(code(value))

def group_state(raw, keys, closed, open_codes):
    values = [state_enum(raw, key, {closed: "closed", **{k: "open" for k in open_codes}}) for key in keys]
    if "open" in values:
        return "已开"
    if all(v == "closed" for v in values):
        return "已关"
    return None

def decode_chery_sdk(raw, location=False, protocol="1", coordinate="wgs84", online_encoding="unverified"):
    """Read only documented values; DTSP state mappings backed by App comparisons."""
    if not isinstance(raw, dict) or protocol not in ("0", "1"):
        raise ValueError("invalid status")
    from chery_vehicle_sdk import vehicle_health
    result = {}
    for key, field, high in (("fuel", "oilSurplus", 100), ("range", "mileageSurplus", 2000),
                             ("odometer", "odometer", 3000000)):
        result[key] = number(raw.get(field), 0, high)
    result["source_time"] = chery_stamp(raw.get("time"))
    for key, field, labels in (
        ("lock_status", "doorLock", {0: "已锁车", 1: "已解锁"}),
        ("air_status", "airState", {0: "开启", 1: "关闭"}),
    ):
        result[key] = state_enum(raw, field, labels)
    # Keep only bounded non-identifying observations from the same response.
    # Positive plausible speed is contradictory evidence, never proof of running.
    engine = raw.get("engineState")
    try:
        raw_code = float(engine) if not isinstance(engine, bool) else None
        raw_code = int(raw_code) if raw_code is not None and math.isfinite(raw_code) and raw_code.is_integer() and 0 <= raw_code <= 255 else None
    except (TypeError, ValueError, OverflowError):
        raw_code = None
    result["engine_raw_code"] = raw_code
    result["engine_status"] = {0: "熄火", 1: "运行"}.get(raw_code)
    speed = number(raw.get("speedCar"), 0, 250)
    result["engine_motion_evidence"] = ("moving" if speed > 0 else "stationary") if speed is not None else None
    if protocol == "1":
        # DTSP observations: 0=closed and 1=open for doors/trunk/hood;
        # window 2=closed, 1=vent, 3=fully open; roof 1=closed.
        # Never infer unknown/sentinel codes from command parameters.
        result["doors_status"] = group_state(raw, ("frontLeftDoor", "frontRightDoor", "backLeftDoor", "backRightDoor"), 0, (1,))
        result["windows_status"] = group_state(raw, ("frontLeftWindowState", "frontRightWindowState", "backLeftWindowState", "backRightWindowState"), 2, (1, 3))
        result["sunroof_status"] = state_enum(raw, "sunroofState", {1: "已关", 2: "已开", 9: "翘起", 12: "翘起"})
        result["trunk_status"] = state_enum(raw, "trunkDoor", {0: "已关", 1: "已开"})
        result["hood_status"] = state_enum(raw, "hood", {0: "已关", 1: "已开"})
        # DTSP averageFuel is reported in the App as L/100km on the tested
        # model; validate the actual reading against the App after installation.
        result["average_fuel"] = number(raw.get("averageFuel"), 0, 100)
        online = raw.get("online")
        # Only explicit online values; no inference from last report age.
        if type(online) is bool:
            result["online"] = "在线" if online else "离线"
        elif isinstance(online, str) and online.lower() in ("online", "offline"):
            result["online"] = "在线" if online.lower() == "online" else "离线"
        elif type(online) in (int, str) and str(online) in ("0", "1"):
            if online_encoding == "0_offline":
                result["online"] = "在线" if str(online) == "1" else "离线"
            elif online_encoding == "0_online":
                result["online"] = "在线" if str(online) == "0" else "离线"
    health = vehicle_health(raw, "dtsp" if protocol == "1" else "ntsp")
    wheels = {"front_left": "fl", "front_right": "fr", "rear_left": "rl", "rear_right": "rr"}
    for tyre in health["tyres"]:
        wheel = wheels[tyre["position"]]
        pressure = tyre["pressure_kpa"]
        result[f"tire_{wheel}"] = round(pressure / 100, 3) if pressure is not None else None
        result[f"temp_{wheel}"] = tyre["temperature_c"]
    result = {k: v for k, v in result.items() if v is not None}
    # The SDK does not establish the coordinate system; never auto-enable map.
    lat, lon = number(raw.get("lat"), -90, 90, 6), number(raw.get("lon"), -180, 180, 6)
    if location and lat not in (None, 0) and lon not in (None, 0):
        if coordinate == "gcj02":
            from .coordinate import gcj2wgs_exact
            lat, lon = gcj2wgs_exact(lat, lon)
        if coordinate in ("wgs84", "gcj02"):
            result["position"] = {"latitude": round(lat, 6), "longitude": round(lon, 6)}
    if not result or set(result) <= {"source_time", "engine_raw_code", "engine_motion_evidence"}:
        raise ValueError("no validated vehicle status")
    result["fetched_time"] = now()
    return result

def engine_assessment(values, cached=False, *, now_time=None):
    """Report certainty of the cloud snapshot; do not infer physical engine state."""
    observed = values.get("engine_status")
    raw_code = values.get("engine_raw_code")
    motion = values.get("engine_motion_evidence", "unknown")
    report = values.get("source_time")
    age = None
    try:
        age = ((now_time or datetime.now(timezone.utc)) -
               datetime.fromisoformat(report)).total_seconds()
    except (ValueError, TypeError, OverflowError):
        pass
    if age is None or age < -300:
        freshness = "report_time_unverified"
    elif age > 1800:
        freshness = "stale_cloud_report"
    else:
        freshness = "cloud_snapshot_only"
    # Contradictory observations stay uncertain even when old or cached.
    # Age alone does not invalidate a previously reported engine code.
    if observed not in ("熄火", "运行"):
        reason = "code_unverified"
    elif observed == "熄火" and motion == "moving":
        reason = "motion_conflict"
    elif cached:
        reason = "cached_snapshot"
    else:
        reason = freshness
    explanations = {
        "code_unverified": "发动机原始码缺失或未验证，无法判断",
        "cached_snapshot": "上一次有效云端快照，不是当前发动机状态",
        "report_time_unverified": "车辆上报时间缺失或异常，无法确认时效",
        "stale_cloud_report": "车辆上报超过30分钟，非当前车况",
        "motion_conflict": "同一快照含正车速但发动机报码熄火，待核实",
        "cloud_snapshot_only": "云端上报值，非实时仪表状态",
    }
    explanation = explanations[reason]
    if cached and reason != "cached_snapshot":
        explanation += "；" + explanations["cached_snapshot"]
    if freshness != reason and freshness != "cloud_snapshot_only":
        explanation += "；" + explanations[freshness]
    return {"engine_raw_code": raw_code, "engine_motion_evidence": motion,
            "engine_last_observed": observed, "engine_assessment": reason,
            "engine_report_freshness": freshness,
            "发动机状态说明": explanation,
            "vehicle_report_time": report,
            "report_age_seconds": max(0, round(age)) if age is not None else None}


GEELY_APP_FIELDS={
    "battery":("动力电量","%","battery"),
    "range":("剩余续航","km","distance"),
    "odometer":("总里程","km","distance"),
    "lock_status":("车锁状态",None,None),
    "charge_remaining":("充满剩余时间","min",None),
    "interior_temp":("车内温度","°C","temperature"),
    "exterior_temp":("车外温度","°C","temperature"),
    "energy_consumption":("平均能耗","kWh/100km",None),
    "air_status":("空调状态",None,None),
    "source_time":("车辆上报时间",None,"timestamp"),
}

def decode_geely_sdk(payload):
    """Only VC cached fields observed in reviewed project; no encrypted GPS guess."""
    if not isinstance(payload,dict) or str(payload.get("code")).lower() not in ("0","success"):
        raise ValueError("invalid VC payload")
    raw=obj(payload.get("data"))
    battery=obj(raw.get("vehicleBatteryStatus")); basic=obj(raw.get("basicVehicleStatus"))
    door=obj(raw.get("vehicleDoorCoverStatus")); env=obj(raw.get("vehicleEnvironmentStatus"))
    running=obj(raw.get("vehicleRunningStatus")); climate=obj(raw.get("vehicleClimateStatus"))
    data={
        "battery":number(battery.get("chargeLevel"),0,100),
        "range":number(basic.get("distanceToEmptyOnBatteryOnly"),0,2000),
        "odometer":number(basic.get("odometer"),0,3000000),
        "charge_remaining":number(battery.get("timeToFullyCharged"),0,1440),
        "interior_temp":number(env.get("interiorTemp"),-60,100),
        "exterior_temp":number(env.get("exteriorTemp"),-60,100),
        "energy_consumption":number(running.get("averPowerConsumption"),0,100),
        "source_time":stamp(raw.get("time") or raw.get("timestamp")),
    }
    lock=door.get("doorLockStatusDriver")
    if type(lock) in (str,int) and str(lock) in ("1","2"):
        data["lock_status"]="已锁车" if str(lock)=="2" else "已解锁"
    ac=climate.get("preClimateActive")
    if type(ac) is bool:
        data["air_status"]="开启" if ac else "关闭"
    result={k:v for k,v in data.items() if v is not None}
    if not result or set(result)<={"source_time"}:
        raise ValueError("no recognised VC vehicle fields")
    result["fetched_time"]=now()
    return result

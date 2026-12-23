"""Independent schema adapter; deliberately only accepts known, bounded read fields."""
import json, math
from datetime import datetime, timezone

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

def decode_chery_sdk(raw, location=False):
    """Map Chery App current NTSP/DTSP fields; don't guess coordinate systems."""
    if not isinstance(raw, dict):
        raise ValueError("invalid status")
    result = decode("chery", {"resultCode": 0, "data": raw}, location=location,
                    coordinate="wgs84" if location else "unknown")
    fuel = number(raw.get("oilSurplus"), 0, 100)
    if fuel is None:
        result.pop("fuel", None)
    else:
        result["fuel"] = fuel
    if set(result) <= {"source_time", "fetched_time"}:
        raise ValueError("no validated vehicle status")
    return result

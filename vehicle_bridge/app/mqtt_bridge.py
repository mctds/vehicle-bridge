"""MQTT publishes fixed read-only entity definitions; never subscribes or sends commands."""
import json,os,re,ssl,threading,urllib.request,ipaddress
from model import FIELDS
from transport import NoRedirect

def discover_broker():
 token=os.environ.get('SUPERVISOR_TOKEN')
 if not token:raise ValueError('未连接 HA Supervisor，请手动配置本地 MQTT')
 req=urllib.request.Request('http://supervisor/services/mqtt',headers={'Authorization':'Bearer '+token})
 opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
 try:
  with opener.open(req,timeout=5) as resp:d=json.loads(resp.read(65536))['data']
  return broker_config(d)
 except Exception:raise ValueError('未找到 MQTT：请先安装并启动 Mosquitto Broker') from None

def broker_config(d):
 host=str(d.get('host','')).strip();port=d.get('port',1883)
 if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}',host):raise ValueError('无效 MQTT 主机')
 if '.' in host and not host.endswith(('.local','.lan','.home.arpa')):
  try:
   ip=ipaddress.ip_address(host)
   if not ip.is_private or ip.is_unspecified:raise ValueError('仅支持本地 MQTT')
  except ValueError:raise ValueError('仅支持本地 MQTT 地址') from None
 if isinstance(port,bool) or not str(port).isdigit() or not 1<=int(port)<=65535:raise ValueError('无效 MQTT 端口')
 user=str(d.get('username',''));password=str(d.get('password',''))
 if len(user)>160 or len(password)>512 or any(ord(c)<32 for c in user+password):raise ValueError('MQTT 凭证格式无效')
 return {'host':host,'port':int(port),'username':user,'password':password,'ssl':bool(d.get('ssl',False))}

def messages(brand,name,status,interval=30,position=False,retire=False):
 if brand not in ('geely','chery'):raise ValueError('未知车辆')
 root=f'vehicle_bridge/{brand}';device={'identifiers':[f'vehicle_bridge_{brand}'],'name':name,'manufacturer':'Vehicle Bridge','model':'只读状态网关'}
 for field,(label,unit,device_class) in FIELDS.items():
  # Keep a stable entity set, missing attributes are unknown rather than invented.
  if field=='fuel' and brand=='geely' or field=='battery' and brand=='chery':continue
  topic=f'homeassistant/sensor/vehicle_bridge_{brand}/{field}/config'
  if retire:
   yield topic,'',True;continue
  cfg={'name':label,'unique_id':f'vehicle_bridge_{brand}_{field}','state_topic':root+'/state', 'value_template':"{{ value_json.get('"+field+"', 'unknown') }}",'availability_topic':root+'/availability','device':device,'expire_after':int(interval)*60+300}
  if unit:cfg['unit_of_measurement']=unit
  if device_class:cfg['device_class']=device_class
  yield topic,json.dumps(cfg,ensure_ascii=False),True
 tracker=f'homeassistant/device_tracker/vehicle_bridge_{brand}/position/config'
 if position and not retire:
  cfg={'name':'车辆位置','unique_id':f'vehicle_bridge_{brand}_position','json_attributes_topic':root+'/position','availability_topic':root+'/gps_availability','payload_available':'online','payload_not_available':'offline','source_type':'gps','device':device}
  yield tracker,json.dumps(cfg,ensure_ascii=False),True
 else:yield tracker,'',True
 if retire:
  yield root+'/availability','offline',True;yield root+'/gps_availability','offline',True;return
 # Location (if authorized and verified) is sent separately, never in the common state payload.
 state={k:v for k,v in status.items() if k in FIELDS}
 if state:
  yield root+'/state',json.dumps(state,ensure_ascii=False),False
  yield root+'/availability','online',True
 else:yield root+'/availability','offline',True
 if position and status.get('position'):
  yield root+'/position',json.dumps(status['position']),False;yield root+'/gps_availability','online',True
 else:yield root+'/gps_availability','offline',True

def publish(config,items):
 import paho.mqtt.client as mqtt
 c=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,protocol=mqtt.MQTTv311)
 ready=threading.Event();connected=[False]
 def on_connect(client,userdata,flags,reason_code,properties):
  connected[0]=not reason_code.is_failure;ready.set()
 c.on_connect=on_connect
 if config['username']:c.username_pw_set(config['username'],config['password'])
 if config['ssl']:c.tls_set_context(ssl.create_default_context())
 c.connect_timeout=5
 try:
  c.connect(config['host'],config['port'],keepalive=15);c.loop_start()
  if not ready.wait(5) or not connected[0]:raise ValueError('MQTT 连接失败，请检查本地 Broker')
  for topic,payload,retain in items:
   result=c.publish(topic,payload,qos=1,retain=retain);result.wait_for_publish(timeout=5)
   if not result.is_published():raise ValueError('MQTT 发布未确认')
 finally:
  c.disconnect();c.loop_stop()

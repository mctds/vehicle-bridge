"""Vehicle Bridge: dedicated read-only application, safe default is disabled."""
import argparse,copy,hmac,json,logging,os,secrets,threading,time
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit
from model import decode,DEMO
from transport import validate,query,Rejected,TooMany,NetworkError,loads
from mqtt_bridge import broker_config,discover_broker,messages,publish

WEB=Path(__file__).parent/'web';BRANDS={'geely':'吉利星愿','chery':'奇瑞瑞虎8 PRO'}
DEFAULT={'owner':None,'broker':{'mode':'auto'},'vehicles':{k:{'enabled':False,'interval':30,'gps':False,'coordinates':'unknown','status':{},'state':'待配置','last_attempt':0,'next':0,'request':None,'failures':0} for k in BRANDS}}

class Engine:
 def __init__(self,data,query_fn=query,publisher=publish,broker_lookup=discover_broker):
  self.dir=Path(data);self.dir.mkdir(mode=0o700,parents=True,exist_ok=True);self.path=self.dir/'state.json';self.lock=threading.RLock();self.poll_lock=threading.Lock();self.query=query_fn;self.publish=publisher;self.broker_lookup=broker_lookup;self.stop=threading.Event();self.mqtt='未连接'
  self.data=copy.deepcopy(DEFAULT)
  if self.path.exists():
   try:
    d=loads(self.path.read_text());
    if not isinstance(d,dict) or set(d['vehicles'])!=set(BRANDS):raise ValueError()
    self.data=d
   except Exception:raise RuntimeError('配置损坏；为防止误请求，程序停止') from None
 def save(self):
  with self.lock:
   tmp=self.dir/('.state-'+secrets.token_hex(8)); fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
   try:
    with os.fdopen(fd,'w') as f:json.dump(self.data,f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
    os.replace(tmp,self.path)
   finally:tmp.unlink(missing_ok=True)
 def public(self):
  with self.lock:
   return {'mqtt':self.mqtt,'broker_mode':self.data['broker']['mode'],'vehicles':{k:{'name':BRANDS[k],**{p:copy.deepcopy(v[p]) for p in ('enabled','interval','gps','coordinates','status','state','next','last_attempt')},'configured':bool(v.get('request'))} for k,v in self.data['vehicles'].items()}}
 def broker(self):
  with self.lock:d=copy.deepcopy(self.data['broker'])
  return self.broker_lookup() if d['mode']=='auto' else broker_config(d)
 def mqtt_status(self,brand,status,*,retire=False):
  with self.lock:v=copy.deepcopy(self.data['vehicles'][brand])
  try:
   self.publish(self.broker(),messages(brand,BRANDS[brand],status,v['interval'],v['gps'],retire));self.mqtt='连接正常 · 发布已确认'
  except Exception:self.mqtt='未连接，请检查 MQTT 配置'
 def configure_mqtt(self,d):
  mode=d.get('mode')
  if mode not in ('auto','manual'):raise ValueError('未知连接方式')
  c={'mode':'auto'} if mode=='auto' else {'mode':'manual',**broker_config(d)}
  # No test or network side effect until user explicitly presses connect.
  with self.lock:self.data['broker']=c;self.mqtt='已保存 · 待连接';self.save()
 def check_mqtt(self):
  try:
   self.publish(self.broker(),[]);self.mqtt='连接正常'
  except Exception:self.mqtt='未连接，请检查 MQTT 配置'
  return self.mqtt
 def configure(self,brand,d):
  if brand not in BRANDS:raise ValueError('未知车型')
  val=d.get('interval',30)
  if type(val) is not int or not 30<=val<=1440:raise ValueError('读取间隔须为30至1440分钟')
  gps=d.get('gps') is True;coord=d.get('coordinates','unknown')
  if coord not in ('unknown','wgs84'):raise ValueError('坐标格式未确认')
  if brand=='geely' and gps:raise ValueError('星愿定位解析尚未验证，暂不可开启')
  if gps and coord!='wgs84':raise ValueError('仅在确认原始坐标为 WGS84 后才能发布定位')
  with self.poll_lock,self.lock:
   v=self.data['vehicles'][brand];v.update(interval=val,gps=gps,coordinates=coord,enabled=False,state='已暂停 · 待用户开启',next=0,failures=0,status={});self.save()
  self.mqtt_status(brand,{})
 def import_request(self,brand,d):
  if brand not in BRANDS:raise ValueError('未知车型')
  req=validate(brand,loads(d['request']) if isinstance(d.get('request'),str) else d.get('request'))
  with self.poll_lock,self.lock:
   v=self.data['vehicles'][brand];v.update(request=req,enabled=False,state='已导入授权查询 · 尚未连接',next=0,status={},failures=0);self.save()
 def offline_preview(self,brand,d):
  if brand not in BRANDS:raise ValueError('未知车型')
  return decode(brand,loads(d['response']) if isinstance(d.get('response'),str) else d.get('response'),False)
 def enable(self,brand):
  if brand not in BRANDS:raise ValueError('未知车型')
  with self.poll_lock,self.lock:
   v=self.data['vehicles'][brand]
   if not v.get('request'):raise ValueError('请先导入自己的获授权只读查询')
   validate(brand,v['request']);v.update(enabled=True,state='已开启 · 等待首次读取',next=max(time.time(),v['last_attempt']+1800),failures=0);self.save()
 def pause(self,brand,clear=False):
  if brand not in BRANDS:raise ValueError('未知车型')
  with self.poll_lock,self.lock:
   v=self.data['vehicles'][brand];v.update(enabled=False,state='已删除授权' if clear else '已暂停',status={},next=0)
   if clear:v['request']=None
   self.save()
  self.mqtt_status(brand,{},retire=clear)
 def poll(self,brand):
  # Serializes stop/configure and polling; no write/control activity anywhere.
  with self.poll_lock:
   with self.lock:
    v=self.data['vehicles'][brand]
    if not v['enabled'] or time.time()<v['next']:return
    req=copy.deepcopy(v['request']);gps=v['gps'];coord=v['coordinates'];interval=v['interval'];v['last_attempt']=time.time();v['next']=time.time()+interval*60;v['state']='读取中';self.save()
   try:
    payload=self.query(brand,req);status=decode(brand,payload,gps,coord)
    with self.lock:v.update(status=status,state='读取成功（云端快照，非实时）',failures=0);self.save()
    self.mqtt_status(brand,status)
   except TooMany:
    with self.lock:v.update(state='限流 · 至少等待一小时',status={},next=time.time()+max(3600,interval*60));self.save()
    self.mqtt_status(brand,{})
   except (Rejected,ValueError):
    with self.lock:v.update(enabled=False,state='授权或数据结构被拒绝 · 已停止',status={},next=0);self.save()
    self.mqtt_status(brand,{})
   except NetworkError:
    with self.lock:
     f=v['failures']+1;v.update(failures=f,status={},state='网络/证书异常 · 已退避',next=time.time()+max(interval*60,min(86400,3600*2**min(f,5))))
     if f>=3:v.update(enabled=False,state='连续失败 · 已停止，请核查授权及网络',next=0)
     self.save()
    self.mqtt_status(brand,{})
   except Exception:
    with self.lock:v.update(enabled=False,state='未知异常 · 安全停止',status={},next=0);self.save()
    self.mqtt_status(brand,{})
 def loop(self):
  # Clear previously published availability on startup; don't publish persisted stale values.
  for brand in BRANDS:
   if self.data['vehicles'][brand].get('request'):self.mqtt_status(brand,{})
  while not self.stop.wait(2):
   for b in BRANDS:self.poll(b)

class BridgeServer(ThreadingHTTPServer):
 daemon_threads=True
 def __init__(self,addr,engine,ha):super().__init__(addr,Handler);self.engine=engine;self.ha=ha;self.csrf=secrets.token_urlsafe(32)
class Handler(BaseHTTPRequestHandler):
 server_version='VehicleBridge';sys_version=''
 def log_message(self,*args):pass # Never log path/query/header/payload or vendor exception.
 def allowed(self):
  ip=self.client_address[0];
  if not self.server.ha:return ip in ('127.0.0.1','::1')
  uid=self.headers.get('X-Remote-User-Id','')
  with self.server.engine.lock:owner=self.server.engine.data.get('owner')
  return ip=='172.30.32.2' and bool(uid) and (owner is None or hmac.compare_digest(owner,uid))
 def send(self,code,body,type='application/json'):
  if isinstance(body,dict):body=json.dumps(body,ensure_ascii=False).encode()
  elif isinstance(body,str):body=body.encode()
  self.send_response(code);self.send_header('Content-Type',type);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'self'");self.end_headers();self.wfile.write(body)
 def do_GET(self):
  if not self.allowed():return self.send(403,{'error':'访问被拒绝'})
  path=urlsplit(self.path).path
  if path=='/api/state':return self.send(200,{**self.server.engine.public(),'csrf':self.server.csrf})
  if path=='/api/demo':return self.send(200,{k:decode(k,DEMO[k]) for k in BRANDS})
  static={'/':('index.html','text/html; charset=utf-8'),'/index.html':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','application/javascript'),'/style.css':('style.css','text/css')}
  if path in static:return self.send(200,(WEB/static[path][0]).read_bytes(),static[path][1])
  self.send(404,{'error':'找不到页面'})
 def do_POST(self):
  if not self.allowed() or not hmac.compare_digest(self.headers.get('X-Bridge-CSRF',''),self.server.csrf):return self.send(403,{'error':'访问被拒绝'})
  if self.headers.get('Content-Type','').split(';')[0]!='application/json':return self.send(415,{'error':'仅支持 JSON'})
  try:
   size=int(self.headers.get('Content-Length','0'))
   if not 0<size<=128*1024:return self.send(413,{'error':'数据过大或为空'})
   d=loads(self.rfile.read(size))
   if not isinstance(d,dict):raise ValueError('无效输入')
   e=self.server.engine;path=urlsplit(self.path).path;brand=d.get('brand')
   if self.server.ha and path not in ('/api/preview',):
    uid=self.headers.get('X-Remote-User-Id','')
    with e.lock:
     owner=e.data.get('owner')
     if owner is not None and not hmac.compare_digest(owner,uid):return self.send(403,{'error':'仅首次配置的 HA 用户可修改'})
     if owner is None:e.data['owner']=uid;e.save()
   if path=='/api/mqtt':e.configure_mqtt(d)
   elif path=='/api/mqtt/test':e.check_mqtt()
   elif path=='/api/settings':e.configure(brand,d)
   elif path=='/api/import':e.import_request(brand,d)
   elif path=='/api/preview':return self.send(200,{'status':e.offline_preview(brand,d)})
   elif path=='/api/start':
    if d.get('confirm') is not True:raise ValueError('请确认获授权且仅用于你的车辆')
    e.enable(brand)
   elif path=='/api/pause':e.pause(brand)
   elif path=='/api/delete':e.pause(brand,True)
   else:return self.send(404,{'error':'未知操作'})
   return self.send(200,e.public())
  except (KeyError,TypeError,json.JSONDecodeError):return self.send(400,{'error':'输入格式不正确'})
  except ValueError as exc:
   # Only use explicitly designed validation errors; parser details are suppressed.
   msg=str(exc);return self.send(400,{'error':msg[:120] if any('\u4e00'<=c<='\u9fff' for c in msg) else '输入格式不正确'})
  except Exception:return self.send(500,{'error':'本地操作失败，未显示敏感信息'})

def main():
 p=argparse.ArgumentParser();p.add_argument('--ha',action='store_true');p.add_argument('--data',default='./data');p.add_argument('--port',type=int,default=8099);a=p.parse_args()
 engine=Engine(a.data);threading.Thread(target=engine.loop,daemon=True).start();server=BridgeServer(('0.0.0.0' if a.ha else '127.0.0.1',a.port),engine,a.ha)
 try:server.serve_forever()
 finally:engine.stop.set();server.server_close()
if __name__=='__main__':main()

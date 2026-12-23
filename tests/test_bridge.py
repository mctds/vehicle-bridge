import os,sys,tempfile,unittest,json,threading,urllib.request,urllib.error,io,socket,struct,time,pathlib
sys.path.insert(0,str(pathlib.Path(__file__).parents[1]/'vehicle_bridge/app'))
from model import decode,DEMO
from transport import validate,query,Rejected,TooMany,NoRedirect,TARGETS
from mqtt_bridge import messages,broker_config,publish
from main import Engine,BridgeServer
VIN='TEST0000000000001'
def req(brand):
 if brand=='geely': body={'clientType':2,'statusType':'local','dataTypeList':['all'],'vin':VIN};h={'Content-Type':'application/json','token':'synthetic-only'}
 else:body={'appId':'test','data':json.dumps({'vin':VIN}),'requestId':'test','version':'0100','sign':'synthetic-only'};h={'Content-Type':'application/json','access_token':'synthetic-only'}
 return {'url':TARGETS[brand],'method':'POST','headers':h,'body':json.dumps(body)}
class Resp:
 status=200
 def __init__(self,d):self.content=json.dumps(d).encode()
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def read(self,n):return self.content[:n]
class MockOpener:
 def __init__(self,code=None,brand='geely'):self.code=code;self.brand=brand;self.requests=[]
 def open(self,request,timeout):
  self.requests.append(request)
  if self.code:raise urllib.error.HTTPError(request.full_url,self.code,'synthetic',{},io.BytesIO(b'secret synthetic'))
  return Resp(DEMO[self.brand])
class ModelTests(unittest.TestCase):
 def test_geely_zeros_and_unknown(self):
  d=decode('geely',{'data':{'vehicleBatteryStatus':{'chargeLevel':0},'basicVehicleStatus':{'odometer':0},'vehicleDoorCoverStatus':{'doorLockStatusDriver':999}}});self.assertEqual(d['battery'],0);self.assertEqual(d['odometer'],0);self.assertNotIn('lock_code',d)
 def test_chery_gps_default_off(self):
  self.assertNotIn('position',decode('chery',DEMO['chery']));self.assertNotIn('position',decode('chery',DEMO['chery'],True,'unknown'));self.assertIn('position',decode('chery',DEMO['chery'],True,'wgs84'))
 def test_geely_no_guess_gps(self):self.assertNotIn('position',decode('geely',DEMO['geely'],True,'wgs84'))
 def test_rejected_payload(self):
  for payload in [{'code':401,'data':DEMO['geely']['data']},{'data':{}},{'data':{'vehicleBatteryStatus':{'chargeLevel':120}}}]:
   with self.assertRaises(ValueError):decode('geely',payload)
class TransportTests(unittest.TestCase):
 def test_only_exact_routes(self):
  for brand in TARGETS:self.assertEqual(validate(brand,req(brand))['url'],TARGETS[brand])
  for target in ['http://evil.test','https://galaxy-vc.geely.com/other','https://galaxy-vc.geely.com@evil.test/vc/app/v1/vehicle/control/status',TARGETS['geely']+'?x=1',TARGETS['geely']+'#x']:
   r=req('geely');r['url']=target
   with self.assertRaises(ValueError):validate('geely',r)
 def test_no_active_or_extra_parameter(self):
  r=req('geely');d=json.loads(r['body']);d['statusType']='remote';r['body']=json.dumps(d)
  with self.assertRaises(ValueError):validate('geely',r)
  r=req('chery');d=json.loads(r['body']);d['data']=json.dumps({'vin':VIN,'action':'anything'});r['body']=json.dumps(d)
  with self.assertRaises(ValueError):validate('chery',r)
 def test_no_header_injection(self):
  r=req('geely');r['headers']['token']='good\r\nOther: bad'
  with self.assertRaises(ValueError):validate('geely',r)
 def test_unknown_headers_dropped(self):
  r=req('geely');r['headers']['Host']='evil.test';r['headers']['Authorization']='bad';v=validate('geely',r);self.assertNotIn('host',v['headers']);self.assertNotIn('authorization',v['headers'])
 def test_exact_read_and_no_redirect(self):
  op=MockOpener();self.assertIn('data',query('geely',req('geely'),op));self.assertEqual(op.requests[0].get_method(),'POST');self.assertEqual(op.requests[0].full_url,TARGETS['geely']);self.assertIsNone(NoRedirect().redirect_request(None,None,302,None,{},'https://other.test'))
  for status,exc in [(302,Rejected),(307,Rejected),(401,Rejected),(403,Rejected),(429,TooMany)]:
   with self.assertRaises(exc):query('geely',req('geely'),MockOpener(status))
class StateTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.out=[];self.calls=[]
  def read(b,r):self.calls.append(b);return DEMO[b]
  self.e=Engine(self.temp.name,read,lambda c,m:self.out.extend(m),lambda:{})
 def tearDown(self):self.temp.cleanup()
 def test_safe_default_and_explicit_start(self):
  self.e.poll('geely');self.assertEqual(self.calls,[]);self.e.import_request('geely',{'request':req('geely')});self.e.poll('geely');self.assertEqual(self.calls,[]);self.assertNotIn('synthetic-only',json.dumps(self.e.public()));self.e.enable('geely');self.e.poll('geely');self.assertEqual(self.calls,['geely']);self.e.poll('geely');self.assertEqual(self.calls,['geely']);self.assertEqual(self.e.public()['vehicles']['geely']['status']['battery'],78);self.assertEqual(os.stat(self.e.path).st_mode&0o777,0o600);self.e.pause('geely',True);self.assertIsNone(self.e.data['vehicles']['geely']['request']);self.assertFalse(self.e.data['vehicles']['geely']['enabled']);self.assertNotIn('synthetic-only',self.e.path.read_text())
 def test_reject_pauses(self):
  def deny(*a):raise Rejected('fake secret')
  self.e.query=deny;self.e.import_request('chery',{'request':req('chery')});self.e.enable('chery');self.e.poll('chery');self.assertFalse(self.e.data['vehicles']['chery']['enabled']);self.assertNotIn('fake secret',json.dumps(self.e.public()))
 def test_429_backoff(self):
  def limit(*a):raise TooMany()
  self.e.query=limit;self.e.import_request('chery',{'request':req('chery')});self.e.enable('chery');self.e.poll('chery');self.assertGreater(self.e.data['vehicles']['chery']['next'],time.time()+3590)
 def test_cooldown_and_unverified_gps(self):
  with self.assertRaises(ValueError):self.e.configure('geely',{'interval':30,'gps':True,'coordinates':'wgs84'})
  with self.assertRaises(ValueError):self.e.configure('chery',{'interval':1})
 def test_preview_no_publish(self):
  self.e.offline_preview('geely',{'response':DEMO['geely']});self.assertEqual(self.out,[]);self.assertEqual(self.calls,[])
class MQTTTests(unittest.TestCase):
 def test_only_state_topics_no_control(self):
  out=list(messages('chery','Car',decode('chery',DEMO['chery'],True,'wgs84'),position=True));self.assertTrue(all('command' not in t and 'command_topic' not in p for t,p,_ in out));self.assertTrue(any(t.endswith('/position') and not retain for t,p,retain in out));self.assertFalse(any('latitude' in p for t,p,r in out if t.endswith('/state')))
 def test_default_no_location(self):
  out=list(messages('chery','Car',decode('chery',DEMO['chery'],True,'wgs84'),position=False));self.assertFalse(any('latitude' in p for _,p,_ in out));self.assertTrue(any('/device_tracker/' in t and p=='' for t,p,_ in out))
 def test_external_broker_reject(self):
  with self.assertRaises(ValueError):broker_config({'host':'example.com'})
  self.assertEqual(broker_config({'host':'192.168.1.10'})['port'],1883)
 def test_actual_qos1_publish_mock_broker(self):
  # Minimal loopback broker for a real protocol handshake, PUBACK and DISCONNECT.
  s=socket.socket();s.bind(('127.0.0.1',0));s.listen();port=s.getsockname()[1];received=[]
  def readn(conn,n):
   b=b''
   while len(b)<n:
    x=conn.recv(n-len(b))
    if not x:raise EOFError
    b+=x
   return b
  def serve():
   try:
    c,_=s.accept();c.settimeout(10)
    with c:
     while True:
      h=readn(c,1)[0];rem=0;mult=1
      while True:
       b=readn(c,1)[0];rem+=(b&127)*mult;mult*=128
       if not b&128:break
      payload=readn(c,rem);kind=h>>4
      if kind==1:c.sendall(b'\x20\x02\x00\x00')
      elif kind==3:
       length=int.from_bytes(payload[:2],'big');topic=payload[2:2+length].decode();pid=payload[2+length:4+length];value=payload[4+length:].decode();received.append((topic,value));c.sendall(b'\x40\x02'+pid)
      elif kind==14:break
   except (EOFError,OSError):pass
   finally:s.close()
  t=threading.Thread(target=serve,daemon=True);t.start();publish(broker_config({'host':'127.0.0.1','port':port}),[('vehicle_bridge/geely/state','{"battery":78}',False)]);t.join(2);self.assertEqual(received,[('vehicle_bridge/geely/state','{"battery":78}')])
class HTTPTests(unittest.TestCase):
 def test_local_http_and_csrf(self):
  with tempfile.TemporaryDirectory() as d:
   e=Engine(d,lambda *a: (_ for _ in ()).throw(AssertionError('must not call network')),lambda *a:None,lambda:{});s=BridgeServer(('127.0.0.1',0),e,False);t=threading.Thread(target=s.serve_forever,daemon=True);t.start();base='http://127.0.0.1:'+str(s.server_port)
   try:
    with urllib.request.urlopen(base+'/') as r:self.assertIn('Vehicle Bridge',r.read().decode());self.assertIn("script-src 'self'",r.headers['Content-Security-Policy'])
    a=json.load(urllib.request.urlopen(base+'/api/state'));self.assertFalse(a['vehicles']['geely']['configured']);self.assertNotIn('request',a['vehicles']['geely']);self.assertTrue(a['csrf'])
    with self.assertRaises(urllib.error.HTTPError) as c:urllib.request.urlopen(urllib.request.Request(base+'/api/start',data=b'{"brand":"geely"}',headers={'Content-Type':'application/json'}));self.assertEqual(c.exception.code,403)
    data=json.dumps({'brand':'geely','response':DEMO['geely']}).encode();r=urllib.request.urlopen(urllib.request.Request(base+'/api/preview',data=data,headers={'Content-Type':'application/json','X-Bridge-CSRF':a['csrf']}));self.assertEqual(json.load(r)['status']['battery'],78)
   finally:s.shutdown();s.server_close();t.join()
if __name__=='__main__':unittest.main()

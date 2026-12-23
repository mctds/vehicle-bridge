"""Only externally authorized, exact cached-state requests. No login/signing or commands."""
import json,re,ssl,urllib.request,urllib.error

TARGETS={'geely':'https://galaxy-vc.geely.com/vc/app/v1/vehicle/control/status','chery':'https://cloudrivechery.mychery.com/cheryAppData/vehicleRealtimeData/getVehicleConditionData'}
GEELY={'date','x-ca-signature','x-ca-appcode','x-ca-nonce','x-ca-key','ca_version','accept','usetoken','content-md5','x-ca-timestamp','x-ca-signature-headers','x-refresh-token','user-agent','devicesn','txcookie','appid','appversion','platform','cache-control','sweet_security_info','methodtype','contenttype','content-type','tenantid','svcsid','gl_dev_id','gl_dev_model','gl_dev_brand','gl_dev_platform','gl_app_version','gl_os_version','gl_app_build','token'}
CHERY={'access_token','userid','content-type','timestamp','nonce','x-sermant-group','user-agent','accept'}
class Rejected(Exception):pass
class TooMany(Exception):pass
class NetworkError(Exception):pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):return None

def loads(s):
 def unique(items):
  x={}
  for k,v in items:
   if k in x: raise ValueError('JSON 字段重复')
   x[k]=v
  return x
 return json.loads(s,object_pairs_hook=unique,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('无效数字')))

def validate(brand,req):
 if not isinstance(req,dict):raise ValueError('请选择授权查询 JSON')
 if req.get('url')!=TARGETS.get(brand) or req.get('method','POST')!='POST':raise ValueError('仅接受固定车况读取接口，拒绝其他域名、路径及方法')
 h=req.get('headers');body=req.get('body')
 if not isinstance(h,dict) or not isinstance(body,str) or len(body)>16000:raise ValueError('请求格式不正确：body 必须为原始 JSON 字符串')
 if len(h)>50:raise ValueError('请求头过多')
 headers={};allowed=GEELY if brand=='geely' else CHERY
 for k,v in h.items():
  if not isinstance(k,str) or not isinstance(v,str) or not re.fullmatch(r'[\w-]{1,50}',k) or len(v)>12000 or any(ord(c)<32 or ord(c)>126 for c in v):raise ValueError('请求头格式无效')
  key=k.lower()
  if key in headers:raise ValueError('重复请求头')
  if key not in allowed:continue
  headers[key]=v
 if 'content-type' not in headers or not headers['content-type'].lower().startswith('application/json'):raise ValueError('仅允许 JSON 车况请求')
 try: data=loads(body)
 except Exception:raise ValueError('请求体不是有效 JSON') from None
 if not isinstance(data,dict):raise ValueError('无效的请求体')
 if brand=='geely':
  if set(data)!={'clientType','statusType','dataTypeList','vin'} or data['statusType']!='local' or data['dataTypeList']!=['all'] or type(data['clientType']) is not int or data['clientType']!=2:raise ValueError('仅允许缓存状态读取，不允许唤醒或控制参数')
  if not headers.get('token'):raise ValueError('授权信息缺失')
  vin=data['vin']
 else:
  if set(data)!={'appId','data','requestId','version','sign'} or not all(isinstance(x,str) for x in data.values()):raise ValueError('请求封装格式不匹配')
  try: inner=loads(data['data'])
  except Exception:raise ValueError('请求数据无效') from None
  if not isinstance(inner,dict) or set(inner)!={'vin'}:raise ValueError('仅允许 VIN 状态查询，无控制参数')
  if not headers.get('access_token') or not data['sign']:raise ValueError('授权信息缺失')
  vin=inner['vin']
 if not isinstance(vin,str) or not re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}',vin):raise ValueError('车辆 VIN 格式不正确')
 return {'url':TARGETS[brand],'method':'POST','headers':headers,'body':body}

def query(brand,req,opener=None):
 req=validate(brand,req)
 if opener is None:opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=ssl.create_default_context()),NoRedirect())
 try:
  request=urllib.request.Request(req['url'],data=req['body'].encode(),headers=req['headers'],method='POST')
  with opener.open(request,timeout=20) as resp:
   if resp.status!=200:raise Rejected('读取未获许可')
   content=resp.read(1024*1024+1)
   if len(content)>1024*1024:raise Rejected('响应过大，已停止')
   snap=loads(content)
   if not isinstance(snap,dict):raise Rejected('响应格式错误')
   return snap
 except urllib.error.HTTPError as e:
  if e.code==429:raise TooMany('请求过于频繁，至少等待一小时') from None
  if e.code in (401,403) or 300<=e.code<400:raise Rejected('授权失效或发生跳转，已停止') from None
  if 400<=e.code<500:raise Rejected('接口拒绝请求，已停止') from None
  raise NetworkError('服务暂不可用') from None
 except (urllib.error.URLError,TimeoutError,OSError):raise NetworkError('网络或证书异常，未绕过证书验证') from None
 except (ValueError,UnicodeError):raise Rejected('响应不是有效车况 JSON') from None

"""One-use, short-lived manual CAPTCHA handoff; no phone/OTP on this page."""
import json
import re
import secrets
import time
from aiohttp import web
from homeassistant.components.http import HomeAssistantView, KEY_HASS
from .geely_sdk import validate_proof, GeelyError

ROOT="/api/vehicle_bridge/geely_captcha"
STORE="vehicle_bridge_captcha_pending"
TTL=300

def _pending(hass):
    pending=hass.data.setdefault(STORE,{})
    now=time.monotonic()
    for k,v in list(pending.items()):
        if v["expires"]<=now:
            del pending[k]
    return pending

def new_challenge(hass, captcha_id, flow_id=None):
    pending=_pending(hass)
    if len(pending)>=4: raise GeelyError("captcha_busy")
    if not re.fullmatch(r"[a-f0-9]{32}",captcha_id): raise GeelyError("captcha")
    if not hass.data.get(STORE+"_views"):
        hass.http.register_view(GeelyCaptchaView())
        hass.data[STORE+"_views"]=True
    token=secrets.token_urlsafe(32)
    pending[token]={"expires":time.monotonic()+TTL,"captcha_id":captcha_id,"proof":None,"flow_id":flow_id}
    return token

def consume(hass,token):
    pending=_pending(hass)
    current=pending.get(token)
    if current and current.get("proof") is not None:
        del pending[token]
        return current["proof"]
    return None

def challenge_exists(hass,token):
    return token in _pending(hass)

def html_response(html,csp):
    return web.Response(text=html,content_type="text/html",headers={
        "Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
        "Content-Security-Policy":csp, "X-Content-Type-Options":"nosniff",
        "X-Frame-Options":"SAMEORIGIN"})

class GeelyCaptchaView(HomeAssistantView):
    url=ROOT+"/{session}"
    name="api:vehicle_bridge:geely_captcha"
    # Capability-style high entropy token, 5-minute expiry. No other HA APIs
    # can be accessed via this view; never receives phone, SMS, VIN or tokens.
    requires_auth=False

    async def get(self,request,session):
        current=_pending(request.app[KEY_HASS]).get(session)
        if not current or current["proof"] is not None: return web.Response(status=404,text="验证链接已结束")
        nonce=secrets.token_urlsafe(18)
        if request.query.get("widget")=="1":
            # Browser has an opaque origin: no access to HA parent storage.
            # Only official Geely captcha origin allowed; no proxy/CORS bypass.
            cid=json.dumps(current["captcha_id"])
            HTML=f'''<!doctype html><meta charset="utf-8"><title>人工滑块验证</title>
<style>body{{font:16px system-ui;margin:1rem;text-align:center}}button{{padding:.8rem 1.2rem}}</style>
<p id="note">加载吉利官方滑块…</p><button id="verify" disabled>开始人工验证</button>
<script src="https://captcha4.geely.com/www/gt4.js"></script>
<script nonce="{nonce}">const note=document.getElementById("note"),button=document.getElementById("verify");
let widget=null; const init=window.initGeetest||window.initGeetest4;
if(typeof init!=="function")note.textContent="官方验证码加载失败，请返回 HA，不要重复提交。";
else try{{init({{captchaId:{cid},product:"bind",protocol:"https://",apiServers:["captcha4.geely.com"],staticServers:["captcha4.geely.com/www/js/"],clientType:"h5"}},obj=>{{
widget=obj;try{{obj.appendTo("body")}}catch(_){{}};obj.onReady(()=>{{note.textContent="请完成吉利官方滑块。";button.disabled=false}});
obj.onSuccess(()=>{{const result=obj.getValidate();if(result)parent.postMessage({{type:"geely-human-proof",proof:{{lot_number:result.lot_number,captcha_output:result.captcha_output,pass_token:result.pass_token,gen_time:String(result.gen_time)}}}},"*")}});
}});}}catch(_){{note.textContent="验证码无法初始化。"}}
button.onclick=()=>{{if(widget){{if(typeof widget.verify==="function")widget.verify();else if(typeof widget.showBox==="function")widget.showBox();else if(typeof widget.showCaptcha==="function")widget.showCaptcha();}}}};
</script>'''
            # Widget may execute only official scripts and load official assets.
            return html_response(HTML,f"default-src 'none'; script-src 'nonce-{nonce}' https://captcha4.geely.com; connect-src https://captcha4.geely.com; img-src https://captcha4.geely.com data:; style-src 'unsafe-inline' https://captcha4.geely.com; font-src https://captcha4.geely.com; frame-src https://captcha4.geely.com; frame-ancestors 'self'; base-uri 'none'; form-action 'none'; sandbox allow-scripts")
        # The parent is our small first-party page: no vendor script and no
        # access token. Child origin deliberately opaque.
        path=json.dumps(ROOT+"/"+session)
        HTML=f'''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>吉利银河账号验证</title>
<style>body{{font:16px system-ui;margin:1rem}}iframe{{border:1px solid #ddd;width:100%;height:520px}}p{{line-height:1.5}}</style>
<h2>吉利银河人工验证</h2><p>请手动完成官方滑块。手机号和短信验证码只在 HA 配置界面输入；这个页面不会收集它们。</p>
<p id="status">等待验证</p><iframe id="challenge" sandbox="allow-scripts" src="?widget=1"></iframe>
<script nonce="{nonce}">const frame=document.getElementById("challenge"),status=document.getElementById("status");let sent=false;
window.addEventListener("message",async evt=>{{if(evt.source!==frame.contentWindow||evt.origin!=="null"||evt.data?.type!=="geely-human-proof"||sent)return;sent=true;
try{{const r=await fetch({path},{{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify(evt.data.proof),credentials:"same-origin"}});
status.textContent=r.ok?"已收到滑块结果。关闭此页面返回 HA，等待短信验证页面。":"结果未接受，请返回 HA 重新开始。";frame.remove();}}catch(_){{status.textContent="提交失败，请返回 HA。";}}}});
</script>'''
        return html_response(HTML,f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; frame-src 'self'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

    async def post(self,request,session):
        current=_pending(request.app[KEY_HASS]).get(session)
        if not current or current["proof"] is not None: return web.Response(status=404)
        if request.headers.get("Origin") != f"{request.scheme}://{request.host}":
            return web.Response(status=403)
        if request.content_type!="application/json" or request.content_length is None or request.content_length>65536:
            return web.Response(status=400)
        try: proof=validate_proof(await request.json())
        except (ValueError,TypeError,GeelyError): return web.Response(status=400)
        current["proof"]=proof
        if current.get("flow_id"):
            # The random capability is tied in memory to exactly one native
            # config flow. Advance only that flow and only once. The flow
            # still validates the proof with Geely before sending SMS.
            try:
                result=await request.app[KEY_HASS].config_entries.flow.async_configure(flow_id=current["flow_id"])
                if str(result.get("type"))!="external_done":
                    _pending(request.app[KEY_HASS]).pop(session,None)
                    return web.Response(status=409)
            except Exception:
                _pending(request.app[KEY_HASS]).pop(session,None)
                return web.Response(status=409)
        return web.Response(status=204,headers={"Cache-Control":"no-store"})

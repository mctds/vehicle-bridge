# 0.4.0b1 星愿账号接入候选版 · 安全及验证边界

## 来源与授权

- [lyj5812/geely-galaxy 6e4af415c32c07c5e4f5c22b8fdcd37c7b0e44e9](https://github.com/lyj5812/geely-galaxy) MIT：国内 Galaxy 登录、刷新、绑定车辆和 VC 缓存查询接口事实。
- [jiusanzhou/evse-hub-ha 4f50760cc2f73afb0c6c6be95062e2826296c200](https://github.com/jiusanzhou/evse-hub-ha) MIT：官方验证码配置、人工滑块和后端 pass 与 certifyId 验证方式；充电桩协议和控制不接入。
- 仅参考接口结构，重新实现受限适配器，保留许可声明。本仓库不分发 OEM 固定签名参数；首次实名认证前经用户明确选择，从固定 raw GitHub URL 校验 SHA-256 后，AST 只提取 user/vc 字面数据。不 import/eval/exec 上游，不自动下载新版本，不读取其他集成。仅本地保存两个必要参数与会话，不上传账号凭证。

## CAPTCHA 和数据流

- 手机号/SMS 仅由本人在 HA 配置流输入；人工滑块页面仅有单次高熵 capability URL、5分钟超时，接受同源 JSON 且不接收身份信息。页面内官方脚本运行在不含 allow-same-origin 的 iframe 中，不提供代理、自动求解、重放挑战、绕过 TLS 或后端验证；官方验证码失败则停止。
- 服务端验证必须明确 pass=true 和有效 certifyId，再发送一次短信。需要真实验证码，不自动重试。
- TLS、拒绝重定向、固定域名及路径、单次请求限制和响应大小限制。仅验证用户绑定列表中明确所选 VIN，状态请求 body 必须固定 local；不允许 control/wake、积分/签到、充电、XCHANGER fallback 等动作。
- 本地保存必要用户授权会话及解析后的快照。刷新后轮换令牌即保存；实际 token 权限由厂商决定，不能称为厂商只读 token。诊断不含账号、令牌、参数、VIN 或定位。
- 30分钟常规刷新，临时10分钟调试最多30分钟，HTTP 429 退避1小时，鉴权或不匹配暂停；无额外车辆调用。

## 测试和剩余验证

采用 HA Core 2026.12.0、Python 3.14 与合成 HTTP 请求/响应。覆盖固定参数只读解析及哈希检查、真实挑战失败阻止 SMS、登录/绑定车、严格 local 查询、轮换 token 保存、拒绝其他车辆/路径、真实 HA config flow、原生传感器及查询间隔、单次 CAPTCHA capability 与同源约束、全部奇瑞与旧模式回归。厂商实车尚未发起请求；不能保证 Android 旧客户端兼容 2026 款星愿或验证码组件在实际 HA 域名中运行。未验证 GPS/胎压不会硬编。等待车主在自己的 HA 内测试。


## 0.4.0b2 follow-up

User reached the CAPTCHA pending state, establishing that initial pinned-source load and config fetch succeeded on their HA. The translated Markdown link was absent. Changed to native HA external step with absolute local HA URL and a flow-bound one-use callback; only after HA external-done is the official proof validated and SMS requested. Added regression verifying the actual flow result types, callback binding, and no premature SMS. No real account used in tests.


## 0.4.0b3 follow-up

Owner completed manual challenge and SMS, but generic failure hid the stage. The original Android integration's access expiry starts at zero, so it always performs a normal refresh after SMS login before bound vehicle lookup. Align with that verified flow: one login, one permitted refresh, one vehicle list. Latest reference also uses centerTokenDto, so no speculative alternative token schema. Distinct safe stage/code (including missing access/refresh tokens) is shown even if translation caching hides placeholder text and recorded in HA logs. No account or SMS input/raw response in diagnostics. Actual cause of previous real failure remains unconfirmed until owner retest.

## 0.4.0b4 follow-up

Owner retest returned geely_failed_mobileCodeLogin_fail: challenge and SMS succeeded but the login endpoint rejected the submission. Found a concrete discrepancy versus the reference source's shared aiohttp ClientSession: our flow created three separate HTTP clients without a cookie jar. Keep a single client for the consented config/challenge/SMS/login/refresh chain, with an in-memory cookie jar scoped strictly to HTTPS galaxy-user-api.geely.com (never Github or VC); discard the client on submission completion. Keep the upstream wire parameter order while preserving sorted signature canonicalization. More specific sanitized error categories are derived from known error phrases, with no raw response or credentials. The exact real failure cause is still unconfirmed; no automatic login retry, new endpoint, CAPTCHA bypass or expanded scope. Synthetic regression tests verify the cookie domain barrier, single client and safe categories.

## 0.4.0b5 compatibility trial

Alternative MIT EVSE Hub center authentication source reviewed at 4f50760cc2f73afb0c6c6be95062e2826296c200; the user API client parameters differ from the Android reference. The new candidate extracts only the public fixed user API literals from one hash-pinned file, never executes code or imports the EVSE integration. Same human proof and SMS session are enforced; no automatic retry. No OAuth/recharge/charging routes. The center access token is known in the reference; refresh semantics for the vehicle API are NOT demonstrated. The candidate deliberately keeps only a short-lived access token (maximum 25 minutes) and tries the existing bound-list/cache read, then pauses when expired. This is an authentication/compatibility trial, not a durable session implementation. No actual owner login is executed by tests.

## 0.4.0b6 diagnostic-only follow-up

Both protocol trials returned generic mobileCodeLogin fail on the owner's HA. Current app session works. No transport or authentication changes. The failure path extracts only bounded, allowlisted error envelope fields and controlled code shapes, fixed diagnostic phrase matches, known field names and a fixed profile label. It never displays arbitrary response text, request parameters, account/OTP, raw headers, token, or device identifier. Dynamic native form selector label remains visible if frontend translations are stale; closing it never retries. If the vendor only provides generic fail or no recognized phrase, stop guessing. Synthetic tests cover nested error envelopes, sensitive values, generic failures and no extra network requests.

## 0.4.0b7 literal diagnostic message, local only

Real b6 UI confirmed center profile, HTTP 200, code fail, a populated top.message not recognized by the phrase allowlist. At the owner's request, preserve actual explanatory text from named error fields in the HA local plain-text selector label only; redact exact request credentials and common secret/PII patterns, remove control characters and neutralize markup. No raw response, message logs, Markdown interpolation, persistent error storage or additional cloud requests. Long messages are clearly truncated. Owner should check redaction before sharing a screenshot. Authentication and vehicle read logic are unchanged.

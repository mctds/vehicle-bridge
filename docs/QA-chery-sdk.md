# Vehicle Bridge 0.3.0b1 · Chery App 只读接入候选 QA

- 固定 MIT 第三方 SDK：q10283245/chery-cloud-sdk commit 3d699805c94abed0b42eb2e20bd9855fb22baea4，软件版本 0.17.4。GitHub 源码归档依赖通过 uv 构建/安装，32 个 SDK 源码与包数据文件逐字节比较一致。依赖包含控制及验证码辅助代码；按用户授权采用严格调用和 HTTP 传输限制，而非宣称依赖本身无控制代码、或有独立 OS 沙箱。
- SDK 入口只调用 password login、本人绑定车辆列表、NTSP/DTSP 车况。正常 Token 刷新与 SDK token 交换均仅在厂商既有认证路径上发生。无验证码求解、车控、车辆绑定、控制密码、额外定位或远程唤醒逻辑。
- 认证请求范围：uaa2c.chery.cn 的登录动态密码加密参数请求、登录、刷新；mobile-consumer-sapp.chery.cn 的账户车辆列表和 SDK token 交换；app-lioncloud.mychery.com 或 cloudrivechery.mychery.com 的选定 VIN 缓存车况读取。每次请求严格检查方法/完整 URL、参数形状、头名和次数、状态请求 VIN、TLS、重定向及响应大小。无需第三方服务。未确认的 STSP 不使用。
- HA Core 2026.12.0 / Python 3.14，原版 8 条测试继续通过；使用真实固定版本 SDK + 假 OEM 响应，新增 8 条：实际密码登录封装、NTSP、DTSP、Token 轮换后限流、任意域/控制/错 VIN/验证码等未批准路径拒绝、禁止重定向和重复状态请求、响应 VIN 错误拒绝、HA 原生配置/实体。总计 16 passed。
- 禁止保存密码、验证码和厂商返回的额外个人信息；只有必要会话字段，HA admin/备份可见，非厂商颁发的只读 Token。位置默认关闭，坐标未确认不启用。
- 结果：集成测试通过、尚无真实账户、当前车企是否要求额外验证、具体车辆协议、权限、寿命、实车兼容性及用户 HA 网络安装均待验证。没有真实车辆调用。


## 0.4.0b8 optional account check-in

Public protocol observation: [fmz200/wool_scripts check-in script](https://github.com/fmz200/wool_scripts/blob/main/Scripts/chery/cheryAppSignin.js), December 2026 update. The official consumer origin and SDK encryption parameter match the already pinned SDK. Independently implemented a fixed daily check-in request using the already authorized App access token only; no upstream script execution, token extraction or credential export. No new dependencies, no generic event API, no additional rewards tasks, no vehicle-control routes. Existing read-only transport allowlist is unchanged. TLS validation, no proxy or redirects, bounded response, numeric error only, no network retry. The feature is experimental: actual server acceptance and points must be checked in the official App by the owner.

Offline QA: synthetic SDK credentials and mock opener; verify encrypted payload only requests fixed daily event, exact official path, refusal/429/redirect without retry, invalid/expired token no request, native HA buttons and switch, default off, explicit manual test before enabling, China-day dedup, failed auto disables, no poll/network side effects. Actual check-in is not attempted by tests.


## 0.4.0b9 授权暂停与续期

2026-12-25 用户 HA 数据状态显示“授权暂停，需重新配置 · 上次有效快照”。旧版本对认证和结构错误统一暂停，后续轮询丢失错误细节，无法回溯实际原因。新版本保留固定阶段、受限业务码和错误类别，区分 APP 会话续期、车辆列表、SDK token 兑换和车况读取。只有 SDK 车况接口明确 HTTP 401 时，清除本地 SDK token，在下一次正常轮询（至少30分钟）通过已有已授权 APP 会话兑换一次；不立即重试，不自动登录，不绕过认证。若续期后仍失败则暂停，保留上一次正常快照。非认证错误或 APP 授权失败不触发 SDK 续期。旧版已经暂停的账号需本人重新配置一次，才能取得新的诊断。合成网络测试通过；实号掉线原因未证实。


## 0.4.0b10 发动机快照与自动签到

- SDK 原始 `engineState` 由 `VehicleState.values` 返回，0/1 映射经上游社区及 SDK 的解释引用，瑞虎8实车未逐项确认。两个时间戳必须区分；缓存、缺失/未来不可信时间、超过30分钟的车端报告及正车速与熄火报告冲突，均标为待核实。仅记录有限码、移动信号分类和时间，不记录原始速度、完整 OEM 响应、VIN 或凭证。
- 现有回复数据与实体ID保留；未知码不猜测。无额外轮询、车辆控制、唤醒、权限变化。
- 同一账号重新配置保留明确的有效签到授权；换账号或原开关关闭则默认关闭。调度回调与正常刷新/重载补签共用每日（北京时间）持久化去重。未到09:00、暂停/冷却、缺少有效会话或当日已尝试，记录自动检查时间和原因；实际请求结果单独保留。不因错过调度或重载而重复请求，不额外登录或获取新令牌。
- 测试使用 HA Core 及合成响应，包含真实 HA 实体初始化、重载、配置流程、调度回调与更新并发、失败/过期/暂停不重复、缓存和车况冲突、未知码及安全诊断。未访问车辆/账号/车企网络。

## 0.4.0b11 发动机历史状态展示

- 实车诊断反馈：云端读取成功，车端上报比读取时间早约4小时35分钟，原始码0/静止；说明 b10 的陈旧保护触发，而非鉴权或接口失败。
- b11 在过期、缓存、时间缺失/异常时保留有意义的历史报码并附“（上次上报）”；同快照熄火及正车速冲突优先待核实，独立显示上报时效。缺失或未知发动机码继续不可用。
- 回归测试覆盖新鲜、过期、缓存、时间异常、冲突及未知码；只使用合成响应，不新增车企网络请求。历史状态不用于判断实时发动机状态。

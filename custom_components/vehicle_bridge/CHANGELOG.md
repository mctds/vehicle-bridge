## 0.4.0b12 (pre-release)

- Chery only: opt-in 5-minute full snapshot refresh for 30 minutes, then restore the configured normal interval (minimum 30 minutes). Geely retains its previous 10-minute debug mode. No new route, wake, login, or control action; existing cache, authorization recovery and 429 backoff remain.
- Tracker includes cloud snapshot report timestamp (not a dedicated GPS timestamp), last successful read, cache indication and effective interval. Actual location cadence must be verified on the owner vehicle.

## 0.4.0b11 (pre-release)

- Chery engine: show known stale, cached or unverifiable-time observations as 熄火（上次上报） / 运行（上次上报）. A contradictory positive speed and stopped code stays 待核实 even in cached or stale data; unknown codes remain unavailable. Expose report freshness independently of conflict/cache assessment, with explicit Chinese explanations and timestamps.
- Entity IDs, polling intervals, read-only routes, authentication, automatic sign-in and Geely are unchanged. Existing engine automations must treat the historical suffix as non-current; no physical vehicle state is inferred.

## 0.4.0b10 (pre-release)

- Chery engine: retain original bounded code and separately expose last reported decoded status, cloud report/read times, cache/freshness and contradictory positive speed sample. Display 待核实 for stale (>30 min), cached, unverifiable report time or 0 with positive plausible speed. No reversed mapping, no inference that moving proves engine running, no extra requests. Unverified codes remain unavailable.
- Chery daily sign-in: retain explicit opt-in only for the same account across reconfiguration, never enable an off setting or a different account. Record evaluation time/skip reason separately from last automatic attempt/result. If already enabled and validated, catch up after China 09:00 at normal completed coordinator refresh or cached reload, only with valid existing App session and no prior attempt that day. Shared once-per-account persisted gate, no retries, login, refresh or vehicle wake. Previously off means off.
- Existing entity IDs, SDK pin, state polling/transport allowlist and Geely behavior stay unchanged. Real vehicle field semantics and daily sign-in remain unverified.

## 0.4.0b9 (pre-release)

- Chery: preserve sanitized failed authorization stage and code across polling/restarts. Distinguish APP refresh, bound vehicle list, SDK exchange, state read, protocol or safety rejection.
- A confirmed HTTP 401 on the vehicle-state route clears only the cached SDK credential once; the next normal poll (minimum 30 minutes) may do the existing OEM token exchange. If rejected again, pause with the last successful snapshot. Never automatically log in or retry a state request immediately. No new network route, controls, wake, or extra dependencies.
- Earlier paused installations lack the initial error; one explicit reconfiguration is needed to gather new results. Existing entity IDs retained. Geely and check-in unchanged. Actual cause of a previously paused owner session remains unverified.

## 0.4.0b8 (pre-release)

- Add one explicit Chery account daily check-in button and a separate opt-in automatic switch (off by default; after a successful manual request and owner verification).
- Sign-in once per account per China calendar day; persist attempt before I/O, no retry after uncertain result; 09:00 China time, no wake/control, no changes to vehicle polling or Geely auth.
- Use existing authorized App session and pinned SDK crypto; one exact OEM HTTPS route and fixed event only, no new credentials, profile reads, third-party service, redirects or token refresh. No other reward tasks. Real account check-in unverified.

## 0.4.0b3

- Follow the original Android account flow: one normal refresh after successful SMS login before listing bound vehicles.
- Distinguish login, token parsing, refresh, and vehicle-list failures with sanitized stage/code in the fallback abort text and HA logs, regardless of cached translations.
- Sort actual query keys consistently; no automatic retry of SMS or widening of allowed endpoints.

## 0.4.0b2

- Use Home Assistant native external-step verification button, independent of translation cache text.
- Bind one-time slider callback to its original config flow; advance to external-done before validating proof and sending SMS. No automatic CAPTCHA solve or extra request.
- Validate available Home Assistant URL and preserve the isolation and callback origin rules.

## 0.4.0b1 (pre-release)

- Geely Galaxy China experimental SMS account flow, with manual owner-completed official slider, one-use session-bound local handoff, server-side challenge verification and single SMS submission.
- Read public client parameters from reviewed hash-pinned upstream source as literals only, never execute upstream code or distribute fixed signing values. Explicit consent required; no account info sent to GitHub.
- Only chosen bound VIN and VC cached-state endpoint, no remote commands, wake, sign-in points, wallbox or XCHANGER auto-fallback. Persist refresh rotation and retain approved local snapshot.
- Initial native vehicle state mappings from known VC fields, with 30-minute default and expiring 10-minute debugging. Geely encrypted/unknown GPS and unverified fields remain absent.
- Chery unchanged; actual Xingyuan compatibility and CAPTCHA UI require owner validation.

## 0.3.0b4 (pre-release)

- One-step setup of coordinate source, online mapping, debug and interval after login.
- Temporary Chery-only 10-minute polling for 30 minutes, persistent expiry and normal minimum of 30 minutes. No bypass of auth pause/429.
- Local last-successful decoded snapshot survives cooldown/reload/network failures/limits; diagnostic and per-entity attributes clearly identify cached values. A successful partial query replaces the snapshot; only missing fields become unavailable.
- Reconfiguration reuses an existing snapshot and in-memory raw coordinate/online code, without additional network reads. Cache includes converted location only while owner enabled it; raw coordinates never persisted.
- No new network endpoints, car control, wake action or dependencies.

## 0.3.0b3 (pre-release)

- DTSP owner-selectable online 0/1 mapping after comparison with official App; unknown code remains unavailable.
- Explicit source coordinate options off/GCJ-02/WGS84; offline GCJ-02 inverse conversion with retained BSD notice.
- Preserve prior WGS84 setting and authentication; no new requests or extra dependencies.
- Last cloud-reported position, not live tracking. Values must be verified against the vehicle.

## 0.3.0b2 (pre-release)

- Chery account mode: App-aligned sensors, explicit enum mapping for DTSP and unknown-safe grouped door/window states; integrate pinned SDK tyre health parser.
- Report time supports China App local time and numeric timestamps; tyre pressure in bar, tyre temperature in °C.
- Optional fields are only created when validated data exists. Remove obsolete raw-code and fetched-time sensor registry entries for Chery SDK entries, preserving measurement identities.
- Added local options for interval and explicit WGS84 verification without re-login. Diagnostic output contains no location or measurement values.
- No change to SDK HTTP allowlist, authentication, polling minimum, demo or manual query modes. Real-data mapping requires owner verification.

# 0.3.0b1 · 奇瑞汽车实车接入候选
- 新增「奇瑞汽车账号登录（实验）」：本人手机号 + 已设置的账号登录密码，登录后选择已绑定 NTSP/DTSP 车辆。
- 只读调用固定提交的 MIT chery-cloud-sdk 0.17.4；注入默认拒绝的 HTTPS 传输，仅开放 7 个鉴权及车辆列表/车况操作，无车控实体、验证码求解或远程代理。
- 不向 GitHub 或其他第三方提交车主数据；密码不保存，HA 本地仅保存必要会话字段。不复制 SDK 签名参数。
- 双车演示及已有授权查询保留，吉利直接登录仍待核实。奇瑞智云互联已停止采用。
- HA Core 2026.12.0：16 项离线集成测试通过；未访问真实车辆、未验证用户账号及具体车型。

# 0.2.0
- 原生 HA config flow / sensor / 可选 device_tracker；无需 MQTT、Docker、额外服务。
- 保留固定只读请求、标准 TLS、禁重定向、限流及授权停止保护。
- 离线演示及隐私脱敏诊断。尚未验证真实车辆云端认证、定位坐标系及车型兼容性。

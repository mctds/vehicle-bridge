# 0.3.0b2 App 字段对齐与安全回归

## 实车证据与本版范围

0.3.0b1 已在瑞虎8 PRO 冠军版 DTSP 上由车主验证：账号登录、绑定车型查询、官方 App 与 HA 的续航、油量、里程一致。这是上版实车证据，新版仍需逐个字段对照验证。实车数据、VIN、坐标和账号未提交本仓库。

- 胎压/胎温：引用固定版本 SDK 的 [vehicle_health](https://github.com/q10283245/chery-cloud-sdk/blob/3d699805c94abed0b42eb2e20bd9855fb22baea4/docs/vehicle-health.md) 纯解析接口；不增加网络请求。
- 门窗状态：App 比较及 [DTSP 车型开源项目的公开字段观察](https://github.com/cumtwjq/chery-arrizo8-ha/blob/7cc94d4dbb6642eda76c73329a2bdb2dbbf7d51c/custom_components/chery_arrizo8/status_fields.py) 只用于事实枚举参考，重新编写实现，不复制项目代码或鉴权。只有明确观察到的码可解码，未知值不当作已关或已开；门窗四项汇总需完整关闭才标记已关。
- 百公里油耗：DTSP averageFuel 字段来自 SDK 文档，单位按 App 显示进行验证；不扩展至 NTSP 未确认车型。
- 车辆最后上报时间与本地读取时间区分。国内 App 不带时区的时间按北京时间解释，请与 App 核对。
- 在线状态值在 DTSP 尚未确认全部语义；只接受明确布尔/文本，数值 0/1 需和 App 比较。
- 定位：在 HA 选项对话框中仅本地显示原始经纬度预览，不写配置/日志/诊断；地图默认关闭，需独立确认坐标系。无额外查询、无位置上传。
- 旧原始码实体按精确 entry ID 清理，已有测量 ID 保持不变；缺失的新增字段不创建实体。用户已存在的自动化如使用旧实验原始码实体，需要改用新状态。
- 网络安全：固定 SDK 依赖、严格请求白名单、选定 VIN、30 分钟最小间隔、TLS、拒绝车控、重定向和额外请求，均不修改；无真实账户或车辆调用。

## 测试

使用 Python 3.14 / HA Core 2026.12.0 和固定 SDK；合成数据与模拟 HTTP。不将合成数据写成实车效果。

包含原始 16 项回归及新增 App 状态解析、实体注册表升级和不重新登录的选项测试。


## 0.3.0b3 follow-up

Online numeric semantics require owner confirmation from current App status. Configuration shows only the current 0/1 code. Owner-selected mapping accepts known values and leaves unknown unavailable; default unverified. Coordinate selection is explicit; the same DTSP endpoint is used by a community project with GCJ-02, but the actual model must be compared with known location. BSD-licensed eviltransform (pinned commit in coordinate.py) converts GCJ-02 locally. No additional OEM requests or external coordinate service. Synthetic round-trip and unknown code regression tests added.


## 0.3.0b4 follow-up

Synthetic HA integration tests now cover native first setup including online mapping, coordinate conversion and temporary debug, expiry and normal cadence, no reload request during cooldown, preservation of last snapshot on network errors/429, successful partial updates, and instant configuration changes without a second cloud query. Only parsed measurements and opt-in converted location are stored locally, not raw data. The user sees cache status and original report time; a successful incomplete payload replaces the old snapshot rather than mixing fields from different timestamps. No real vehicle calls were made during this automated test.

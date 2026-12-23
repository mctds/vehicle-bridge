# Vehicle Bridge 双车车况 · HA 原生集成

**0.2.0 实验版：HA 实体，不需要 Docker、MQTT、独立网页或外部 Python 依赖。** 面向吉利星愿和奇瑞瑞虎。真实车型接口、登录与签名仍未验证；不要将演示数据当成车辆实时状态。

## 安装（Home Assistant 2026.11+）

1. 设置 → Marketplace → 从链接添加（Add from link）。
2. 填入 `https://github.com/mctds/vehicle-bridge`，类型选择 Integration（集成）。
3. 安装 0.2.0（或主分支相同版本），并按 HA 提示重启 Core。
4. 设置 → 设备与服务 → 添加集成 → 搜索 Vehicle Bridge，选车辆品牌，数据来源选离线演示。
5. 重复添加另一品牌，打开设备页面查看原生 `sensor` 实体；没有额外仪表盘。

以前的 0.1.0 是独立应用，已停止推荐。可以在 设置 → 应用 中删除旧仓库；不要把旧版应用与新版集成混在一起安装。若已安装且有本地授权资料，删除旧应用前先在自己的 HA 内备份（避免泄露）。

## 实验版能力

- 演示：完全离线，生成清楚标注为演示的车辆设备及传感器。
- 真实查询：仅接受车主已经合法获得的只读请求 JSON；不是自动登录或 Token 刷新工具。签名有效期、具体车型兼容性须进一步确认。
- 吉利：动力电量、续航、总里程、锁/充电原始码、上报及读取时间。
- 奇瑞：剩余油量（单位未确认）、续航、里程、胎压、车门/锁原始码、时间。坐标明确核实为 WGS84 才允许手动开启原生 device_tracker，默认关闭。吉利坐标格式未核实，不创建位置实体。
- 未知字段显示不可用；信息只代表厂商云端缓存，非车辆实时安全状态。查询间隔至少 30 分钟，证书验证、固定 HTTPS 目的地和路径、拒绝重定向、没有车辆控制/唤醒指令；授权或数据结构错误时暂停，限流后至少 1 小时再试。
- 授权信息只保存在 HA 本地 config entry（HA 管理员和备份可访问，不是加密保险箱）。诊断只提供品牌、模式、间隔和暂停状态，不含凭证、车况、VIN、位置。不要上传令牌、请求 JSON 或实车日志。
- 更新授权：设备与服务 → Vehicle Bridge 集成的菜单 → 重新配置；同一设备品牌和模式保留实体 ID。

## 研究参考

仅参考公开接口结构和字段，不复制未获许可的签名或登录实现。
- [吉利银河参考版本（MIT）](https://github.com/lyj5812/geely-galaxy/tree/6e4af415c32c07c5e4f5c22b8fdcd37c7b0e44e9)
- [奇瑞公开参考版本（未见许可，仅参考结构）](https://github.com/cumtwjq/chery-arrizo8-ha/tree/7cc94d4dbb6642eda76c73329a2bdb2dbbf7d51c)
- [HA Marketplace 自定义集成](https://contributors.home-assistant.io/marketplace/guides/integrations/)

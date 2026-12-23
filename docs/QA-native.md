# 0.2.0 HA 原生集成验证
- 实际 Python 3.14 / Home Assistant Core 2026.12.0 + pytest-homeassistant 2026.12.0，不启动 Docker 或 MQTT。
- 8 个通过的集成测试：双车演示产生 21 个传感器及卸载（无网络、无模拟位置）；重复配置；拒绝非固定接口；真实模式测试替换外部 HTTP 查询为模拟结果，验证手动刷新与重启限流、脱敏诊断、拒绝授权后暂停、429 冷却、明确 WGS84 时的位置 tracker，以及重新配置。
- 测试执行：`uv pip install 'homeassistant==2026.12.0' 'pytest-homeassistant==2026.12.0'`，`python -m pytest -q tests_native`。测试环境跳过与车辆集成无关的 Bluetooth 模拟 fixture（依赖中一个符号已删除）。
- HTTP 原始传输和解析模块沿用 v0.1.0 的独立实现；没有真实车辆凭证、网络查询、HAOS 用户实际安装或 Marketplace 在线下载试验。
- 内置 demo 值全为模拟，未知数据不可用，无控制平台。

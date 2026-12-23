# Vehicle Bridge 双车车况

面向 HAOS 的独立、最小权限车况应用，支持一个中文界面管理吉利星愿与奇瑞瑞虎8 PRO，向 HA 原生 MQTT 发送只读数据。当前 `0.1.0` 是**离线与授权查询链路实验版**，还未验证真实账号、实车、HAOS 容器运行；不是可直接登录车主账号的正式版。没有提交车主账号、Token、VIN 或签名密钥。

- 只读车况采集、状态快照、默认30分钟间隔、固定目的地、标准证书校验、拒绝重定向和控制请求。
- 演示及本地脱敏 JSON 解析，不访问车辆；MQTT 连接测试独立进行。
- 查询必须由车主获得合法访问授权。已有项目只作为公开字段和接口研究参考，不使用其逆向签名材料；奇瑞仓库没有明确许可，不复制其代码或卡片。
- 原生 MQTT sensor / device_tracker，固定实体，不接收控制主题。定位默认关闭。无外部地图和脚本。
- 运行：`python vehicle_bridge/app/main.py --data ./data --port 8099`（仅监听 loopback；用于本地预览）。依赖 MQTT：`python -m pip install --require-hashes -r vehicle_bridge/requirements.txt`。测试：`python -m unittest discover -s tests -v`。HAOS 具体步骤见 [使用指南](vehicle_bridge/DOCS.md)。

## 源码研究参考

- [吉利银河 MIT 仓库固定版本](https://github.com/lyj5812/geely-galaxy/tree/6e4af415c32c07c5e4f5c22b8fdcd37c7b0e44e9)
- [奇瑞公开仓库固定版本（未见 LICENSE，仅做接口结构研究）](https://github.com/cumtwjq/chery-arrizo8-ha/tree/7cc94d4dbb6642eda76c73329a2bdb2dbbf7d51c)
- [Home Assistant Ingress](https://contributors.home-assistant.io/apps/guides/ingress/) / [MQTT 服务发现](https://contributors.home-assistant.io/apps/guides/services-discovery/)

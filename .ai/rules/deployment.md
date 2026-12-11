# 部署与证据

- GitHub标签触发Actions，tools/build_release.py使用运行文件白名单打包。安装见DEPLOY.md，不依赖相邻仓库xrctl。
- 仅在示教机安装用户服务xr-lerobot，官方Python为~/.venvs/h1-lerobot；整机仅需原厂ROS驱动。
- 只有HTTP网页端口8092，无配对设备TLS监听。ROS使用有线Zenoh域0，不用旧DDS XML。
- 升级保留local.json、完整var和原始标定/姿态。2026-12-08用户明确要求：用户执行一键安装时自行负责安全状态，安装器不检查/拒绝活动任务，不加承托确认，直接停止服务后升级。此授权不允许自动测试发真机动作。重启后USB只查询连接，不自动运动。
- 自动验收只用FakeDriver、隔离ROS图和离线数据；未明确授权不操作现场、不commit/push。
- 示教PC 192.168.3.32：`ssh xrrobot@192.168.3.32`（免密key，不是wlab），服务根~/xr-h1-lerobot，`systemctl --user restart xr-lerobot`，Python ~/.venvs/h1-lerobot/bin/python，健康 http://127.0.0.1:8092/api/v1/health。本地文件为CRLF，手工同步时先转LF；先备份到var/upgrades/<名>-<时间>/original.tgz。\r
- 日志与var/checks保留本机，不入Git，不向文档复制凭据。

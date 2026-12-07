# 部署与证据

- GitHub标签触发Actions，tools/build_release.py使用运行文件白名单打包。安装见DEPLOY.md，不依赖相邻仓库xrctl。
- 仅在示教机安装用户服务xr-lerobot，官方Python为~/.venvs/h1-lerobot；整机仅需原厂ROS驱动。
- 只有HTTP网页端口8092，无配对设备TLS监听。ROS使用有线Zenoh域0，不用旧DDS XML。
- 升级保留local.json、var和原始标定/姿态。结束活动任务并承托示教臂后才重启；重启后USB只查询连接，不自动运动。
- 自动验收只用FakeDriver、隔离ROS图和离线数据；未明确授权不操作现场、不commit/push。
- 日志与var/checks保留本机，不入Git，不向文档复制凭据。

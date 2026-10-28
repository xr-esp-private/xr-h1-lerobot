# 部署与证据

- 当前双端更新使用相邻xr-h1-ros2/tools/xrctl lerobot；新设备首次安装入口tools/setup.py、tools/service.py，参见docs/new-device.md。
- 原生Driver1代码在相邻xr-h1-ros2/src/xr_arm_driver与xr_arm_core，统一`tools/xrctl lerobot stream-publish remote --supported`发布，不复制旧二进制或手拼colcon路径。
- 机器人地址/工作空间以相邻ROS根.env.xr-sync为准；本平台config/local.json是本机角色/业务IP配置，两者不得混为同一配置。
- 当前业务trainer192.168.3.49、collector192.168.3.195；HTTP8092网页，HTTPS8094配对设备通道；公网/新设备地址不是此常量。发布前核对实际服务WorkingDirectory，开发机不是客户trainer，不能对本机误执行客户发布。
- 升级ROS wire2 target/ack必须双端匹配，版本+实际DDS目标/确认端点就绪才ready；probe成功不等于目标链路成功。
- 部署后核对线上源码及HTTP静态哈希、native能力/已加载标定、正式服务路径；磁盘文件更新不等于运行进程已更新。
- 保留身份/配对/标定/数据/环境；服务重启可能断开USB，恢复原绑定仅查询，不默认触发回零/失能/动作。
- 驱动重启可能卸力，用户现场支撑授权须核对；发布工具在切换前检查活动槽为空，不能中断正在跟随的会话。
- 原生与平台版本回退须匹配；每次发布保留独立时间戳备份，旧rollback仅还原单位不足以回退二进制。
- 验收记录var/checks与ROS.runtime本机保留、不入Git；文档记结论及证据路径，禁止粘贴密钥/密码。

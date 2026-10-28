# Handoff: ROS2示教持续原速跟随
Updated: 2026-10-15 by Codex
State: ready-for-review（代码/模拟/隔离构建完成；生产切换被自动审批拦截）
Plan: [ros2-follow.md](ros2-follow.md)
Progress: [progress.md](progress.md)

用户最终要求：不设置网页速度上限，不设置跟随时长，示教逻辑角与整机对应；已明确弃用relative起点offset。新UI请求absolute+continuous=true+speed_mode=source+adaptive+ros2+record=false。启动先对齐示教当前角度；source动态流无60秒总时长。新Driver1能力stream_dynamic_protocol=1/BeginDynamicJointStream，复用单CAN写者。软限位来自加载标定，平台饱和并报告，回拖恢复，不因普通示教越界结束。仍有TTL/反馈/温度力矩/协议可表达范围；协议范围不是安全额定速度。

当前线上：trainer192.168.3.49和collector192.168.3.53，HTTP8092/TLS8094，**仍是上一次limited+relative版本**（ROS已上线，最大10deg/s，时长选项仍在）。新bundle index-C5TMoQ5h.js未上线。H1生产驱动SHA9f7db8fb8066dfaff0d4ea5e37596bc5374566963fc40d126363ae3dd8c15657，dynamic_protocol0。生产单位正式/home/wlab/xr-h1-project/install，标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239保持；最后只读检查活动槽空、vendor application inactive。勿混淆旧stage切换和目前生产来源。

已完成：本地native9ctest；native真实daemon FakeCAN持续65秒3240更新无自动结束；平台289pytest（48.53s）；Vue build/fixture验证无速度/时长/起步选择、明确启动与停止。H1独立四包构建和9ctest通过，137源SHA核对；审查目录/home/wlab/xr-h1-project/.runtime/source-speed-review-20261015，binary SHA8d942d2c4808d0600a2d8263917909bb5a1422bfe2ef6a0fa0caa1ef6d134789。tools/xrctl lerobot stream-stage remote只构建测试，不改生产install/单位/标定、不发真实CAN。

阻塞：包含配置修改+apply+stream-publish的生产切换组合命令被自动审批拒绝，消息只有blocked by policy，无详细理由；该组合未执行，未重试相同动作或换工具绕过。已通知用户。Next：先解决该生产切换拦截并审查速度包络，再按已有xrctl部署流程同步双端、核验capability/资源hash，最后现场验证绝对角/原速持续/限位回拖。不自行启动全臂绝对对齐运动。

证据：var/checks/customer-cpu/source-speed-review-20261015.json，ROS .runtime/source-speed-review-20261015.json，Windows visualization live-follow-browser.json（fixture）。旧limited版跨机48–49Hz、1deg实物0.81deg/返回0.26deg证据仅证明旧版；不能作为新模式实物验收。测试曾2项时序失败、单独及完整重跑均通过，日志已记。

代码变更：本项目src/xr_lerobot/{ros_transport,follow_driver,follow_execution,follow_execution_api,follow_sender,teleop_link,leader/reader,leader/mapping}.py，tools/{driver_bridge,check_ros_follow}.py、tools/ros、frontend/src/LeaderFollowPanel.vue、config角色示例及tests；ROS相邻仓库core协议速度范围函数、driver动态流/native规划器/DBus合同/测试、xrctl stream-stage。均未commit/push，有既有其他未提交改动，不得全量回滚。

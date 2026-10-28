# FAQ

> 初始化时依据已确认会话和源码整理；后续从journal蒸馏更新。单条不超过10行。

## Q: 怎么区分训练端和采集端？
- A: core读取角色模板与config/local.json；role=trainer/collector。发现公告携带角色，配对和API继续校验。GPU决定训练设备，不决定角色。
- files: src/xr_lerobot/core.py、discovery.py、app.py；config/trainer.json、collector.json。
- since: 2026-10-15初始化审计。

## Q: 示教机械臂和整机用什么接口互通？
- A: PC USB-CAN读6电机+官方手持输入；映射成逻辑rad，通过签名ROS2目标流到H1，H1持久D-Bus桥调用Driver1。HTTP用于网页与会话启停。
- files: leader/reader.py、leader/transport.py、ros_transport.py、follow_sender.py、tools/driver_bridge.py（Python路径均位于src/xr_lerobot）。
- since: 2026-10-15双臂实时修复。

## Q: 训练模型输出角度怎么适配当前整机？
- A: 反归一化后按JOINT_NAMES重排成左7+右7绝对逻辑rad，匹配H1标定哈希；Driver1完成电机方向/零偏/比例换算。合成模型不能当真机专家模型。
- files: src/xr_lerobot/action_adapter.py、follow_sender.py；tools/live_policy_worker.py；docs/follow-execution.md。
- since: 2026-10-15初始化审计。

## Q: 示教臂零位、方向与J7在哪里改？
- A: 零位/方向/比例属于示教适配，不改H1标定。向导负责操作；J7在映射里可hold，官方ADC/JOY来源在handheld。回零只到已记录J1–J6参考。
- files: src/xr_lerobot/leader/{calibration,alignment,mapping,homing,handheld}.py；frontend/src/LeaderSetupWizard.vue、LeaderMappingMode.vue。
- since: 2026-10-15初始化审计。

## Q: 双臂ROS2确认中断、跟随一卡一卡，先看哪里？
- A: 先看最新job/session和接收Hz、ACK年龄/序号；确认两端wire2与decode_errors。源速度跟随使用异步审计和native40ms插补。软件压测通过不代表实物手感通过。
- files: docs/rt-follow-fix.md；src/xr_lerobot/{ros_transport,follow_sender,follow_execution,follow_audit}.py；相邻xr-h1-ros2/src/xr_arm_driver。
- since: 2026-10-15-dual-arm-realtime.md。

## Q: CPU电脑可以训练VLA吗？5步代表什么？
- A: 支持auto降级CPU；5步是5次优化器更新的样例链路验收，不是训练5个完整数据集，也不代表真实任务已经学会。
- files: tools/ml_runtime.py、smolvla_worker.py、ml_worker.py；docs/auto-training.md、cpu-validation.md。
- since: 2026-10-15初始化审计。

## Q: 工作台连接、首次方向和夹爪标定在哪里？
- A: 示教工作台直接连接左右USB及目标整机；首次对接按零位→关节方向→夹爪张合→保存走完。仅夹爪维护可用同向导快捷入口，未保存修改必须保存或放弃。
- files: frontend/src/LeaderPage.vue、LeaderSetupWizard.vue、GripperCalibration.vue；docs/ui-implementation-20261016.md。
- since: 2026-10-16用户纠正后实施。

## Q: 保存单侧或切换J7为什么会影响另一侧夹爪？
- A: 曾有配置整段替换缺陷；现在单侧gripper更新合并另一侧，关节/J7更新保留grippers，停用保留合法端点。排查时对比保存前后的mapping并复现API，不只看按钮成功提示。
- files: src/xr_lerobot/leader_api.py；tests/test_ui_workflow.py。
- since: 2026-10-16夹爪与网页问题蒸馏。

## Q: 示教臂回0太慢，提速后又报超速怎么办？
- A: 回零目标默认/上限10°/s，实际20°/s保护独立保留。启动有1秒平滑加速；失败看home fault的轴号、速度、阶段与反馈年龄，不能提高保护阈值或以FakeTransport结果证明实物已解决。
- files: src/xr_lerobot/leader/homing.py；tests/test_leader_homing.py；journal/2026-10-16-home-startup-overspeed.md。
- since: 2026-10-23蒸馏两条回零现场记录。

## archived
<!-- 过时条目移至此处 -->


## Q: 整机拒绝 stream_start_misaligned 是什么？
- 开流时起点须在软限位内且与当前角度差≤0.05rad；钳位语义上线后限位外可开流(见D016，需托臂发布)。
- files: xr-h1-ros2/src/xr_arm_driver/src/driver_daemon.cpp

## Q: 示教臂"电机状态异常"哪里来？
- homing.guard_sample: status∉{0,1}=驱动器自报故障码(受力对抗触发,硬件保护)；或入口initial校验要求失能而电机仍受力(僵尸使能,入口需自动失能)。
- files: src/xr_lerobot/leader/homing.py, handheld_capture.release_zombie_motors/trajectory_test

## Q: 回放一卡一卡/中途超时停住？
- 卡=按0.2s跳台阶(已改相邻点线性插值)；超时=目标匀速自走拉大执行误差触发0.15rad漂移FAULT(已改反馈跟步:误差≥0.1暂停推进)。
- files: src/xr_lerobot/leader/capture_hold.py tick RETURNING

## Q: robot-link显示ros_ready=false可信吗？
- 示教臂未就绪时该接口走兜底(round_trip_ms=0)根本没测链路；CLI `ros2 topic pub --once`短超时可能未发出。诊断先用round_trip_ms判断是否走了真实路径。
- files: src/xr_lerobot/teleop_link.py

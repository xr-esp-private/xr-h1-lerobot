# 升降高度随采集起点绑定（10-27）

- intent: 用户指出整机升降高度影响抓取几何，不绑进初始姿态会导致臂在任意升降位置运动。问"升降高度能够获取吗"。
- availability: 机器人控制台 `GET /api/lift/status` 实时提供 `position_m`（实测1.294m，fresh=true，行程带0.90–1.30m，`xr_arm_console/lift.py` 缓存自ROS `/xr/arm_lift/state`）。
- change: ① follow_execution_api.lift_state(p)——collector 从 console_url 读升降（2s超时、1s缓存、失败返回空），`follow-driver-state` 端点合并输出；② capture_pose.record 把 `lift_position_m` 写进起点（不可读则省略，兼容）；③ capture_pose.validate 在轮次开始/返回前校验当前升降与起点差值，容差 LIFT_TOLERANCE_M=0.01，超差报"升降高度与起点不一致（当前X，起点Y），请先调回"；任一侧缺失不拦截（旧起点/旧整机兼容）。trainer 侧 driver_state() 自动携带，无需改流程。
- tests: test_pose_records_and_validates_lift_height（记录/一致/超差/容差内/缺失兼容）+ test_lift_state_reads_console_with_cache（读取/缓存/失败缺省）；全量383通过。
- deploy: collector .20 与本机已部署重启；.49 待用户 rsync（trainer 无需改动但同步无害）。
- followup-idea: 自动把升降调回起点高度（经 motion guard 的 /xr/motion/request/lift）未做——涉及升降运动链路，需单独授权与验收；当前为读取+校验+人工调整。
- pitfalls: lift_state 用 p._lift_cache 挂在 Platform 上；console 8088 仅机器人本机可达（console_url=127.0.0.1:8088）。
- distilled: 2026-10-27

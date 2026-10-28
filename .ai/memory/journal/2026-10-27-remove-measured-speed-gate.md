# 移除实测速度软件否决（10-27）

- intent: 用户在跟随调姿设置起点时报"left：实测速度超出回零预设（20.6°/s > 20°/s）"失败；明确要求删除层层加码的检测条件、降低操作难度——"要求的就是能够到达目的"。
- root-cause: 调姿流程长按记录→capture_hold.hold()使能保持，此刻操作者手仍在移动，反馈速度天然超20°/s；homing.guard_sample 的即时速度否决（10-16现场回零超速后保留的"保护"）在 tick 中触发 FAULT。人手正常摆动20-60°/s，20°/s门槛与"动手摆臂"的工作方式根本冲突。
- change: guard_sample 删除速度幅值否决，velocity 仅保留有限性校验与故障快照诊断字段（去掉 velocity_limit_deg_s）；homing.tick 缓加速注释同步。指令速度上限（回零≤10°/s、回位5°/s）、位置跟踪/漂移/限位/温度/力矩/超时/停止及电机驱动器自身超速保护全部保留。capture_pose.record 的"摆稳后长按"（<2.9°/s）保留——仅在保持确认后执行，不构成额外障碍。
- tests: 删除2个断言速度否决的用例，新增 test_measured_overspeed_no_longer_aborts_return、test_fault_snapshot_identifies_axis_and_preserves_after_release（力矩触发保留快照覆盖）、test_guard_sample_allows_hand_movement_speed_but_rejects_bad_data；motion-failure 参数用例去掉velocity项。全量375通过。
- deploy: 本机WSL与collector .20已rsync+重启验证；trainer .49仍旧代码（host_source字段缺失证实未重启成功），需用户跑 rsync + systemctl --user restart。
- pitfalls: leader-return-zero.md/progress.md里"保留即时20°/s"为历史记录不再代表当前合同；docs/handheld-capture-guide.md已更新。用户方向：不要为防御性目的增加会拦截正常操作的软件门禁，硬件级保护为准。
- distilled: 2026-10-27

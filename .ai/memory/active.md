# Active Context

- current: 2026-12-09 取消整机关节软限位：有线位置流直接发布，本机不再校验/夹紧 14 轴限位；已部署 3.32 并重启。未commit/push/发Release。
- status: awaiting-confirmation。等待用户现场验证“重新调姿”能正常进入（原报错：原厂位置接口、控制权或 14 轴限位未就绪）。
- user-intent: 用户明确“直接不要那个模型了，完全取消这些限位的内容”“直接发”。不要再引入任何限位来源（不读 /robot_description、不读配置、不让用户填）。
- runtime: 3.32=示教PC，整机原厂ROS/Zenoh 10.42.0.2:7447；当前 ros state=ready、feedback/commands/health 均 true、competing=[]；allow_hardware_execution=true。

## 本轮实现（3.32 已生效）
- worker: tools/ros/teleop_ros_worker.py 删除 /robot_description 订阅与限位下发；tools/ros/wired_position.py 的 PositionLease 去掉 limits（begin/submit/target 不再按关节限位校验），保留 0.075rad 步长与 0.095rad 消费窗口保护。
- driver: wired_teleop.WiredDriver.snapshot 不再输出 joint_limits；begin 不再发送 limits，只保留 allow_hardware_execution、ensure_wired、起始姿态 0.05rad 一致性。
- capture: handheld_capture.prepare 只检查 stream_protocol（位置接口/控制权），删除 14 轴限位门槛；capture_pose.validate_robot_pose 不再夹紧，实测角原样记录，姿态不再写 robot_joint_limits。
- execution: follow_execution 的 s['joint_limits'] 允许为空，所有限位裁剪/检查按“有才用”降级；follow_sender 的 bounded_goal 同理。
- config: configuration.normalize 丢弃 ros_direct_joint_limits、ros_direct_calibration_sha256（两者均已无消费者）。
- 合同: vendor_joint 合同不再含 calibration_sha256（“坐标绑定哈希”已删），action_adapter.same_contract 只对 vendor_joint 忽略该键，logical_joint 仍严格比对。

## 证据与备份
- tests: 735 passed / 12 skipped（.venv-agent 全量，102s）。新增 test_wired_begin_publishes_without_joint_limits_or_coordinate_hash；改 test_pose_record_* 为“不夹紧”；test_follow_execution 真机默认开关用例改为显式 false（默认已 true，原用例早已失败）。
- deploy: 备份 ~/xr-h1-lerobot/var/upgrades/no-joint-limits-20261209164618（含被删的 wired_model.py）；文件 md5 与本地一致；远端 py_compile 通过；服务 active、http 200。
- rollback: 需要时从上述备份 original.tgz 解回并重启 xr-lerobot。

## 走弯路的教训（勿重复）
- 首次按“原厂模型限位”实现（/robot_description + tools/ros/wired_model.py）在 3.32 实测失败：整机发布的是 joint1-l..joint7-l，我按文档版 URDF 假设 left_arm_joint_1，解析全缺；用户随即要求彻底取消限位。该模块与订阅已删除，勿再加回。

## 待用户确认
- 现场重新调姿是否不再被拦；若仍报错，先看 prepare 的 stream_protocol 与实际 ROS ready 状态，不要重新引入限位。
- 现场回零手感：重新调姿时示教臂是否从当前保持位直接慢慢走到零位（不再卸力、不砸）。
- 未验证：真实调姿/录制/回放动作（本轮只做了软件与部署验证，未发任何真机目标）。

## 2026-12-09 示教臂回零：先抓住再回零
- 现象（用户现场）：重新设置调姿时先 supported_release，右臂下落，homing 报“反馈位置偏离允许跟踪范围，停止并卸力”，再次卸力。
- 根因：homing 使能后仍按 0.5s 缓慢升增益，且立刻朝零位走；释放后的自由下落让 |指令-实测| 越过 0.051rad 门槛。
- 修复（leader/homing.py）：使能确认后新增 HOLDING 阶段——把指令冻结在抓住时的实测角、增益 0.4→1 于 0.3s 内建立、扭矩上限用保持包络(12/4N·m)；稳定(≤0.07rad 且 ≤0.06rad/s 持续0.25s)后才 MOVING 到零位。MOVING 仍保留 0.051/0.3rad 偏离与超时保护；4s 抓不住则报“示教臂未能稳定保持，请托住后重试”。
- 证据：新增 test_released_arm_is_caught_where_it_is_before_going_to_zero、test_arm_that_cannot_be_held_stops_with_a_clear_message；735→737 passed。3.32 已部署 homing.py 并重启（备份 var/upgrades/home-catch-20261209171106）。
- 已被用户否决（2026-12-09）：上述“先卸力→就地抓住→再回零”不是用户要的。用户要求：示教臂在任意位置就近回 0°，不要先卸力。

## 2026-12-09 回零改为“接管保持通道直接走”（替代上一节）
- 用户要求：任意位置就近回零，不许“先卸力再回 0”。已实现保持通道移交：CaptureHold 的 token 直接交给 Homing，不 disable、不重新使能。
- homing.preview：新增 holding_sides()；已保持的侧接受 status==1 反馈，guard 用保持包络(12/4N·m)，preview 返回 holding 列表。
- homing.tick PENDING：若该侧 adopted 且 capture_hold.is_holding → 取 hold.arms[side]['token']，从 hold.arms 删除，t.begin_home(token)，直接进 MOVING（ramp=1，command 从实测角起步，按 speed_deg_s 走）。
- 回零完成：若 token 仍是接管的那个，直接 hold.arms[side].update(target=零位) 继续受力；release_tick 对 adopted 且 SUCCEEDED 的臂也走 adopt 分支，不再卸力。after_return='hold' 语义不变。
- handheld_capture.home_leader_to_zero：仅当两侧都已 HELD 才跳过 supported_release；否则（零重力/切换中）仍按原流程托住后卸力。
- 证据：新增 test_arm_already_held_goes_to_zero_without_dropping_power（断言无 disable、无 enable、步长≤speed*dt、结束后仍 HELD）。

## 2026-12-09 保存示教姿态报“已核验示教配置”
- 根因：有线直连下 capture_pose 记的 leader_profile_version = vendor-handheld-raw-v1（整机角度源），calibration.native_mirror_gains 却要求它与示教标定 id 相等 → 必然报错。
- 修复（leader/calibration.py）：profile_version 为 NATIVE_ANGLE_SOURCE 时直接用当前 active 标定（仍校验 schema/source_layout/scale_operator_confirmed/direction_evidence/device），无 active 时提示“先应用零位/方向适配”；只有“既不是 active id 也不是角度源版本”才报配置已更换。
- 证据：新增 test_wired_mirror_accepts_vendor_angle_source_pose。

## 2026-12-09 UI：提示移到右栏
- HandheldCapturePanel.vue：左栏只留控件；错误/提醒统一进右栏“手柄操作”卡片下的 notices 列表（error/warn/info 三色，max-height 34vh 可滚动），新增 notices computed 汇总 status.error/holding/base_motion/home_release/trajectory_test/镜像提示/安全提示。
- 构建：frontend npm run build 通过（vue-tsc + vite），dist 已部署。

## 部署（2026-12-09 17:29）
- 备份 var/upgrades/hold-takeover-20261209172913/original.tgz（homing/capture_hold/calibration/handheld_capture）。
- 远端 py_compile 通过，服务 active、http 200、前端新包 index-Ce0TMRh9.js 生效、ros state=ready。
- 全量测试：738 passed / 12 skipped / 1 flaky（test_follow_execution 的 claw 时序用例，单独复跑与整套重复均通过）。


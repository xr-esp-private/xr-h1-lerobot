# 跟随断流自动恢复，TTL操作层取消（10-27）

- intent: 用户现场跟随中"ROS2目标确认中断，结束跟随（确认年龄1.305s…容忍1.3s）"，随后明确要求：不要这么复杂、网络一不好就完犊子、能不能不要TTL直接发送。
- change: 三处连环门拆除。① trainer RosPeerTarget.update 删除确认年龄杀会话，断流时持续发布并标记 ack_stale（任务日志显示"确认超时，整机保持中，链路恢复后自动继续"）；真实拒绝(accepted=False)仍立即失败。② collector follow_execution.update 的"会话已过期，禁止恢复运动"改为自动恢复：deadline过期时先 driver.begin(保持位置,原速度,ttl,dynamic) 重新获取流再下发（driver_busy 表示原生流未超时，沿用即可；真失败在后续update上报）。③ collector 后台 poll 不再因 target_watchdog_expired 判死会话；仅保留 session_duration_limit(非连续60s)、审计/录制失败、目标仍在流动时的驱动异常判断。
- ttl-positioning: 原生驱动TTL(100-1000ms)不动——它是发送端彻底死掉时机械臂保持受力的最后保险；配合自动恢复后操作层感知不到TTL：断流=暂停保持，恢复=自动续跟，无需人工。未改xr-h1-ros2原生代码。
- safety: 恢复帧走全部既有门禁（绝对目标、跳变/限位/限速、逐帧校验、J7保持、序号去重）；断流期间机械臂保持受力（原watchdog行为）不变。
- tests: test_follow_execution两处EXPIRED断言改为ACTIVE+恢复续跟；新增 test_stream_gap_keeps_session_and_resumes_without_operator（3秒中断自动续跟，begins=2）；test_ros_adaptive两处"确认中断"改为ack_stale标记继续发布；FakeDriver加begins计数。全量376通过。
- deploy: 本机+collector .20已rsync+重启验证；trainer .49仍需用户跑同一条 rsync + systemctl --user restart 命令。
- pitfalls: stop()里deadline过期标EXPIRED的旧语义保留（纯记录）；capture_control开录仍要求deadline新鲜（断流中不该开录）；align阶段超时30s仍在（断流超过30s的起始对齐会失败重试）。
- hardening: 同日两起实物失效加固：① PeerTarget.call对ConnectError/ConnectTimeout自动重试3次（握手瞬断不再直接失败，timeout 3→5s）；② 原生超时后旧流转驻留保持占用关节且桥接层begin双臂全有或全无，恢复路径改为begin失败→finish→重试begin（原生支持驻留无缝接管），RosPeerTarget对stream_ended/driver_busy/parked等瞬态拒绝码不杀会话继续发布。380测试通过，.20+本机已部署，.49待用户rsync。
- misaligned-fix: 同日晚用户实物复现 stream_start_misaligned（right）：恢复开流用过期的last_target_rad，断流期间跟踪滞后/保持漂移>0.05rad即被原生拒绝。修复：resume_begin改用snapshot(0.)的当前实际位置开流（失败回退last_target）；开流成功后last_snapshot=None作废缓存（否则poll在0.05s内复用开流前快照误判driver_ended_or_state_stale——真实硬件同样会踩）。FakeDriver.begin补0.05rad对齐+限位校验复现原生行为。新384测试通过，.20/.49/本机三端已部署。
- distilled: 2026-10-27

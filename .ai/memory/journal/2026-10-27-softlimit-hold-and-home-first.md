# 软限位越限卸力下砸修复 + 调姿先回零（10-27）

- incident: 用户现场跟随中"ROS2整机拒绝: 会话已终止:driver_ended_or_state_stale"，随后**左臂卸力下砸**。原生日志：03:44:53 `release_hold side=left joint_index=4 code=joint_soft_limit_crossed reason=hold_refresh_failed`。数据：left_joint_4 目标已钳位1.9308，反馈2.16（操作者把示教顶到限位，目标饱和但物理越限）→ 限位保持 → 保持刷新每周期校验仍在限位外 → 判失败 → 2026-08-31策略"软限位逃逸立即卸力"释放电机 → 下坠。
- user-order: "软限位越限只需要停下来，不往另一边走，直接卸力不可取，不要管那些策略问题"——明确推翻旧策略。
- native-fix (xr-h1-ros2 driver_daemon.cpp 4处)：① 组保持刷新 ② 单关节保持刷新：joint_soft_limit_crossed 时冻结在当前反馈位置（0.02rad死区就地重锚，外力继续推出只重锚不对抗），miss_streak清零，不判失败；③ 顶层失败分派跳过软限位码（不ReleaseHold也不BeginSafeRetreat回撤）；④ persist回写target_rad防快照误判移交。冻结在限位外的关节重启跟随会被stream_start_misaligned拒绝，恢复=操作者显式停止（卸力）后手动归位。
- native-deploy: 机器人.20上stream-stage隔离构建+9项ctest通过；用户确认托住后 `stream-publish remote --supported` 发布重启（重启按预期stop_runtime释放14个保持）；两服务active、bridge snapshot正常、标定不变。.env.xr-sync已更新指向wlab@192.168.3.20。
- feature: 用户要求"进入跟随调姿前示教臂先回0度"（10-23 free-adjust去掉回零导致整机跟随任意姿态）。handheld_capture.prepare(setting_pose)新增home_leader_to_zero：leader.home('both',10°/s,after_return='hold')完成后无缝交接capture_hold，再开跟随；回零条件不满足给明确原因。381测试通过（新增test_setting_pose_homes_leader_before_following；same-session用例打桩home步骤）。已部署本机，**.49待rsync**。
- docs: handheld-capture-guide.md第3条已改为"先回零再跟随"。
- pitfalls: 原生保持刷新的冻结目标必须回写注册表否则停刷；driver重启必然卸力，发布前必须确认托住+无活动会话（publish脚本自带断言）。
- distilled: 2026-10-27

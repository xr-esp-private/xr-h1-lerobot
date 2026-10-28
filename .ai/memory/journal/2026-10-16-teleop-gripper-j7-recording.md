# 遥控稳定化+爪子/J7接入+录制单页闭环（现场验证通过）

- date: 2026-10-16（用户确认"现在测试可以了"）
- intent: 用户逐项报障→定位→修复→现场验证：晃动、目标中断、无活动驱动、爪子不可控、J7错位、越限卸力、回零卡死、录制流程。
- root-causes-and-fixes:
  1. 晃动: 原生dynamic速度环∞加速度+4.0追赶增益+尖峰前馈(实测p95 0.35/max 1.18 rad/s)。修复:加速度4.0 rad/s²、前馈80ms一阶低通、增益2.0(adaptive_stream/driver_daemon)。
  2. "无活动驱动"掩盖真因: ros_transport _receive的update成功后snapshot与poll竞态,NAK带"无活动驱动"。修复:透传会话记录的真实reason;QoS lifespan/帧除龄0.2→0.5s;ACK中断阈值随TTL(ttl+0.3)。
  3. 爪子链路(从无到有): 原生UpdateJointStreamWithVelocityAndGripper(同租约同停止,StreamJson能力位stream_gripper_protocol);桥接白名单漏加曾报"不支持的Driver1方法";反馈缺失降级为盲发(总线被关节流占满,曾把右臂流杀掉);越力只封闭合方向保持抓力;**双写根因**:残留held_grippers与流命令每20ms打架把爪子钉在全开——带爪子目标的更新现在清除该侧停泊保持。J7零位锚定厂商公式中点(废弃人工记录,旧记录-2.0在轮端点导致启动时腕自动转到极限)。
  4. 越限语义(B方案,操作员决策): joint_soft_limit_crossed不再整侧卸力——该关节命令冻结保持受力,反馈回界内自动恢复,其余关节继续跟随。附回归测试(pin_feedback模拟)。
  5. 标准位: robot-park端点(MoveJoints双臂回0°,hold=true治本腕下垂出限位;0.17 rad/s为协议实测顶速;轮询等待真实到位防运动中启动;已在0°时already_parked秒回);一键双方回零(整机回零+示教臂homing both并行);示教臂回零速度3→5°/s。
  6. 录制单页闭环: follow-sessions/{sid}/recording会话内片段启停(recorder生命周期随指令);调试/录制双模式(purpose字段,调试模式整机端硬拒录制);gripper_position/gripper_opening入观测行;proxy白名单加recording/robot-park/model-installations;模型页远程安装;映射POST曾丢grippers段(已修:保留合并)。
  7. 基础设施: 整机IP .53→.195(local.json host/DDS绑定/.env.xr-sync/配对mDNS自愈);xrctl stream-activate指向写死的teleop-stream-stage旧目录,正确发布路径是stream-publish。
- verification: 平台pytest 302通过;原生ctest 9/9(越限冻结恢复/爪子降级/盲发/limit-hold等回归);整机实测:50Hz满载爪子精确到达目标并保持、回零13s/2.2rad到位保持14关节、流启动在0°位accepted、J7轮中位=腕0°、用户确认爪子/J7/臂控全部可用。
- pitfalls: 构建失败后跑旧二进制误导诊断多次(必须确认colcon Finished);mock把命令值即时回写反馈掩盖越限场景(pin_feedback模式解决);.accepted()是字段不是方法;gdbus数组参数用原生Python元组格式;MoveJoints异步返回需轮询到位;ExecuteMultiStep有两处同型guard块需按注释区分锚点。
- hardware-pending: 左臂手持模块JOY通道恒0且左爪反馈feedback_timeout,待换修后采值启用(代码两侧对称已就绪)。
- next: 真实素材端到端验收(录≥2段→拉回→导出→训练→远程安装);可选"导出并训练"一键;爪子力度常量0.5可调。

distilled: 2026-10-16

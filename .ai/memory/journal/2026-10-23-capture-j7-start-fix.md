# 首次准备J7检查修复

- intent: 用户明确要求修复并重启，并确认已托住/结束本轮；随后明确采用“回零后手动调滚轮/夹爪，按按钮才录制”的简单流程。
- change: mapping.capture_pose_errors默认仅检查J1–J6；follow_sender首次准备不再因未自动回零的J7失败，仍原位零速度保持。record_start在卸力前执行全14轴检查，未对齐则保持同sid、enabled=true、HOLDING，播报adjust提示，允许手调后再按开始。
- scope: 不采用相对offset，不改标定/方向/绝对J7随动，不改变JOY夹爪链路；整机resume完整姿态门槛仍保留。
- verification: 新增滚轮非零但电机对齐、真实电机偏差仍拒绝、滚轮未调好不卸力/不录制且保留会话等回归；74相关pytest通过，独立复核pass。完整回归和部署结果随后补记。
- operations: 用户已确认可以重启，远端只读确认capture disabled、capture_hold RELEASED。六文件已双端暂存并验SHA，版本handheld-j7-start-fix-20261023。
- next: 完整回归通过后通过xrctl统一逻辑重启两端平台，恢复原查询连接并核对在线SHA；不自动触发回零或录制。

## 发布结果

- 完整346pytest通过，独立复核pass；六文件双端SHA一致。
- 两端平台已通过统一服务管理逻辑停止后启动，collector/trainer均ready；训练端原左右USB查询连接恢复，无使能或运动。
- 线上健康检查与文件SHA通过，采集DISABLED、保持RELEASED、leader.valid=true、语音资源可用，整机无活动跟随。证据var/checks/handheld-j7-start-fix-20261023/live-verification.json。
- 下一步由用户按“首次准备→手调滚轮→开始录制”现场重试；本轮没有自动回零/卸力/跟随或录制。

distilled: 2026-10-23（与active同步，替代上一条诊断中相对参考建议）

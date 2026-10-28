# 首帧确认缺失与左臂启动反馈异常

- intent: 用户反馈“确认年龄=Nones，发送序号=59，确认序号=0，容忍1.3s”，要求解释原因；本轮只读诊断。
- evidence: 最新trainer job d1504e8f2132469192871d5982d2ea73，对应collector session 8d27cd9dfc65423988e4d9d576a2e480，2026-10-23 07:36:26.819 UTC建立，07:36:27.329以driver_ended_or_state_stale退出，seq/received_count均0。trainer wire_tx59/ack_rx0；collector target_rx59/wire_tx0/decode_errors0/rejected_frames0，双方ROS ready且端点互见。
- root-observation: 整机sudo只读journalctl原生日志07:36:27明确：release_after_step_joints side=left request_id=8d27cd9dfc65423988e4d9d576a2e480-left code=command_stopped reason=joint_feedback_unavailable。确认流中断是后续症状；当前证据证明左臂启动反馈异常并停止，不足以判断具体关节/CAN硬件故障或时序根因。
- current: 只读Driver1状态左右14关节当前valid=true、新鲜；左侧没有保持组、右侧保留7轴保持组。trainer capture FAULT，示教J1–J6左右仍HELD；整机无活动会话，未记录起点/片段。不得因当前反馈恢复就声称故障已修。
- pitfalls: 历史ros-teleop.log尾部仍有旧.22地址错误，不可当作本次原因。wlab无普通journal读取权限，journalctl普通账号显示No entries；经已授权凭据sudo只读查询才取得当前原生日志，凭据仅进程环境未落盘。trainer follow-status为collector专属会403，诊断按role读取。
- changes: 无产品代码/配置修改、无重启、无释放保持或实物动作。诊断材料在var/checks/capture-pose-setup-20261023/*-ack-diagnosis.json，真实原因应在后续修复中向trainer错误透传。
- verification: 双端API/DB会话/ROS计数及原生Driver1日志交叉核对；当前反馈读取不代替使能或运动验收。
- next: 定位左臂使能阶段具体关节/反馈时序，补错误透传后在操作者支持下验收；如需重启先确认仍处HELD的示教臂已托住并结束本轮。
- status: diagnosed / underlying-startup-fault-not-fixed
distilled: 2026-10-28

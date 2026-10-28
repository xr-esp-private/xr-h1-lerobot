# 按键记录起点简化：按下即存双侧实际角度（10-27）

- intent: 用户"我的要求很简单：按下按键，记录当前整机角度和示教臂角度，一边存一份，下次跟随从这里开始"——否决"整机必须先跟到示教姿态2°内"的设计。
- change: ① save_following_pose 删除 aligned 15秒等待与settled机制；流程=按住1s→示教臂保持(HELD)→立即播报holding→整机control('hold')→record双侧实际值→pose_saved语音。② capture_pose.record(following_job) 删除 motors_aligned 门槛，直接记录整机实际 position_rad；非跟随路径仍用映射校验。③ 各等待步骤超时带明确中文原因（wait增加message参数）；④ home_leader_to_zero：未连接先单句提示、上一轮保持先supported_release卸力再回零、blockers去重压缩（解决"整墙报错"）。存储：双侧数值都存示教端 leader/capture-start-pose（整机侧无需持久化，轮次由示教端发起携带）。
- tests: 更新same-session对齐断言为直接记录实际值；新增 releases_stale_hold/reports_single_cause/wait_message 用例；387全量通过。
- deploy: 三端src已部署重启。
- followup: ①段后保存双臂仍受力保持属正常状态，但reader就绪错误显示"电机未卸力或状态异常"吓人——改为"受力保持中（本轮采集正常状态，结束本轮后卸力）"/回零执行中提示；②用户问达标含义：trainable=真实专家(hardware+leader)且≥2帧且有效帧≥90%且无错误；有效帧=状态新鲜+相机帧序号新+对齐不确定度≤采样周期(5Hz=200ms)。用户实测段787帧669有效=85%差5个点，alignment_bound_max 0.5s说明相机缓存滞后是主因（3路HTTP缓存取图RTT尖峰）。387测试过，三端已部署。
- distilled: 2026-10-27

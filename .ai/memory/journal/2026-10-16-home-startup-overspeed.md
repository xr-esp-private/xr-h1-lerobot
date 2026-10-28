# 回零启动超速保护与缓加速

- date: 2026-10-16
- intent: 用户现场提示“整机已回0°并保持；示教臂left实测速度超出回零预设”，要求定位并处理。
- evidence: 线上home 2b354d438f264a7a86d2393256a9cfec，08:40:40.326Z启动/08:40:40.739Z结束，双臂10°/s，FAILED，left实测速度超20°/s；两侧release_confirmed=true。当前USB反馈/标定正常，H1无活动跟随/Driver stream。
- files: src/xr_lerobot/leader/homing.py、tests/test_leader_homing.py。
- changes: MOVING后1秒将轨迹速度从0平滑提升至所选速度；实际20°/s逐反馈即时保护不变。健康失败持久化轴号/阶段/启动经过时间/速度/位置/状态/温度/力矩/反馈年龄，message显示轴号和超速数值。固定增益、原生编码/速度0、50Hz输出、超前/跟踪/卸力/现场确认均保持。
- verification: 48回零专项与319全量pytest通过；独立Reviewer pass；新增启动加速限幅、超速轴号快照落盘和发送间隔内即时保护回归。未修改Vue，无需重建。
- deploy: 两端平台更新，SHA efd5566ca6eb7b2df83e3a30d4ad1a95c8a6968c15ee9428c7b20f447b0a41f4一致；恢复原左右query_only连接，valid/calibration_ready=true，零位/映射版本保持。证据var/checks/home-startup-20261016.json，备份路径同证据。未自动回零/跟随/Driver重启。
- pitfalls: 目标10°/s不能证明实测≤20°/s；原错误未记录轴/速度/phase，无法回溯确定物理根因。使能后立即推进轨迹与0.5秒增益爬升重叠，重力漂移/追赶为候选而非定论。FakeTransport不模拟真实动力学，不得宣称此次缓加速已修复实物超速。
- follow-ups: 操作者托住、现场确认后先5°/s单独回零，再验证10°/s；若继续失败依据新fault定位轴和实际值，不能提高保护阈值或自动重试。左JOY/左夹爪反馈问题与真实采集→训练→部署→实机验证仍未闭环。

distilled: 2026-10-23

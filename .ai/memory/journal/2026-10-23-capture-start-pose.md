# 自定义起始姿态与播报增强

- intent: 用户因桌面遮挡否定每次回0°，要求手动摆示教臂后网页/手柄记录起始姿态，双方在采集前及每段后回该姿态受力保持，语音提示接管，按键才卸力录制，并加大提示音。
- change: capture_pose.py独立持久化12示教原始角及14整机映射角，绑定USB/示教版本/映射/目标整机及其标定contract；保存仅查询、拒绝外部目标。默认必须有有效姿态，不能回退0°。
- motion: CaptureHold保持Reader租约返回J1–J6；collector同sid capture-return由新代次ROS帧驱动，5°/s有界缓加速，反馈实际到位settle后保持。录制与返回互斥，封存后才自动回程，J7被动仍手动。
- ui: 三个不同按键（记录/开始/结束），记录当前姿态、应用按键、绑定/保存时间及RETURNING/HOLDING引导；保留三路预览。
- audio: 新prepare/pose_saved/returning/at_start离线语音，所有提示压扩限峰0.89；主要语音RMS提高1.9–2.9倍；paplay/pw-play显式100%。本机训练端系统音量原已100%，不以过载提升；证据var/checks/capture-start-pose-audio/normalization.json。
- pitfalls: 旧零位API不接任意目标，必须使用独立保存的姿态；返回期间Reader状态必须持续有控制所有权。复核发现取消与本地启动回程竞态，已用同一锁串行token检查和动作；迟到RPC不发布代次。API新增body忘记类型会变查询参数，实际TestClient路由测试已捕获并修正。
- verification: 62相关pytest、Vue构建通过；独立Reviewer pass-with-notes（已修P1，35专项独立复跑）；完整回归进行中。无实物动作。
- status: deployed / ready-for-onsite-test

## 上线结果
- 完整360pytest通过；新增及采集38专项在最终输入校验后通过；62相关专项通过。Vue构建与独立Reviewer pass-with-notes，已报告的取消竞态修复并加确定性线程回归。
- 当前双端无活动任务且示教保持RELEASED，经统一服务管理重启并恢复原左右USB仅查询连接；26文件源码及HTTP静态SHA一致，bundle index-BS3W_4Vs.js。没有自动记录姿态或触发回程/跟随/录制。
- voice-test实际播放HTTP200，available=true，volume_percent=100；RMS/限峰证据var/checks/capture-start-pose-audio/normalization.json。
- 浏览器确认记录按钮可用、未保存姿态时启用禁用、三路实时画面正常；已通过“应用按键”保存记录键左3（长按1秒），原开始左2/停止右2保持。未点击记录姿态或启用。
- 证据var/checks/capture-start-pose-20261023/live-verification.json；截图C:/Users/ceoifung/.codex/visualizations/2026/10/23/01a16665-27b6-7562-a215-52c1aedf871b/capture-start-pose.png；备份两端var/deploy/capture-start-pose-20261023/backup。
- next: 操作者托住/摆稳后记录避桌姿态，再显式启用；现场验双方保持、开始卸力、停止保存后自动返回及两段同sid。软件测试不代替实物回程与声量体验。
distilled: 2026-10-28

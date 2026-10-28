# 项目阶段快照

## Stage 0 — 初始状态审计（2026-10-15）
- arch: FastAPI平台提供collector采集/接收和trainer示教/训练，Vue3网页；ROS2传实时目标，D-Bus复用相邻ROS工程单CAN写者Driver1。
- stack: Python>=3.12/setuptools/FastAPI/Uvicorn，Vue3/TS/Vite，少量C++原生USB桥；平台与LeRobot双虚拟环境、Jazzy/Cyclone独立worker。
- size: 初始化前受审计范围161文件；src36 Python、tests21 Python、frontend/src17、tools32（31 Python+1 C++）、docs32 Markdown、config15。忽略缓存/egg-info、vendor、var、环境、node_modules/dist/build/.git等。
- state: 293平台pytest、Vue构建/browser、9native本地与H1正式通过；两端服务上线、wire2/源码及静态hash核对；65秒完整双臂FakeDriver发布49.64Hz/接收42.38Hz、Stop与断流通过。以上来自本轮已有证据，初始化本身不重跑运动。
- debt: 用户完整实物跟随/最新手感未验；之前driver_ended_or_state_stale缺瞬时证据；无线偶发约0.35秒ACK间隙；录制写盘性能独立验收；部分旧计划保留历史IP/未部署描述，优先最新handoff。
- routing: 15模块区分示教读取、真实示教回零、跟随发起、整机执行与ML；保留AGENTS原文，新增规则/记忆，无commit/push。

## Stage 1 — 现场稳定化与完整双端网页流程（2026-10-16）
- 前期现场验证完成双臂/J7/右夹爪与片段录制，左JOY/夹爪硬件仍待处理；真实素材训练闭环未验。
- 页面按工作台直接连接→首次零位/方向/夹爪→跟随录制组织，数据导出与模型部署归对应业务页；305平台测试、Vue、完整14轴及连续片段fixture通过，双端上线。
- 蒸馏5条journal：FAQ补完整首次流程与局部配置丢失；规则强调后台状态、精确API路由测试、配置合并和不拆散用户操作依赖；修正IP/J7/JOY旧规则。
- 路由补GripperCalibration/RobotMonitor与实施证据。部署后原查询连接恢复、标定/身份保持，不自动运动、无commit/push。

## Stage 2 — 回零诊断与采集取景完善（2026-10-23）
- 蒸馏五条journal：回零提速/启动超速、反馈诊断、模型入口收敛及手柄采集三路预览。
- FAQ/规则固化目标速度与实测保护的区别；UI地图新增独立预览组件，记忆区分软件验收与实物效果。
- 当前347pytest、Vue构建与独立复核通过，双端六文件发布并恢复查询连接；网页三路真实取景正常。实物连续片段仍由操作者现场验收。


## Stage 3 — 单条示教v3现场迭代：按键标定/轨迹简化/镜像换算/倒带播放（2026-10-28）
- 一天内闭环：IP自愈沿用；按键五键方向标定+方向化映射；轨迹改"切换录/停+保存键完成"；镜像改两侧标定逻辑角换算(删MIRROR_SIGN)；回放改录制节拍倒带+线性插值+反馈跟步；新增仅示教臂/联动整机轨迹测试与正向去安全位(GOING_SAFE)；软限位钳位语义(驱动,隔离构建待上线)；相机503根因修复(console ROS线程监督)。
- 409 pytest全过；.49部署重启/.14同步；教训沉淀D014-D017与FAQ(误诊链路、回放卡顿、电机状态异常)。
- 待现场：v3整环验收+镜像逐轴确认；驱动钳位上线(托臂)。

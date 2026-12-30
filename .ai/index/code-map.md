# Code Map

当前架构：单机有线示教、采集、训练与模型运行；整机仅运行原厂ROS驱动。先读本表和`.ai/memory/active.md`。

## 安装、配置与发布
- entry: install.sh（镜像测速/切换/官方摘要校验）；tools/install_release.py（停服/快照/原目录切换/健康检查/回滚）；tools/install_paligemma_tokenizer.sh（Release 上的 PaliGemma tokenizer 装到 ~/.cache/huggingface/hub）；tools/{setup,install_ml,service}.py；configuration.py。
- data: config/default.json→config/local.json；官方~/.venvs/h1-lerobot；用户服务xr-lerobot。
- permissions: tools/install_usb_mapping.py自动授予dialout/audio组和指定示教USB/声卡设备权限，install_release.py快照/回滚规则、成员资格和原节点权限。
- release: .github/workflows/release.yml→tools/build_release.py白名单包；release.json记录标签与提交。
- docs: DEPLOY.md；docs/official-h1-environment.md（官方环境 SOP，先于本项目安装）；docs/configuration.md；docs/releases.md。
- field patch: tools/deploy_patch.py显式Python文件SSH同步、LF转换、备份/编译/健康/SHA256、失败回滚；3.32连接与命令见DEPLOY.md“给维护AI”。

## 平台与任务
- entry: src/xr_lerobot/{cli,app,core,job_management,log_stream,upgrade}.py。
- responsibility: 单HTTP监听、本机SQLite、任务幂等、重启恢复、日志SSE与服务重启互锁。
- boundary: 无设备配对/发现/HTTPS8094、跨机代理、传输及整机安装。

## USB示教与标定
- entry: src/xr_lerobot/leader/{reader,transport,native,handheld,calibration,mapping,homing}.py；leader_api.py。
- data: 六电机+手持ADC/JOY；固定查询白名单；按键/夹爪标定。frontend/src/leader-connections.ts负责已绑定选口、同设备别名排重与连接/反馈状态展示。
- native: tools/native/leader_core.cpp；vendor/xr_arm_reference；安装编译至var/native。
- mapping: leader/serial_binding.py与frontend/src/LeaderUsbBinding.vue工作台顶部插拔向导；tools/map_leader_serial.py独立CLI；tools/{install_usb_mapping,leader_usb_helper}.py固定root socket助手；docs/leader-serial-mapping.md。

## 零重力、保持与回放
- entry: leader/{official_gravity,capture_hold}.py；handheld_capture.py；capture_pose.py；capture_scope.py；work_trajectory.py；handheld_buttons.py、handheld_base.py。
- responsibility: 按键采集编排、作业姿态、片段间回位、原轨迹镜像、联动HOME后卸力；有线镜像用mapping.native_mirror_ratios按固定物理镜像比（与URDF及已核验标定一致）推导，无需人工标定。
- boundary: USB租约、实测HOME/标定档案、停止和反馈保护；J7按既有腕角规则处理。

## 原厂有线ROS
- entry: ros_transport.py；wired_teleop.py；wired_teleop_api.py；tools/ros/{teleop_ros_worker,wired_position,wired_samples,camera_worker}.*。
- network: wired_network.py选择可达物理有线链路；默认auto，支持手动。RosTransport周期重选，CameraFeed共享selected_network并释放旧订阅。
- data: Zenoh域0，绑定有线端点10.42.0.2:7447；IPC、关节/相机、位置发布记录和控制权。
- base: BaseControlPanel.vue只读测试/手动启用，映射统一在HandheldCapturePanel.vue原弹窗；/leader/base-control→handheld_base.py独立按键续租，独立测试不依赖示教会话；采集使用每轮默认关闭的motion_buttons_enabled，经/motion-buttons显式授权，test/capture作用域隔离。tools/ros/wired_base.py按用户要求直接/cmd_vel发布（无来源/订阅计数门禁），独立速度租约，USB身份/ROS代次变化取消启用，松键/断流补零，不进入手臂action。
- boundary: 不生成CycloneDDS XML，不启动旧签名DDS target/ACK和配对探针。原厂位置流无速度前馈；上一消费目标步差而非实测角窗口，见docs/wired-follow-timing.md。

## 执行与策略调度
- entry: follow_execution.py；follow_execution_api.py；follow_sender.py；follow_driver.py。
- responsibility: 本地会话、TTL、停止、采集状态与策略调度；硬件WiredTarget，演练LocalTarget/FakeDriver。
- policy: policy_schema.py、policy_feedback.py、policy_replanning.py与tools/live_policy_worker.py。

## 数据与导出
- entry: action_recording.py；demonstrations.py；exporting.py；dataset_management.py；artifacts.py。
- responsibility: 发布目标/反馈/图像本机录制、质量校验、LeRobot导出、回收站与模型引用保护。
- tools: export_demonstrations.py；import_dataset_archive.py；dataset_stats.py。

## 训练与模型
- entry: training.py；model_management.py；tools/{ml_worker,act_workflow,smolvla_worker,active_state_processor}.py。
- data: ACT/SmolVLA、续训、预处理、训练统计、检查点、模型封包与实际环境元数据。
- compatibility: official_contract.py、official_training.py等按engine保留既有官方16维合同，不能重标旧数据。

## 网页
- entry: frontend/src/App.vue；LeaderPage.vue；HandheldCapturePanel.vue；PolicyRunPanel.vue；PolicyRunMonitor.vue。
- data: 固定本机导航、录制/训练/模型状态，ExportTaskPanel.vue与export-tasks.ts管理本机导出。
- shared: GripDiagram.vue（图内按键标注/高亮，旧标定图兼容）；RecordGroup、DatasetBatchDelete、dataset-batch/time、CameraMjpeg、mjpeg、training-metrics。

## 当前文档与验证
- docs: docs/README.md；官方环境/架构/配置/示教/USB/训练/排查/发布各独立现行手册。
- tests: tests/test_workstation_install.py、test_wired_teleop.py及示教、数据、训练回归；frontend/tests。
- history: 已移除旧course、docs历史/交接/任务目录与根问题清单，按Git历史追溯；.ai保留内部工程记忆。有线跟随ELF合同和现场验收边界保留在docs/wired-follow-timing.md。

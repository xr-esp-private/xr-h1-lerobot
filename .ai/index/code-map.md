# Code Map（路由总表）

## task-doc: 官方ROS本机录制与训练改造（2026-11-30实施中）
- entry: docs/agent-tasks/official-local-ros-workflow/plan.md；handoff.md记录当前步骤。
- goal: 官方遥操/原生LeRobot流程，原网页适配，启动任务的后台主机订阅ROS并本机保存，不强制collector录制。
- boundary: 独立官方环境、原生16维interleaved新合同，旧数据/模型保留；不自动实物测试。
- implementation: src/xr_lerobot/official_{contract,api,workflow,dataset}.py；tools/official_{runtime_probe,worker,session_runtime,stop,dataset_validate}.py；frontend/OfficialWorkflowPanel.vue。
- status: T02–04会话/官方worker/本机封存已有软件证据，T06工作台部分构建通过；T05官方训练/模型/推理、T06余项、T07真实ROS/部署未完成；详见handoff，不把模块通过当全链路完成。


## task-doc: LeRobot官方原生驱动接入方案（2026-11-27，仅方案）
- entry: 相邻`xr-h1-ros2/docs/plan/lerobot-official-driver-plan.md`。
- scope: 保留现有平台/主臂，迁移vendor_joint观测、原生流式会话、16维数据与旧模型兼容；不自动升级训练环境。
- route: tools/driver_bridge.py、src/xr_lerobot/{action_adapter,follow_driver,teleop_link,policy_schema}.py及相邻gateway vendor_backend/vendor_ros_backend。
- status: proposal-only，未修改运行代码/部署；record_data流不等于MoveIt碰撞规划，先T0只读核验再T1。


## task-doc: 官方机械臂网关迁移（2026-11-24待现场验收）
- entry: 相邻`xr-h1-ros2/docs/plan/vendor-gateway-migration.md`。
- implementation: 相邻motion_guard的vendor_backend/vendor_ros_backend/gateway_client；console的arm_client/state；本仓tools/driver_bridge.py、follow_driver.py、tools/release/xr_ros_release.py与xr_install.py。
- responsibility: 原网页/HTTP与LeRobot业务接口保留；官方ROS适配融合网关；生产路径无机械臂D-Bus，保留原厂application/x1。
- status: 软件迁移及统一回归完成，已部署3.51观察配置、待用户现场验收；未发实机动作。坐标、保持、流式停止、力矩等未经现场验证时明确拒绝执行；不恢复旧驱动。

## task-doc: 整机RK3576 NPU开发交接
- next-route: `docs/wsl-closed-loop-next-plan-20261109.md`推荐以WSL GPU、新鲜观测及实际停稳后取帧先完成静态抓取，RKNN暂停为独立支线；仅方案未实施。
- board-audit: `docs/agent-tasks/onboard-rk3576-npu/board-audit-20261109.md`为H1实际同缓存CPU/RKNN对照及选择性FFN量化107帧结果，原INT8在ORT1.19.2缺ConvInteger内核。
- audit: `docs/agent-tasks/onboard-rk3576-npu/result-audit-20261109.md`复核实现后FP16/INT8归因、代码回归及本机离线对照，硬件极限尚未证明。
- entry: `docs/agent-tasks/onboard-rk3576-npu/handoff.md`；完整开发合同`plan.md`；事实记录`progress.md`（同目录）。
- responsibility: T00–T12实施、AC-01–17验收、现有与待开发命令、无动作/实物测试、封存与回滚。
- notes: 原2026-11-06指导文档是历史基线；11-09已实现部分RKNN并实测，当前精度/实时/抓取仍未完成验收；实际芯片RK3576。

> 2026-10-15初始化。先读本表与memory/active.md，按职责定位后只读候选代码。每模块≤8行；目录审计不等于运行验收。
> 本项目在ROS仓库上一级同级目录；原生H1执行代码不在本目录，见相邻xr-h1-ros2。历史文档不覆盖最新handoff/验收。

## module: 启动、配置与任务持久化
- entry: `src/xr_lerobot/cli.py`；`src/xr_lerobot/core.py`；`src/xr_lerobot/job_management.py`
- responsibility: CLI/Platform、配置叠加、SQLite对象/任务与幂等、任务清理
- data: role/config、job、events、var/db；SSE日志由src/xr_lerobot/log_stream.py负责
- depends: src/xr_lerobot/app.py组装FastAPI；安装/服务入口tools/setup.py与tools/service.py
- release: tools/release/build_release.py 构建签名离线包；xr_install.py 管理版本/接管/切换；xr_ros_release.py 管理原厂 H1 ROS2 的签名包与 systemd 快照恢复；xr_fleet.py 使用可信台账分发；upgrade.py 提供运行版本和安装互锁。
- notes: config/local.json为设备本机配置，模板IP不是实际状态；平台环境不导入Torch

## module: 设备发现、配对与权限
- entry: `src/xr_lerobot/discovery.py`；`src/xr_lerobot/app.py`；`src/xr_lerobot/core.py`
- responsibility: mDNS公告、配对证书/指纹、令牌与角色校验
- data: 设备ID、role、业务地址、配对记录；HTTP8092与设备TLS8094
- depends: zeroconf、httpx、cryptography、平台状态
- notes: 发现公告不等于鉴权；CPU/GPU不决定角色；不读取/打印身份密钥
- notes: lan.py 选当前网卡/掩码；discovery.py 运行期重绑 mDNS、周期/失联触发 HTTPS 探测；discovery_probe.py 有界连接与证书针对此连接认证；回归 tests/test_discovery.py

## module: H1只读观察采集
- entry: `src/xr_lerobot/collector.py`
- responsibility: 后台读取控制台状态/JPEG、开始/保存/废弃采集与质量报告
- data: 14维raw_motor反馈、相机、observations、manifest；observation-only动作为空
- depends: core任务、现有H1 console_url
- notes: 1–5Hz与缓存时间限制见README；不是传感器硬件同步时间，网页关闭不结束录制

## module: 数据集管理与回收站
- entry: `src/xr_lerobot/dataset_management.py`；`frontend/src/DatasetBatchDelete.vue`；`frontend/src/dataset-batch.ts`；`frontend/src/dataset-time.ts`；`frontend/src/RecordGroup.vue`
- responsibility: 列表摘要、引用阻塞、软删除、恢复和永久清除；本地/远端列表按北京时间日期分组/筛选，RecordGroup统一日期/示教任务分类的折叠/标题全选，dataset-batch切组保留其他组选择；当前筛选批量删除/回收站清空与部分结果
- data: dataset/trash/tombstone、manifest与目录容量
- depends: core数据库、制品合同
- 有线历史数据：`tools/import_dataset_archive.py` 离线校验归档清单和文件哈希，原子入库，由现有数据中心读取。
- notes: 活动/传输/模型引用校验不能省略，永久删除不让同ID静默复活；metadata管理URL以目录ID为准，缺files旧恢复清单用lstat inventory统计storage_bytes及删除版本，保留原manifest，PURGING冻结inventory支持断点清理

## module: 数据和模型传输/主动接收
- entry: `src/xr_lerobot/transfers.py`；`src/xr_lerobot/receiving.py`
- responsibility: 分块、续传、校验、原子入库、接收租约与回执
- data: manifest、4MiB分块SHA256、upload/transfer与接收状态
- depends: 已配对设备TLS、artifacts
- notes: 上传成功保留源；传输中断与重复发送不等于删除/重新采集

## module: Jetson 推理服务
- entry: `src/xr_lerobot/jetson_inference.py`；`tools/jetson_inference_service.py`；`tools/jetson_policy_bridge.py`；`tools/jetson_install.py`
- responsibility: 计算板只收命令并跑现有 live_policy_worker；整机桥接 stdin/stdout，把日志写回原监控窗
- data: 内网 8096、token、模型目录；不打开 8092 网页
- depends: 整机 config.jetson_inference；follow_sender.LivePolicy 在配置存在时改走桥
- notes: 未配置时仍是本机推理。开机后 DHCP 地址变了，整机按 orin0 上保存的 MAC 重新找到计算板并写回 local.json；计算板按同一网段的当前地址监听。安装脚本默认只检查，`--apply` 才装 JetPack CUDA 13.2 与 aarch64 PyTorch。tests/test_jetson_inference.py

## module: 训练、离线推理与模型管理
- removal: model_management.py 删除本机模型包、检查安装/回滚及任务占用；App.vue 模型列表确认；dataset_management.py 读取剩余模型引用。
- entry: `src/xr_lerobot/training.py`；`tools/ml_worker.py`；`tools/smolvla_worker.py`
- responsibility: 训练/推理子进程、checkpoint、模型包/安装/回滚
- data: ACT/SmolVLA、预设、loss、模型与归一化参数、安装版本
- depends: tools/ml_runtime.py auto CPU/CUDA、独立.venv-lerobot；实时策略tools/live_policy_worker.py（FP32与验证一致；时延补偿显式可选默认关）；tools/active_state_processor.py注册xr_active_state_v1，在归一化后只保留活动侧状态，训练/推理/导出共享序列化步骤；tools/act_workflow.py含来源划分/每千步验证及单臂活动侧独立误差；tools/dataset_stats.py修uint8统计与校验；tools/repair_dataset_image_stats.py派生修复历史统计。
- notes: ACT生产预设使用视觉预训练/归一化、dropout=0（单完整录制对照），act_workflow.configure_training_dropout同步续训配置/模块并记录变更，initial_motion_indices只排人类启动等待的训练采样前缀，保留原完整验证并另存活动段验证，smoke仅验链路；ACT的resume_model_id只接同数据版本权重/pre/post/split，追加steps并累计TB步数，fresh optimizer，tests/test_training_continuation.py与test_image_statistics.py验收；ACT/SmolVLA可离线inference-jobs；本地加载不下载初始化权重；collector安装/回滚权限不变。

## module: 整机RK3576 NPU后端（T00–T12开发中）
- entry: `src/xr_lerobot/policy_backends.py`（平台侧纯stdlib协议）；tools/build_policy_probe_fixtures.py、tools/build_policy_rknn.py、tools/check_policy_backend.py、tools/benchmark_policy_backend.py、tools/probe_npu_environment.py
- responsibility: backend枚举auto/torch/onnx_cpu/rknn解析（显式rknn缺制品/target不符即失败禁止静默回CPU）、backend_variants制品schema校验、观测时间质量分级；fixture构建(与训练评估同口径1045/865+FP32参考+PNG物化sha256)、ONNX→RKNN两段转换(导出段.venv-lerobot/转换段.venv-npu-convert，源SEALED只读)、后端精度/不变性对照(AC-05: 关节≤0.5°/爪≤0.02/无NaN/分类无新翻转；AC-06: 右侧扰动逐位不变)、板端只读环境探针；benchmark_policy_backend.py为AC-09/10性能基准(预热50+次数/时长模式,P50/P95/P99/max/丢弃率+RSS/温度/频率,fixture输入并标注非真实观测)
- data: 模型包backend_variants扩展、fixture manifest(来源/拆分/散列)、precision报告、environment.json
- depends: .venv-npu-convert(rknn-toolkit2==2.3.2对齐板端Lite2)；板端rknnlite 2.3.2/rknpu0.9.8；live_policy_worker现有Torch/ONNX路径不动
- notes: docs/agent-tasks/onboard-rk3576-npu/{plan,handoff,progress}.md为开发合同；do_quantization=False≠全图FP32/全NPU，算子落点以conversion.log为准；local-policy-jobs的velocity硬编码.1745待T05/T07接线修正

## module: 制品与动作合同
- policy: policy_schema.py定义14+2维、两爪有效性、ACT检查点schema；底层Driver1仍14轴。
- entry: `src/xr_lerobot/artifacts.py`；`src/xr_lerobot/action_adapter.py`
- responsibility: 路径/hash/manifest纯stdlib校验，逻辑角动作适配与分发合同
- data: 左7+右7 JOINT_NAMES、logical_joint rad、绝对角、标定SHA、归一化/重排
- depends: 训练包、Driver1合同
- notes: 不是推理worker；系统Python driver_bridge不能间接导入httpx/Torch等venv依赖

## module: 示教USB读取与原生协议
- entry: `src/xr_lerobot/leader/reader.py`；`src/xr_lerobot/leader/transport.py`；`src/xr_lerobot/leader/native.py`
- responsibility: Reader线程独占USB、反馈历史/新鲜度与固定查询白名单
- data: 每臂独立USB、6电机+手持ADC J7；解析src/xr_lerobot/leader/handheld.py
- depends: tools/native/leader_core.cpp编译固定hash vendor引用；leader_api注册接口
- notes: 官方 ttyMasterCANL/R 存在时按侧预选、保持原设备 ID；手动 query_only，连接前检查 arm_record_node，打开后 TIOCEXCL。JOY 仍经已保存映射随动。

## module: 示教臂零重力
- entry: `src/xr_lerobot/leader/official_gravity.py`、`src/xr_lerobot/leader/capture_hold.py`、`tools/native/leader_core.cpp`
- responsibility: 按 3.204 官方 arm_record_node model 11/21 计算 100Hz 双侧 J1–J6 力矩，经现有 USB 租约、缓入与上限输出。
- handoff: 开录按采集范围自动进入零重力。CaptureHold 按阶段混合原厂重力前馈与位置增益，保存就地锁定，保持中以静态重力前馈支撑。位置增益和前馈在同帧 MIT 指令里，沿用 J1–J6 租约。
- validation: `tests/test_leader_gravity.py` 的逐周期官方输出样本和虚拟 USB；`gravity.py` 保留旧 RBDL 静态对照。

## module: 示教零位、方向与映射
- entry: `src/xr_lerobot/leader/calibration.py`；`src/xr_lerobot/leader/alignment.py`；`src/xr_lerobot/leader/mapping.py`
- responsibility: 记录示教参考/方向/比例，向导判定与映射预览
- data: draft/active profile、版本、目标轴历史、held J7、逻辑角
- depends: Reader反馈；config/leader-joint-semantics.json；frontend/src/LeaderSetupWizard.vue
- notes: 独立示教适配不改H1标定；重测已有轴保存后留在本轴，J7可关闭映射

## module: 示教臂回到已记录零位
- entry: `src/xr_lerobot/leader/homing.py`；`src/xr_lerobot/leader_api.py`；`tools/native/leader_core.cpp`
- responsibility: 显式确认后示教J1–J6受限真实回零、停止与卸力确认
- data: 已应用motor_reference、USB绑定、home会话令牌/进度
- depends: Reader单写者、原生home编码；frontend/src/LeaderHomePanel.vue
- notes: 这部分会驱动示教臂，不能标为只读；不控制H1，不支持任意目标，J7不自动运动

## module: ROS2通信与跨机只读对照
- entry: `src/xr_lerobot/ros_transport.py`；`src/xr_lerobot/teleop_link.py`；`tools/ros/teleop_ros_worker.py`
- responsibility: 独立系统ROS worker/IPC、签名目标/ACK、端点协商与只读目标对照
- data: domain81、UInt8MultiArray wire2、probe String、网络统计；tools/ros/teleop_wire.py编解码
- depends: 已配对地址与会话HMAC、Jazzy/Cyclone
- notes: 使用当前发现网卡和已验证的 peer_url；换址自动重建独立 DDS worker，拒绝旧代次会话；只读探针可独立于示教臂输入核对目标和 ACK 端点

## module: H1 原厂有线直连
- entry: `src/xr_lerobot/wired_teleop.py`，`src/xr_lerobot/wired_teleop_api.py`，`tools/ros/wired_position.py`
- data: Zenoh 域 0，原厂双臂位置及健康反馈，已发布角与观测角分开记录
- network: `wired_ros_environment` 给关节和相机 worker 绑定 Zenoh 客户端有线端点。有线 App 与 CLI 只挂本机 HTTP，跳过配对、发现、旧 DDS、远端模型和传输。
- control: `tools/ros/wired_samples.{py,c}` 在 Jazzy 读取发布者 GID；已知旧网关和 MoveIt 空闲时可共存，外部控制活动终止本地会话且不广播全局停止。工作流与实机验收见 `docs/h1-wired-teleop-plan.md`。
- policy: 有线策略在本机取 `WiredTarget.observation`（Zenoh JPEG + 关节反馈），预测角经同一有线位置话题下发。保存片段时整机保持上一已发角度，不用下垂后的实测角。

## module: 跟随任务发起与发送
- entry: `src/xr_lerobot/follow_sender.py`；`src/xr_lerobot/follow_execution_api.py`；`src/xr_lerobot/follow_simulation.py`
- capture: handheld_capture.py后台按键/片段编排，capture_voice.py播放assets/capture-voice离线提示；capture_pose.py保存固定作业姿态及爪初值；capture_scope.py共用单臂活动范围/固定侧关节夹爪约束；handheld_capture.py负责work_pose_ready/保持缓存刷新与scope_ready/generation接管；leader/capture_hold.py固定保持与受限回位，首次可跟随调姿后记录并保持，已存起点启用及每段后返回再按键开录；docs/handheld-capture-guide.md。
- capture-mirror: handheld_capture.py 的 _with_native_mirror 使用实测 HOME 和 calibration.native_mirror_gains 核对的两侧方向/比例。原始轨迹与 J7 保留，USB/标定档案版本变化时阻止镜像，日常界面保留按键标定。
- home: work_trajectory.py负责软限换算与近轨倒带；follow_execution_api.py调度离轨HOME，guarded_home.py和tools/ros/guard_home_worker.py使用H1 ArmPlan/ArmPlanRun及停止确认。
- diagnostic: FollowJob.policy_chunk_points显式完整块原序执行对照，仅非async策略；默认调度不变，tests/test_follow_execution.py覆盖慢首点与完整爪序列。
- wrist: live_policy_worker.fixed_wrist_targets只从checkpoint恒定action统计读取J7；work_trajectory.align_constant_wrists对齐准备轨迹，修复旧环境腕角与新数据不符，不改源模型。
- startup: work_trajectory.nearest_work_trajectory按显式nearest模式接入最近线段并正向去作业位；API auto对hardware policy默认nearest，home模式仍保留，无碰撞规划保证。
- async: src/xr_lerobot/policy_replanning.py提供async_replan单槽最新候选，follow_sender短前缀交接/慢目标更新/源龄检查；tests/test_follow_execution.py与tests/test_policy_replanning.py覆盖并发、旧预测丢弃、在途取消。
- responsibility: trainer任务发起/取消、leader或policy目标发送；纯模拟协议台；PeerTarget.call仅GET及明确capture端点event_id对响应断开有界重试，tests/test_peer_response_recovery.py覆盖不确定POST不重放
- data: 映射q/v、absolute/continuous/source、ACK年龄/序号/RTT、任务日志
- depends: Leader、ML policy worker、ROS或HTTP；work_trajectory.py将绑定标定的示教6轴原始轨迹转为可携带整机7轴逻辑轨迹、部署前校验/双臂共享时序，safe_home_trajectory统一模型/robot-home/示教整机回程（附近接入反向原路，缺路或距离过远拒绝，无直线归零兜底），准备速度对齐示教既有.1745rad/s；tests/test_work_trajectory.py；早期模拟路由follow_api.py
- notes: policy支持observe_only真实观测只推理（无姿态恢复/执行会话/动作）；先预检再HOME14轴验证→环境/作业轨迹，begin后重观测；策略按新鲜实测q/既有限速重定时、累计2秒前缀后重观测；计算/排队/播放分计，等待/慢播保持续租含夹爪，瞬态旧观测有界重取；示教断流恢复仍沿原协议；单臂与段间作业姿态待实施方案见docs/single-arm-capture-work-pose-plan-20261104.md。

## module: 整机执行会话、桥接与诊断审计
- entry: `src/xr_lerobot/follow_execution.py`；`src/xr_lerobot/follow_driver.py`；`src/xr_lerobot/follow_audit.py`
- responsibility: collector目标校验/TTL/生命周期、FakeDriver/SystemDriver和非录制异步审计
- data: follow-execution、内存live_record、accepted-actions.jsonl、有界队列
- depends: tools/driver_bridge.py→D-Bus Driver1；native在相邻xr-h1-ros2/src/xr_arm_driver
- regression: tests/test_camera_worker_lifecycle.py覆盖worker实际订阅切换/退订对象与预热空闲回收；有限策略会话预算扣begin响应时延。
- notes: follow_driver的_read_camera_frames共用推理/缩略预览，空帧或旧缓存均重订阅；并行JPEG降采样后读取持久只读桥接，bridge提供同机采样时间；policy_schema区分源200ms与推理处理/传输1秒，训练校验不变；一侧失败停双侧，40ms插补在native。

## module: 已接受动作录制与专家数据导出
- entry: `src/xr_lerobot/action_recording.py`；`src/xr_lerobot/demonstrations.py`；`src/xr_lerobot/exporting.py`
- responsibility: 记录已接受动作/反馈/图像，筛选真实片段并导出LeRobot训练数据
- data: H1真实q/action、时间误差界、标定/映射版本、episode；相邻有效观测间隔>2/fps必须断段，禁止压缩时间洞。
- depends: tools/export_demonstrations.py、独立ML环境与collector/Driver反馈
- notes: 单独示教录制和合成演练不能伪装为H1专家动作；录制同步持久性能另验
- review: docs/sorting-angle-replay-20261104.md记录原始图像/14轴目标与反馈回放；action是已接受目标，非native插补后setpoint，接管过渡与任务示教需区分。

## module: Vue网页与弹窗交互
- capture-ui: frontend/src/HandheldCapturePanel.vue设置按键、试听、显式准备、本轮状态、手柄操作卡(状态提示+呼吸高亮)与轨迹测试按钮(仅示教臂/联动整机+方向)；CaptureCameraPreview.vue只预览所选相机、隐藏暂停；工作台支持活动侧/同手柄开始结束、固定姿态到位与重试、本轮片段。
- grip-ui: frontend/src/GripDiagram.vue手柄示意(梅花五键+J7拨轮,bit由标定bitOf解析,按下点亮/呼吸高亮)；HandheldButtonCalibration.vue按键方向标定向导(打开即标定,入口在LeaderSetupWizard"首次对接与完整标定"卡)。
- traj-api: /api/v1/leader/handheld-capture/{button-calibration,trajectory-test,trajectory-test-linked}；trajectory-test 仅示教臂，trajectory-test-linked 读取显式 direction，通过非录制 ROS2 跟随按方向单次回放，/end-session 中止。采集 action traj_forward(HOLDING→GOING_SAFE) 独立。回放共用 _replay_paths 与 CaptureHold.return_to_waypoints，HOME=轨迹首点（倒序），作业姿态=末点（原序）；回HOME仅用已录轨迹，缺失/离轨拒绝。单条双臂模式由源侧换算对侧路径及保存目标，未实际到位继续保持待回放。
- linked-home-release: /api/v1/leader/handheld-capture/linked-home-release 复用联动轨迹工作线程，以示教角驱动整机向 HOME 倒放；两个设备实际到位且整机保持后，示教臂才顺序慢卸力。/end-session 可停止回程或尚未发出失能帧的卸力，原独立入口保留用于恢复。
- entry: `frontend/src/main.ts`；`frontend/src/App.vue`；`frontend/src/platform-api.ts`；`TransferTaskPanel.vue`与`transfer-tasks.ts`管理传输任务；`DemonstrationExportPanel.vue`选择本机录制生成训练集（后三者均在frontend/src）；training-metrics.ts排除验证日志，避免混入训练曲线。
- responsibility: SPA入口、/api/v1调用、幂等键、任务弹窗与各功能页面
- data: 角色/设备/数据集/任务/模型状态、SSE日志、示教/跟随指标
- depends: Vue3/TS/Vite；frontend/package.json；构建npm run build
- notes: LeaderPage工作台连接/完整向导/折叠维护，诊断仅只读对照；App统一整机→模型版本→部署；LeaderFollowPanel会话恢复，RobotMonitor整机监控；实施docs/ui-implementation-20261016.md

## module: 策略运行页面参数
- entry: frontend/src/policy-run-params.ts；frontend/src/PolicyRunPanel.vue；frontend/src/PolicyRunMonitor.vue
- responsibility: 新任务并行观测/16点交接默认值、历史重试保参、按实际spec显示模式及显式再来一轮入口
- tests: frontend/tests/policy-run-params.test.mjs

## module: 闭爪前反馈时序
- entry: src/xr_lerobot/policy_feedback.py；tools/build_policy_tracking_profile.py；follow_sender.py
- responsibility: 模型/标定绑定var/policy-tracking统计配置，仅真机并行策略启用；闭爪起始前保持原爪开度送原关节目标，用新鲜实测反馈确认稳定后发原闭爪值；不修改角度/增益/标定
- tests: tests/test_policy_feedback.py；tests/test_follow_execution.py的defers_claw

## module: 相机网页实时预览
- entry: frontend/src/CameraMjpeg.vue、mjpeg.ts；CaptureCameraPreview.vue 与 PolicyRunMonitor.vue 共用。
- backend: app.py 的固定相机路由及配对代理；camera_stream.py 复用控制台8088的压缩JPEG流，单路最多8fps。
- data: 网页实时画面使用multipart MJPEG；数据集回放仍使用视频文件，录制、模型观测和单帧接口各走现有路径。

## module: 官方原生关节点动（控制台）
- entry: 相邻xr-h1-ros2/frontend/src/components/NativeArmPanel.vue，CalibrationPage顶部。
- backend: console/vendor_control.py HTTP；motion_guard/vendor_native.py策略，vendor_backend的VendorJog/VendorStop；guard_node原生关卡与stop fence。
- config: config/devices/h1-f07720af.json；config/vendor-arm/h1-f07720af.json（本机官方参数与来源SHA）。
- contract: vendor_joint独立能力，保留旧logical/LeRobot映射门；0.5～2度单次点动、最高5%官方倍率，停止不代表卸力/保持。
- tests: test_vendor_native.py、test_vendor_control.py、test_vendor_ros_integration.py；验收var/deploy/h1-20261125/native-control-acceptance.md。

# Code Map（路由总表）

> 2026-10-15初始化。先读本表与memory/active.md，按职责定位后只读候选代码。每模块≤8行；目录审计不等于运行验收。
> 本项目在ROS仓库上一级同级目录；原生H1执行代码不在本目录，见相邻xr-h1-ros2。历史文档不覆盖最新handoff/验收。

## module: 启动、配置与任务持久化
- entry: `src/xr_lerobot/cli.py`；`src/xr_lerobot/core.py`；`src/xr_lerobot/job_management.py`
- responsibility: CLI/Platform、配置叠加、SQLite对象/任务与幂等、任务清理
- data: role/config、job、events、var/db；SSE日志由src/xr_lerobot/log_stream.py负责
- depends: src/xr_lerobot/app.py组装FastAPI；安装/服务入口tools/setup.py与tools/service.py
- notes: config/local.json为设备本机配置，模板IP不是实际状态；平台环境不导入Torch

## module: 设备发现、配对与权限
- entry: `src/xr_lerobot/discovery.py`；`src/xr_lerobot/app.py`；`src/xr_lerobot/core.py`
- responsibility: mDNS公告、配对证书/指纹、令牌与角色校验
- data: 设备ID、role、业务地址、配对记录；HTTP8092与设备TLS8094
- depends: zeroconf、httpx、cryptography、平台状态
- notes: 发现公告不等于鉴权；CPU/GPU不决定角色；不读取/打印身份密钥
- notes: host写死IP失效时core.detect_lan_host自动探测替代（host_autodetected事件）；心跳失败及每30秒经resolve_peer主动mDNS重查配对地址；回归tests/test_discovery.py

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
- notes: 活动/传输/模型引用校验不能省略，永久删除不让同ID静默复活；metadata管理URL以目录ID为准，缺files旧恢复清单用lstat inventory统计storage_bytes及删除版本，保留原manifest，PURGING冻结inventory支持断点清理

## module: 数据和模型传输/主动接收
- entry: `src/xr_lerobot/transfers.py`；`src/xr_lerobot/receiving.py`
- responsibility: 分块、续传、校验、原子入库、接收租约与回执
- data: manifest、4MiB分块SHA256、upload/transfer与接收状态
- depends: 已配对设备TLS、artifacts
- notes: 上传成功保留源；传输中断与重复发送不等于删除/重新采集

## module: 训练、离线推理与模型管理
- entry: `src/xr_lerobot/training.py`；`tools/ml_worker.py`；`tools/smolvla_worker.py`
- responsibility: 训练/推理子进程、checkpoint、模型包/安装/回滚
- data: ACT/SmolVLA、预设、loss、模型与归一化参数、安装版本
- depends: tools/ml_runtime.py auto CPU/CUDA、独立.venv-lerobot；实时策略tools/live_policy_worker.py（FP32与验证一致；时延补偿显式可选默认关）；tools/active_state_processor.py注册xr_active_state_v1，在归一化后只保留活动侧状态，训练/推理/导出共享序列化步骤；tools/act_workflow.py含来源划分/每千步验证及单臂活动侧独立误差；tools/dataset_stats.py修uint8统计与校验；tools/repair_dataset_image_stats.py派生修复历史统计。
- notes: ACT生产预设使用视觉预训练/归一化、dropout=0（单完整录制对照），act_workflow.configure_training_dropout同步续训配置/模块并记录变更，initial_motion_indices只排人类启动等待的训练采样前缀，保留原完整验证并另存活动段验证，smoke仅验链路；ACT的resume_model_id只接同数据版本权重/pre/post/split，追加steps并累计TB步数，fresh optimizer，tests/test_training_continuation.py与test_image_statistics.py验收；ACT/SmolVLA可离线inference-jobs；本地加载不下载初始化权重；collector安装/回滚权限不变。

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
- notes: 默认query_only；按键只记录，JOY经已保存映射用于Driver1夹爪随动；禁止旧节点自动使能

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
- notes: wire2需双端一致，probe与目标端点就绪分开；只读对照不启动跟随

## module: 跟随任务发起与发送
- entry: `src/xr_lerobot/follow_sender.py`；`src/xr_lerobot/follow_execution_api.py`；`src/xr_lerobot/follow_simulation.py`
- capture: handheld_capture.py后台按键/片段编排，capture_voice.py播放assets/capture-voice离线提示；capture_pose.py保存固定作业姿态及爪初值；capture_scope.py共用单臂活动范围/固定侧关节夹爪约束；handheld_capture.py负责work_pose_ready/保持缓存刷新与scope_ready/generation接管；leader/capture_hold.py固定保持与受限回位，首次可跟随调姿后记录并保持，已存起点启用及每段后返回再按键开录；docs/handheld-capture-guide.md。
- responsibility: trainer任务发起/取消、leader或policy目标发送；纯模拟协议台；PeerTarget.call仅GET及明确capture端点event_id对响应断开有界重试，tests/test_peer_response_recovery.py覆盖不确定POST不重放
- data: 映射q/v、absolute/continuous/source、ACK年龄/序号/RTT、任务日志
- depends: Leader、ML policy worker、ROS或HTTP；work_trajectory.py将绑定标定的示教6轴原始轨迹转为可携带整机7轴逻辑轨迹、部署前校验/双臂共享时序，safe_home_trajectory统一模型/robot-home/示教整机回程（附近接入反向原路，缺路或距离过远拒绝，无直线归零兜底），准备速度对齐示教既有.1745rad/s；tests/test_work_trajectory.py；早期模拟路由follow_api.py
- notes: policy支持observe_only真实观测只推理（无姿态恢复/执行会话/动作）；先预检再HOME14轴验证→环境/作业轨迹，begin后重观测；策略按新鲜实测q/既有限速重定时、累计2秒前缀后重观测；计算/排队/播放分计，等待/慢播保持续租含夹爪，瞬态旧观测有界重取；示教断流恢复仍沿原协议；单臂与段间作业姿态待实施方案见docs/single-arm-capture-work-pose-plan-20261104.md。

## module: 整机执行会话、桥接与诊断审计
- entry: `src/xr_lerobot/follow_execution.py`；`src/xr_lerobot/follow_driver.py`；`src/xr_lerobot/follow_audit.py`
- responsibility: collector目标校验/TTL/生命周期、FakeDriver/SystemDriver和非录制异步审计
- data: follow-execution、内存live_record、accepted-actions.jsonl、有界队列
- depends: tools/driver_bridge.py→D-Bus Driver1；native在相邻xr-h1-ros2/src/xr_arm_driver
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
- traj-api: /api/v1/leader/handheld-capture/{button-calibration,trajectory-test}；action traj_forward(HOLDING→GOING_SAFE)；轨迹镜像=leader标定逻辑角换算(_mirror_path),回放=capture_hold.return_to_waypoints(period=录制节拍,线性插值,允许执行偏差不暂停,漂移FAULT仅非回放阶段)。语义(10-28定稿):录制开始处=安全位、保存到达处=起点位置;去起点=原序、回安全位=倒序;仅示教臂测试支持保持态换向连测。
- entry: `frontend/src/main.ts`；`frontend/src/App.vue`；`frontend/src/platform-api.ts`；`TransferTaskPanel.vue`与`transfer-tasks.ts`管理传输任务；`DemonstrationExportPanel.vue`选择本机录制生成训练集（后三者均在frontend/src）；training-metrics.ts排除验证日志，避免混入训练曲线。
- responsibility: SPA入口、/api/v1调用、幂等键、任务弹窗与各功能页面
- data: 角色/设备/数据集/任务/模型状态、SSE日志、示教/跟随指标
- depends: Vue3/TS/Vite；frontend/package.json；构建npm run build
- notes: LeaderPage工作台连接/完整向导/折叠维护，诊断仅只读对照；App统一整机→模型版本→部署；LeaderFollowPanel会话恢复，RobotMonitor整机监控；实施docs/ui-implementation-20261016.md

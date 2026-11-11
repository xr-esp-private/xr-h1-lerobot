# H1 整机 RK3576 NPU 推理开发与测试指导书

Status: ready（开发合同已准备；功能尚未开发、性能尚未验收）\
Owner: 接手开发 AI；现场操作者负责物理空间与急停\
Updated: 2026-11-06，Asia/Shanghai

本文是完整实施入口。接手时先读 [handoff.md](handoff.md)，完成各阶段后更新 [progress.md](progress.md) 与 handoff；不得只更新聊天记录。前期讨论见 [方案摘要](../../onboard-rk3576-npu-plan-20261106.md)。源码、实测与本文冲突时先核查并记录差异，不能把旧描述当作真机事实。

## 1. 用户问题与最终交付

用户观察到机械臂接近目标后往返调整，迟迟不能准确抓起，怀疑跨机画面和推理延迟。需要把现有 ACT 模型部署到整机 RK3576 NPU，建立不依赖 WSL 传输图像的本机闭环，并以对照测试确认延迟、往返运动、抓取效果是否改善。

交付包括：可重复的转换工具、可校验的模型包、常驻 NPU 推理后端、本机采集与执行集成、明确显示实际后端的 UI、自动测试、板端性能报告、真实抓取验证记录、部署及回滚说明。不能以“模型成功转换”“任务 SUCCEEDED”或单纯提升 FPS 代替完整任务验收。

本阶段先复用现有模型，固定训练与输入，隔离部署后端的影响。若最终证据显示模型仍有问题，报告具体失败阶段，再单独开展训练修改；不要把降分辨率、重新训练、延迟补偿、提速和 NPU 迁移混在同一次效果对照中。

## 2. 已核实事实、边界与待核实事项

| 项目 | 截至2026-11-06的事实 | 使用要求 |
| --- | --- | --- |
| 开发仓库 | WSL `/home/ceoifung/work/xr-h1-project/workspace/xr-h1-lerobot` | 后续命令默认在此仓库根运行 |
| Windows访问 | `\\wsl.localhost\Ubuntu-24.04\home\ceoifung\work\xr-h1-project\workspace\xr-h1-lerobot` | 不在PowerShell直接运行Bash语法 |
| WSL平台 | device_id `2c95d073-c299-4f88-b587-4c615e9c412f`，本机8092 | LAN地址会变，不能固定旧地址 |
| H1整机 | device_id `866dd6ca-0ff9-4d0d-9fd8-7837f23b3a96`，当前 `192.168.3.12:8092` | IP可变，写操作前校验device_id |
| 真机芯片 | `rockchip,rk3576-wlab-robot-x1` / `rockchip,rk3576`，aarch64 | 编译目标必须rk3576；不是旧文档中的RK3588 |
| 基础环境 | 系统Python有Lite2 2.3.2；librknnrt.so存在；rknpu模块0.9.8；约8GB内存 | 不代表ML虚拟环境可导入、SDK兼容或当前模型能推理 |
| H1源码目录 | `/home/wlab/xr-h1-lerobot`，SSH用户wlab | 使用已信任SSH配置，不绕过主机密钥校验 |
| 教师端 | 历史`.29`地址上轮不可达，不能视为当前在线 | 本任务不需要改教师端或中断示教采集 |
| 候选模型 | `1bd1c39105334e85baceca949ebfa994`，ACT，累计28k | 以此为首轮固定候选，核对manifest与文件散列 |
| 数据版本 | `f0ccafbb792b49228ac1b8a9faaf842c`，35来源 | 不等于用户较早说的20条；按manifest识别版本 |
| 模型结构 | ResNet18、dim_model512、use_vae=false、dropout0 | 无需以RKNN-LLM替代普通RKNN Toolkit2 |
| 观测 | head+left两相机，RGB 480×640；16维状态 | 不是三相机模型；不能强制要求右腕图像 |
| 动作语义 | 5Hz，chunk_size16，n_action_steps8 | 完整预测3.2秒；配置执行8点对应原始1.6秒，限速后实际会更长 |
| 预处理 | normalizer之后有`xr_active_state_v1{left}` | 右关节7..13和右爪15在归一化后置零，不能改为原始角度置零 |
| 当前后端 | `live_policy_worker.py`有Torch/CUDA及ONNX CPU，无RKNN | 拷贝ONNX不会自动调用NPU |
| 本机路径 | 已有`local-policy-jobs`、LocalTarget、Driver1 | 复用现有生命周期，禁止新建CAN写入路径 |

当前模型已有ONNX文件及验证证据，但历史导出工具可能向SEALED目录额外写入未登记文件。必须逐项核对manifest.files；存在文件不等于它已纳入封存传输。后续只向新的构建目录导出，不能修改原SEALED模型。

本次文档核查实际运行了第9.1节只读散列脚本：源模型19个已登记文件的size/hash全部匹配；`checkpoint/policy/policy.onnx`是未登记额外文件。接手时重新核查，不能直接依赖该额外文件完成传输验收。

以下不是已证结论：延迟是往返唯一根因、整机CPU一定比WSL快、RKNN全图一定能编译、NPU一定达到200ms、延长上次60秒运行就会闭爪成功。上次低速实测已出现明显接近运动但未抓取，仍需验证。

## 3. 范围、授权与实施原则

### 3.1 本任务包含

- RK3576环境探测、ONNX→RKNN构建、实际板端加载与测量。
- 固定模型的Torch FP32 / ONNX CPU / RKNN数值对照。
- 模型后端制品的封存、传输、兼容校验与明确选择。
- 本机真实观测只推理、本机低速执行、取消/故障处理和UI状态。
- 反馈时间、模型波动、动作块衔接和驱动跟踪的分段证据。

### 3.2 实施限制

- 阅读根`AGENTS.md`及相关`.ai/rules/`。文档不覆盖用户后续指令；旧规则中的测试限制要结合当前会话授权判断。
- 本指导书本身不构成未来新会话的实物运动许可。接手AI可先完成所有只读、代码、离线和无动作验证。进入真实运动前核实用户授权覆盖当前测试、现场人员避开且急停可用；不得把旧日期的清空确认直接视为现场现在安全。
- 不为NPU任务重启Driver1、使能/卸力示教臂、刷固件、改标定或改原生CAN协议；出现确需这些操作的证据时先说明具体原因和影响。
- 不覆盖原数据、原SEALED模型、身份密钥、本机配置；不提交或推送Git，除非用户另行明确要求。工作区可能有其他AI的改动，禁止reset/clean或整目录覆盖。
- 训练/采集/跟随/传输活动期间不得贸然重启平台；先读任务状态并协调空闲窗口。不要为了检查状态输出令牌、私钥或整个local.json。
- 不放宽反馈有效性、目标跳变、温度/力矩、限速、TTL或取消来“跑通”；不自动反复重放失败的实物动作。

## 4. 接手入口与源码地图

| 入口/文件 | 已有职责 | 本任务修改要点 |
| --- | --- | --- |
| `tools/live_policy_worker.py` | stdin/stdout常驻策略，Torch/ONNX、图像处理、反归一化、动作切窗 | 增RKNN或拆后端；现有顶层import torch，NPU依赖隔离时必须处理 |
| `tools/export_policy_onnx.py` | 全路径pre→ACT→post；opset17；`--verify` | 增安全输出目录/元数据，按实际输入名；不能向SEALED源覆盖写 |
| `tools/active_state_processor.py` | `xr_active_state_v1`注册/归一化后状态屏蔽 | 保持注册顺序、mask位置和保存重载语义 |
| `tools/ml_runtime.py` | Torch设备与线程配置 | 仅Torch后端使用，平台不得导入Torch/RKNN |
| `src/xr_lerobot/follow_sender.py` | LivePolicy、LocalTarget、预检/HOME/作业位、重观测、限速播放/保持 | 传递后端选择与指标；保留动作合同；不要同时改默认执行节奏 |
| `src/xr_lerobot/follow_execution_api.py` | `/api/v1/local-policy-jobs`及本机运行校验 | 增后端与velocity参数；当前velocity固定0.1745，必须修正以支持0.05公平对照 |
| `src/xr_lerobot/follow_driver.py` | 真实观测、JPEG处理、状态读取、帧龄 | 记录各段时间，复用本机来源；保留真相机只推理能力 |
| `src/xr_lerobot/camera_feed.py`、`tools/ros/camera_worker.py` | 本机ROS压缩图缓存与IPC | 仅最新帧、有界队列、可见来源；时间质量标识，后续按profiling减少拷贝 |
| `src/xr_lerobot/policy_schema.py` | 14/16维、爪反馈、动作拆分/钳位、可选延迟切窗 | 保留检查；首轮迁移关闭policy_latency_compensation |
| `src/xr_lerobot/follow_execution.py`、`follow_driver.py` | 会话/TTL/Driver1与FakeDriver | 故障取消、保持、释放资源回归；不另建运动控制栈 |
| `src/xr_lerobot/work_trajectory.py` | HOME反向轨迹与作业位正向轨迹 | 全部保留，禁止直线回零兜底 |
| `src/xr_lerobot/artifacts.py`、`training.py` | 路径/hash/manifest、模型封存/安装 | backend元数据与加载校验；保留源checkpoint兼容 |
| `src/xr_lerobot/transfers.py`、`receiving.py`、`app.py` | 传输、原子入库、模型安装/回滚、任务取消 | 新制品必须纳入既有files校验，不绕过接收流程 |
| `frontend/src/PolicyRunPanel.vue`、`PolicyRunMonitor.vue` | trainer/collector运行请求、参数恢复与监控 | 后端、速度、阶段耗时/失败重跑；保持现有整体样式 |

API现有位置：`POST /api/v1/local-policy-jobs`、`GET /api/v1/jobs/{jid}`、`POST /api/v1/jobs/{jid}/cancel`、`POST /api/v1/model-installations`、`POST /api/v1/model-installations/rollback`。接口受现有鉴权约束，用项目现有认证客户端或同源UI；不要为测试绕过权限。取消响应`cancelling:true`只表示请求已接收，必须继续观察终态和执行端停止。

注意：当前本机运行接口可以直接选择任意本地模型，不要求等于installation.current。因此后端文件/hash/target/预处理兼容校验必须共用函数覆盖**安装与每次运行加载**，不能只改install_model。通用`/jobs/{jid}/retry`不支持follow-control；UI应通过新运行请求重跑。

## 5. 目标架构与后端协议

```mermaid
flowchart LR
  C[本机相机ROS订阅] --> O[最新观测槽与时间质量]
  F[本机Driver1反馈] --> O
  O --> P[常驻RKNN worker]
  P --> A[现有动作合同与播放调度]
  A --> D[Driver1]
  W[WSL训练与转换] -.校验模型传输.-> P
  U[浏览器启动停止监控] -.作业API.-> A
```

### 5.1 后端选择

新增明确枚举：`auto`、`torch`、`onnx_cpu`、`rknn`。`auto`对旧模型保留原优先规则；新NPU测试必须显式选择`rknn`。`rknn`按元数据选择已验收的full或split变体，不临时猜测布局。

显式请求后端若缺库、缺制品、target错误、版本不兼容或初始化失败，任务FAILED且报明确原因；禁止静默切CPU。`auto`发生回退可以保留兼容行为，但必须记录真实engine、原因与告警，界面不得显示成NPU成功。

建议公共接口：`load(artifact, options) -> ready_info`、`predict(observation) -> full_actions + metrics`、`close()`。这里是协议约束，具体类/文件可按仓库风格实现，不必强行搭建插件框架。

### 5.2 常驻worker与响应

- RKNN模型只在worker启动时加载并初始化一次，预分配可复用buffer；不为每帧启动Python或重新init_runtime。
- 复用JSON逐行控制协议，stdout只输出协议，编译/库日志导stderr；当前ready等待120秒、单次结果等待30秒只是兼容上限，不是性能达标标准。
- worker返回完整`[1,16,16]`逻辑结果，经公共层统一执行n_action_steps/爪投影；默认仍前8点，不在不同后端各自隐藏截断。若改变现有分层必须补旧worker兼容测试。
- 至少返回`engine`、`target_platform`、`variant`、实际precision、SDK/runtime版本、制品hash；每次推理带obs_id、camera_seq、预处理/推理/后处理时间。不得把SDK模拟器或CPU回退称为板端NPU耗时。
- NaN/Inf、维度错误、超大输入、缺相机/反馈均明确失败，不下发目标；保留原报错类别，避免一切都包装为“反归一化失败”。
- worker异常退出或超时后停止消费其结果，现有会话走受控取消/保持/清理；释放RKNN context，确认无后台进程继续下发动作。
- 每次请求/响应带job_id、generation和obs_id，取消/切模型递增generation，迟到结果不可写回新会话；无关stderr输出不能被解析成预测。先在控制时钟的FakeDriver测试中覆盖这些情况。

### 5.3 输入输出合同（所有后端一致）

| 内容 | 约束 |
| --- | --- |
| 16维state顺序 | 左7关节、右7关节、左爪、右爪；关节rad，爪0..1 |
| 图像 | head/left命名准确，RGB；先按参考实现解码/resize，NCHW float32 `[1,3,480,640]` /255；resize插值与PIL参考一致 |
| 归一化 | 读取checkpoint真实mean/std/eps；避免RKNN mean/std与ONNX里的normalizer重复执行 |
| active mask | normalizer之后屏蔽非活动侧；不可把右臂原始q置0后再归一化；不得篡改安全检查使用的原始反馈 |
| 模型动作 | `[1,16,16]`；前14为绝对逻辑关节角rad，末2为开度；不做无依据的坐标或度/弧度转换 |
| 反归一化 | 恰好一次；对照时记录爪钳位前后结果，不能用钳位掩盖量化误差 |
| 执行 | Driver1仍14关节；夹爪独立字段；inactive侧沿用现有capture_scope限制 |
| policy_fps | 5；来源于模型元数据，不根据网络耗时改写成新的训练频率 |

### 5.4 转换分支与精度选择

依次尝试，任一分支转换失败记录原始日志与算子，不无限修改模型结构碰运气：

1. **full非INT8图**：从源FP32全图ONNX编译目标rk3576，优先保持固定batch/shape。`do_quantization=False`不等于全图FP32或全图NPU，报告编译器实际精度和各算子落点。
2. **敏感操作留CPU**：若原始q的归一化、微小std或动作反归一化在低精度下误差超限，保留这些操作为CPU FP32，重新导出明确边界的NPU图，严防重复处理。
3. **split图**：若完整Transformer兼容/速度不理想，将两路视觉骨干放NPU，位置编码、特征投影/Transformer及动作头放CPU FP32（准确切点由实测确定并固化）。共享backbone权重时，可比较两帧顺序执行与固定batch2；在参考计算完全等价后才采用。记录特征张量形状、顺序、layout和传输成本。
4. **INT8后续优化**：仅在前述精度达标且仍需性能提升时，对视觉骨干或经证实安全的算子量化。校准样本来自训练来源且覆盖接近/抓取/搬运/释放、不同颜色/光照；独立验证来源不得进入校准列表。固定seed、样本清单hash、SDK设置。不得默认整图INT8。

每个方案都需对照输出与板端总耗时；split成功不代表比full快。初次部署不更改权重、分辨率、相机数量或启用平滑/temporal ensemble。后续若需模型轻量化，另开带验证的训练任务。

### 5.5 观测缓存与时间语义

- 相机/状态采集独立于推理持续更新，只保存每路最新有效样本及序号；禁止排队积压整个视频。读取时复制一致元数据，避免图像字节与序号不属于同一帧。
- ROS相机在domain0，现有跟随ROS链路是另一职责；不要为了本机NPU改动跨机示教通信协议。首轮可保留JPEG/base64/IPC，测到主要开销后再有依据优化共享内存或RGB通路。
- 当前camera_worker用`recv_monotonic - header_stamp`的运行最小值估计相对传输增量；stamp为0另用60ms估计。**这不是绝对采样时刻，也不能识别一直存在的固定相机延迟。** 当前`image_state_skew_s`为保守年龄和，也不等于硬件同步误差。
- 新指标明确`timestamp_quality = source_verified | relative_estimate | receive_only`，分别保存header原始stamp、接收monotonic、估计采样mono、估计依据。不同机器/epoch的时钟不得直接相减。发现stamp重置/倒退要重置估算并标记不可信。
- 采集、预处理、模型、发送全用同机monotonic计时；估计帧龄单独标识。首次有效动作提交年龄用最旧相关观测计算，并包含等待和执行队列，不能只报rknn_run时间。
- 若无法验证源时间，报告本机“接收至提交”与估计“采样至提交”，绝不把前者冒充后者；用源发布端时间或摄像机可见计时/事件对照额外测固定延迟。
- 当前源反馈200ms/推理处理后1秒等兼容门限不放宽。200ms性能目标与1秒安全拒绝门限是不同概念。

### 5.6 模型制品和向后兼容

建议新建派生模型包，保留源checkpoint、provenance、dataset绑定、environment.return_trajectory、标定、schema和policy_fps，另加`backend_variants`；原模型不变。完整内容需进入manifest.files并计算size/sha256，以既有接收流程原子入库。

元数据最少包含：backend schema版本、source_model_id、源manifest/weights/pre/post/config哈希、target_platform、SDK/runtime兼容要求、转换命令、variant full/split、precision/量化参数、输入输出name/shape/dtype/layout/物理单位、预处理归属、mask版本、校准清单hash、验证报告hash及所有依赖文件。

不要直接把`architecture`改为rknn：当前`training.install_model()`明确要求`pytorch-portable`。保留含源checkpoint的portable包，并增加独立后端字段及兼容检查是默认方案。若接手者选择新包架构，必须同步安装/回滚/传输/旧模型兼容测试并说明迁移理由。

NPU指定后端缺文件/被篡改/target不符/依赖不兼容时，在任何HOME/环境恢复/作业轨迹运动以及创建执行会话之前拒绝；仅保证begin之前拒绝仍可能已移动机械臂，不够。本任务只处理RK3576；换芯片应重新转换和验收，同芯片换板也检查运行库、图像合同与标定。

### 5.7 执行和UI

- 首轮仍关闭`policy_latency_compensation`，保持现有串行“新观测→推理→播放→新观测”，先量化迁移收益。不可同时启用未来动作跳帧掩盖NPU对照。
- 本机入口新增受校验`backend`和`velocity`。兼容默认速度保持旧语义，首次试验显式0.05rad/s；复用FollowJob已有有限数值范围`0.01745329252..0.1745329252`，拒绝NaN/Inf/布尔伪数字/越界；准备轨迹速度和策略速度分别记录，不能更改参数名后仍用硬编码。
- 模型加载/预检→安全HOME反向录制轨迹→升降/头部→正向作业轨迹→到位确认→**重新取观测**→执行。准备阶段推理结果不能带到作业位继续执行。observe_only完全不走HOME、姿态恢复、begin或target.update。
- 当前限速会拉长动作时间，NPU并不能修复这段时间失配。迁移基线完成后，再单变量比较执行2/4/8点与真实重观测间隔，记录被截断点及是否跨过闭爪事件。禁止每次重新规划首点导致无法前进。
- **区分四种频率**：相机到帧率、模型重规划率、目标点发送率、Driver1插补率。即使模型只算200ms，串行执行8点约1.6s后才重观测，完整周期仍约1.8s（还未含限速拉长），不能宣称闭环重规划5Hz。5Hz首先是训练动作时间语义。若验收要求真正每200ms重规划，需在基线之后另做明确的调度阶段，测得计算预算后设计执行进度对齐/有界异步；普通双线程预取旧起点观测或每轮跳未来点不算解决。
- UI显示实际engine/variant/target、加载/准备/推理/执行/停止阶段、分项延迟、帧龄质量与错误原因。终态FAILED/CANCELLED后可重新创建新job；新幂等键/新job，不复活旧会话、不自动运动。重复点击防双重创建。当前restoreRun只恢复model/target/mode/task/confirm，需补齐backend、velocity、fps、ttl、cameras、observe_only、open_ended/duration等全部本次参数，避免“按本次参数重跑”实际换了条件。
- 延续工作台已有布局样式，不开展无关UI重构；模型安装/只推理成功与抓取成功分别显示。

## 6. 可验证验收标准

“必须”项全部通过才能标记功能完成。性能和任务项若未达，保留明确状态，不得自行降低标准。

| ID | 输入/触发 | 预期结果 | 通过条件/证据 |
| --- | --- | --- | --- |
| AC-01 身份/环境 | 探测本机/整机 | 识别rk3576、库/driver/venv状态，无动作 | environment.json含device_id/版本/权限/可导入性；错误身份拒绝部署 |
| AC-02 不变源 | 构建/封存派生制品 | 原数据/模型不修改 | 前后清单hash相同；构建目录独立，无原模型额外写入 |
| AC-03 转换 | 固定模型/固定shape | 生成可加载RKNN或明确失败，不谎报全图NPU | 编译日志、转换参数、算子落点、板端真实初始化结果 |
| AC-04 合同 | 原始真实图像/state | camera/16维/单位/归一化/mask/post一致 | CPU参考、导出和worker完整块一致对照；14维旧模型仍可加载原后端 |
| AC-05 精度 | 独立来源连续验证 | NPU增量误差足够小 | 初筛：活动关节额外误差max≤0.5°、爪钳位前max≤0.02；示教闭/开状态分类无新增翻转，参考阈值0.5附近±0.02样本单独复核；无NaN/Inf。超限不得上实物 |
| AC-06 单臂不变性 | 同图/左状态，改变右侧输入 | 左侧输出不随无关侧改变 | 完整图多级扰动0.001°/0.306°/10°及右爪0..1；量化前mask张量相同，确定性后端输出应完全相同，非确定性需先量化自身噪声且不得随扰动增长 |
| AC-07 后端显式 | 选rknn但缺库/错target/坏hash | 加载失败，无运动，无隐式CPU | 安装和绕过安装直接运行都测；return_safe/restore/作业轨迹/begin/update均0；UI显示真实失败 |
| AC-08 最新观测 | 推理慢于图像采集、时间戳异常 | 不积压旧帧/伪造年龄 | 队列上界、seq前进、质量标志/时钟重置测试；实际只消费最新允许观测 |
| AC-09 性能 | 真相机+常规后台负载 | 板端端到端指标可重复 | 预热50次、至少1000次/3轮，P50/P95/P99/最大/丢弃率；5Hz目标下采样至候选动作就绪P95≤200ms，并在受控执行阶段补真实提交时延；时间不可信则该项未验而不是通过 |
| AC-10 长稳 | 热稳定负载 | 不泄漏/崩溃/积压、记录降频 | ≥30分钟无动作压力测试；0崩溃/context泄漏、无OOM；预热后RSS增长≤50MiB且无持续增长趋势，超限排查而非自动放宽 |
| AC-11 无动作模式 | hardware+observe_only | 仅读真实观测和推理 | begin/restore/return_safe/update=0，sent=0；成功与失败/取消均覆盖 |
| AC-12 取消/故障 | worker卡死、退出、相机断流、爪陈旧、取消 | 停止旧结果下发并回收资源 | FakeDriver时间受控：取消后无新策略目标；现有TTL/停止保证不弱化；真机记录请求到停止时延，不能以cancelling响应代替 |
| AC-13 轨迹/速度 | 本机低速运行 | 同示教轨迹HOME/作业位，速度参数实际生效 | HOME/作业轨迹既有回归通过；0.05与默认兼容分别测；准备后观测seq刷新 |
| AC-14 封存/传输/回滚 | 完整/坏包、旧包、换target | 正确包到板可重载；坏包拒绝；旧模型可运行 | files全量hash核验、重启后实际engine正确、回滚不用重训/改源权重 |
| AC-15 UI重跑 | 失败/取消后再次点击 | 新job、可见错误与后端、无双启动 | API集成+UI验证；旧job保持终态、新id不同 |
| AC-16 实物效果 | 同条件CPU/WSL与NPU对照 | 能说明是否减少延迟和往返 | 对齐视频、目标/反馈轨迹、反向次数/跟踪误差、爪事件，不能只展示平均FPS |
| AC-17 完整任务 | 接近→闭爪→提起→搬运→入正确盒→释放 | 完整成功可重复 | 先完成1次完整，再按冻结场景做10次尝试；建议首轮成功≥8/10且0碰撞/紧急中断，记录所有失败。低于标准任务未验收 |

AC-05容差是进入实物测试的工程初筛，不等于抓取所需的绝对角度精度；AC-09/17是提出的验收目标，接手者不得把未达变为“对硬件不现实所以通过”。确需变更需说明证据、影响并取得用户同意。事故/碰撞立即停止本轮，不能通过继续试验凑够次数。

## 7. 任务分解和依赖

| Task | 工作和主要文件 | 依赖 | 对应AC | 结束证据 |
| --- | --- | --- | --- | --- |
| T00 | 核查Git/身份/任务，冻结源模型和环境快照 | 无 | 01,02 | revision、source-hashes、环境探测 |
| T01 | 定义backend协议、构建元数据、观测时间质量 | T00 | 04,07,08 | schema样例与单元测试 |
| T02 | 构建真实连续fixture与FP32/ONNX基线 | T00 | 02,04,05,06 | fixtures清单/来源/基线报告 |
| T03 | 隔离转换环境、full RKNN编译及板端探针 | T01,T02 | 01,03,05 | 日志/算子/版本/实际加载 |
| T04 | 必要时敏感操作拆分或视觉NPU+CPU余部 | T03失败/性能不达 | 03,04,05 | 精确切点、分图等价、总耗时 |
| T05 | 常驻worker、显式选择、加载校验与错误处理 | T01,T03或T04 | 04,06,07,12 | worker协议/错误测试 |
| T06 | 后端包派生、封存/传输/安装兼容 | T03,T05 | 02,14 | 坏包/旧包/重载/回滚测试 |
| T07 | 本机观测指标、最新帧、取消/低速API/准备后刷新 | T01,T05 | 08,11,12,13 | FakeDriver/无动作集成测试 |
| T08 | UI后端/耗时/速度/终态重跑 | T05,T07 | 07,15 | 前端build/API及交互验证 |
| T09 | 板端真实只推理精度/1000次性能/30分钟压力 | T06,T07 | 05,06,09,10,11 | 三轮指标/trace/内存温度 |
| T10 | 空闲部署、安装，现场授权后同条件低速对照 | T08,T09必须项通过 | 12,13,14,16 | 源码hash、终态、视频与轨迹 |
| T11 | 完整抓取分拣试验、定位残余往返 | T10 | 17 | 完整视频、全部尝试与结论 |
| T12 | 补测试/部署README/交接/Reviewer | 持续；最终T11后 | 全部 | AC逐项状态、命令/证据、限制 |

T01和T02可以由不同AI只读协作；后端worker、API、UI可在协议固定后分文件开发。协调者独占plan/handoff编辑；不要让多个AI同时改follow_sender或同一manifest生成逻辑。未明确需要并行时单AI顺序完成即可。

## 8. 测试数据、指标和报告格式

### 8.1 Fixture与校准

输出到`var/checks/onboard-npu/<run-id>/`，不入Git；每次独立run-id。使用真实完整来源连续序列，记录source_recording_id、exported episode/window、global frame index、原始时间戳和相机seq。禁止把导出窗口拼成没有时间洞的假连续轨迹。

- 精度评估：沿用源模型独立验证划分，尽可能覆盖全部1045验证帧，另分开报告865活动帧；先核实当前evaluation/split文件，数量不符说明原因，不硬凑这些历史数字。
- 连续行为检查：至少一条含接近、闭爪、搬运、释放的完整录制，清楚标明它属于训练来源还是验证来源。用同一输入对照后端误差，不把训练片段拟合结果冒充泛化效果。
- 校准（若需要）：只用训练来源，多阶段均衡抽样；绝不把独立验证fixture复用作INT8校准。
- 保存原始JPEG引用/散列、物理q/爪、参考pre/post参数散列；缓存张量时说明RGB/插值/scale/layout，防止仅比较两个共享错误的实现。
- 测模型前8点及完整16点；分别比较归一化输出、物理输出、爪投影前后。报告max、P95、MAE，不用全16维混合平均掩盖某个关节或爪的失败。

### 8.2 最低trace字段

每条JSONL记录`run_id/job_id/model_id/backend/variant/obs_id`，模型与制品hash、camera_seq、stamp原值、timestamp_quality；观测接收、推理开始/结束、候选动作就绪、首次目标提交/ACK的monotonic时间；各源年龄与来源；decode/resize/normalize/IPC/NPU/CPU/post/queue耗时；完整预测、实际执行点/间隔、目标q与反馈q、爪目标/反馈、丢弃原因、driver状态、错误与取消时刻。只推理的submit/ACK为null，绝不能为生成性能字段而调用begin/update；只推理阶段测候选就绪，实物阶段补真实提交及执行队列时间。

不要为每个NPU内核强制同步制造额外负载；性能工具注明是否同步及计时范围。模型profile和端到端profile分别报告，编译器估算不能替代真板时间。split计时包括NPU与CPU间的特征复制。

### 8.3 往返问题的可复现判读

固定同一观测重复推理≥100次，先测后端自身波动；再用连续真实观测比对WSL FP32与NPU的方向。分别画出：预测首点/完整块、实际发出的点、关节反馈、夹爪目标/反馈、相机帧龄。块边界用竖线标出。

每轴有效反向次数定义：相邻位移符号改变且两段位移均超过`max(0.5°, 3×静止反馈噪声标准差)`；阈值和静止采样证据写报告，不能随结果调整。另报活动关节累计路程、净位移、目标跳变、反馈跟踪误差及接近阶段耗时；关节路程不能直接等同末端碰撞或抓取距离。

判断路径：

- 同一输入输出稳定、NPU误差小、年龄下降后往返减少：支持延迟有贡献，但不证明唯一原因。
- 连续输入下FP32和NPU均预测往返，实际反馈跟得上：优先查模型/输入分布/任务阶段。
- 模型目标单向，发出的目标反复重置：查切窗、块边界、旧结果覆盖与调度。
- 目标合理而反馈滞后或拒绝：查Driver1限速/跟踪/会话，保留原安全阈值。
- 接收至提交很快但图像仍表现落后：查固定相机管线延迟/时间质量，不能以NPU快否认画面旧。

## 9. 命令与工具开发合同

以下区分“现有可执行”与“需要新增”。命令是Bash，在WSL终端运行；PowerShell使用`wsl -d Ubuntu-24.04`进入WSL再执行。不要把JSON字符串拼进shell，使用参数数组或body文件。认证信息沿用项目客户端，不写进文档/报告。

### 9.1 现有可执行的只读检查

```bash
cd /home/ceoifung/work/xr-h1-project/workspace/xr-h1-lerobot
git status --short
git branch --show-current
git rev-parse HEAD
curl --fail --max-time 5 http://127.0.0.1:8092/api/v1/health
```

SSH已信任的H1身份历史以`.17`别名存储；下面是本轮可用方式。地址变化先按health.device_id发现，不盲扫后向不明设备写入：

```bash
ssh -o BatchMode=yes -o ConnectTimeout=5 -o HostKeyAlias=192.168.3.17 \
  wlab@192.168.3.12 \
  'uname -m; cat /proc/device-tree/compatible; cat /sys/module/rknpu/version; python3 -m pip show rknn-toolkit-lite2; free -m'
```

使用Python只读验证源manifest.files，并对**目录内全部文件**生成路径/size/hash清单，包含manifest自身和未登记ONNX；构建前后比较完整inventory，必须检出新增、删除和内容变化。只列未登记路径不能证明文件未被覆盖。原包额外文件标为unlisted，不擅自补写源manifest；后续派生包重新登记。建议最小脚本如下（仅输出报告，不改模型；报告保存在源目录之外）：

```bash
.venv-agent/bin/python - <<'PY'
import json
from pathlib import Path
from xr_lerobot.artifacts import digest, safe_file, validate_manifest
root = Path('var/models/1bd1c39105334e85baceca949ebfa994')
manifest = json.loads((root / 'manifest.json').read_text())
validate_manifest(manifest)
checked = []
for item in manifest['files']:
    path = safe_file(root, item['path'])
    actual = digest(path)
    if path.stat().st_size != item['size'] or actual != item['sha256']:
        raise SystemExit('source artifact mismatch: ' + item['path'])
    checked.append({'path': item['path'], 'size': item['size'], 'sha256': actual})
listed = {item['path'] for item in manifest['files']}
inventory = []
for path in sorted(root.rglob('*')):
    if path.is_symlink():
        raise SystemExit('source inventory rejects symbolic link: ' + str(path))
    if not path.is_file():
        continue
    name = path.relative_to(root).as_posix()
    inventory.append({'path': name, 'size': path.stat().st_size,
                      'sha256': digest(path), 'listed': name in listed})
unlisted = [item for item in inventory
            if item['path'] != 'manifest.json' and not item['listed']]
print(json.dumps({'manifest_sha256': digest(root / 'manifest.json'),
                  'files': checked, 'inventory': inventory,
                  'unlisted': unlisted}, indent=2))
PY
```

把脚本输出分别保存为`source-before.json`和`source-after.json`，比较解析后的`inventory`严格相等（顺序已按路径固定），不相等则AC-02失败并列出新增/删除/修改项。报告不可写进源模型根目录，避免核查本身新增文件；不要只比较manifest_sha256。

旧ONNX导出命令`tools/export_policy_onnx.py <checkpoint> --verify`会向checkpoint写文件，**禁止直接用于原SEALED路径**。先用Python复制checkpoint到本次scratch目录，再导出；或先实现安全的`--output`参数并补测试。

### 9.2 需要开发的CLI（这些工具当前不存在）

建议以下名称和参数作为接手AI应实现的最低接口；若采用不同名称必须同步本节及handoff，不能留下无法运行的示例。所有工具`--help`无硬件副作用、失败返回非零退出码。`--model-dir`统一指含manifest.json的模型包根，工具自行定位checkpoint/policy。

| 工具 | 必要参数/行为 | 结果 |
| --- | --- | --- |
| `tools/probe_npu_environment.py` | `--output`；默认只读，记录当前进程Python及import可见性；真实初始化可另用显式`--smoke-model` | environment.json，不读CAN、不创建执行会话 |
| `tools/build_policy_probe_fixtures.py` | `--model-dir --dataset-dir --split validation --output`；校准另显式选train | fixture目录+来源/拆分/hash清单 |
| `tools/build_policy_rknn.py` | `--model-dir --target rk3576 --precision fp16 --variant full --output`；split/INT8显式参数 | 独立build目录、reference导出、RKNN、metadata、完整日志 |
| `tools/check_policy_backend.py` | `--model-dir --backend-artifact --fixtures --reference torch_fp32 --report` | 完整块精度/阶段误差/无关侧扰动；未达非零 |
| `tools/benchmark_policy_backend.py` | `--model-dir --backend-artifact --backend --input --warmup --iterations --duration-s --report --trace`；input取fixtures或live | 只推理、无运动；支持次数/时长终止，至少指定其一 |
| `tools/package_policy_backend.py` | `--source-model-dir --build-dir --new-model-id --output` | 新派生包；全文件hash/兼容绑定/验证报告；禁止覆盖源/现有模型 |

新增CLI放独立转换/ML环境中运行。平台venv保持轻量，不导入torch/rknn/onnxruntime；新增板端NPU环境建议独立`.venv-npu`，由明确worker解释器配置调用。先探测系统Lite2 wheel来源及兼容性，再固定版本，不使用`pip install --upgrade`批量升级板端。完整split若依赖ORT应锁定其ARM版本，并把CPU子图与依赖记录到元数据。

下面仅是实现上述CLI后的预期操作顺序；`RUN`每轮新建，工具要拒绝覆盖已存在产物：

```bash
MODEL=var/models/1bd1c39105334e85baceca949ebfa994
DATASET=var/datasets/f0ccafbb792b49228ac1b8a9faaf842c
RUN=var/checks/onboard-npu/$(date +%Y%m%d-%H%M%S)
mkdir -p "$RUN"
.venv-npu-convert/bin/python tools/probe_npu_environment.py --output "$RUN/environment-wsl.json"
.venv-lerobot/bin/python tools/build_policy_probe_fixtures.py \
  --model-dir "$MODEL" --dataset-dir "$DATASET" --split validation --output "$RUN/fixtures"
.venv-npu-convert/bin/python tools/build_policy_rknn.py \
  --model-dir "$MODEL" --target rk3576 --precision fp16 --variant full --output "$RUN/build"
```

模型/fixture到板后在板端运行候选后端，参考FP32可以预先在WSL计算，携带输入与输出hash；不能拿RKNN模拟器精度冒充实际板端精度。`check_policy_backend`应支持读取fixture内锁定的FP32参考，板上无需为了参考额外加载大Torch模型。

### 9.3 现有回归命令（按改动选用）

```bash
.venv-agent/bin/python -m pytest \
  tests/test_follow_execution.py tests/test_work_trajectory.py \
  tests/test_capture_scope.py tests/test_policy_latency.py \
  tests/test_training_continuation.py tests/test_platform.py tests/test_receiving.py -q
.venv-agent/bin/python -m pytest tests/test_bridge_isolation.py tests/test_cli_shutdown.py -q
```

ML专用测试必须在实际装有Torch/LeRobot的环境运行，不能接受`importorskip`全跳过：

```bash
.venv-lerobot/bin/python -m pytest \
  tests/test_active_state_processor.py tests/test_act_dropout.py \
  tests/test_act_initial_motion.py tests/test_act_workflow.py -q
```

若该venv没有pytest，先记录事实，再安装项目已锁定的测试版本或使用已验证的只读pytest导入方式；不要把“缺pytest”误报模型失败或直接跳过。最后执行受影响模块以外的完整平台回归；已知预存失败需给出同环境基线证据。

```bash
.venv-agent/bin/python -m pytest tests -q
cd frontend
npm run build
```

### 9.4 需要新增的测试（名称是建议，场景必须覆盖）

| 测试文件 | 必测场景 |
| --- | --- |
| `test_policy_backend_contract.py` | backend枚举、ready真实engine、full16×16、14维旧路径、NaN/Inf/错相机/过大输入、显式rknn失败不回CPU、legacy auto兼容 |
| `test_rknn_packaging.py` | 原包hash不变、目录越界/重复文件/篡改拒绝、RKNN和split余部都列files、target/版本/processorhash不符拒绝、旧安装回滚 |
| `test_local_policy_backend.py` | local低速透传/合法范围/default兼容、observe_only无运动、准备后新seq、取消/worker死亡/无重复执行、terminal重跑新job |
| `test_observation_timing.py` | 最新帧覆盖、seq与图像一致、有界队列、zero/倒退stamp、不同epoch、估计/实测质量区分、旧结果拒绝 |
| 后端集成测试 | 实际fixture+真实NPU，非Mock；完整块误差/爪阈值事件、mask扰动、1000次性能、context释放与30分钟稳定性 |

Mock用于协议和失败路径；没有NPU的CI要明确标记hardware测试未执行，不能以Mock的0ms耗时通过AC-09。

## 10. 板端性能和真实运行步骤

### 10.1 无动作板端验证

1. 核对设备ID、源码版本/改动清单与当前任务；只同步必要源代码，保留config/local、var、密钥和原生驱动。部署前检查磁盘/内存，禁止整目录覆盖。
2. 安装隔离依赖，先用scratch模型初始化RKNN，记录实际SDK/runtime/driver。版本不兼容先退出，不能不告知就覆盖系统librknnrt或升级内核。
3. 在独立验证fixture上运行实际NPU精度检查，保存原始输出和汇总。AC-05/06不通过就停止实物阶段。
4. 模型常驻预热50次；至少1000次真实head+left观测只推理，重复3轮。相机和常规后台服务同时运行；注明预览开/关状态、CPU线程/亲和性、NPU频率/温度/负载，不能关闭必要服务制造不真实成绩。
5. 另跑≥30分钟压力测试，保存RSS/温度/频率/错误率曲线。不执行HOME/作业位/抓取。
6. 将200ms目标拆成观测/预处理/复制/模型/后处理/调度；只推理时终点是候选动作就绪，不是真实Driver1提交。未达明确瓶颈。时间质量不足时先补固定相机延迟测量，不宣布端到端合格。

### 10.2 本机API示例（开发后才支持backend/velocity）

使用现有认证客户端或UI发请求，body保存在文件。示例中的NEW_PACKAGE_ID须替换为已封存安装的派生ID；**不得把运动body当作只推理运行**。

只推理body，不恢复姿态或创建执行会话：

```json
{
  "model_id": "NEW_PACKAGE_ID",
  "backend": "rknn",
  "mode": "hardware",
  "observe_only": true,
  "cameras": ["head", "left"],
  "fps": 5,
  "open_ended": false,
  "duration_s": 30
}
```

现场授权与全部前置项通过后才可使用的运动body：

```json
{
  "model_id": "NEW_PACKAGE_ID",
  "backend": "rknn",
  "mode": "hardware",
  "observe_only": false,
  "confirm": true,
  "velocity": 0.05,
  "cameras": ["head", "left"],
  "fps": 5,
  "ttl_ms": 1000,
  "open_ended": true
}
```

当前有限时local入口将duration上限设为59秒；不要写一个120秒body以为已经生效。首轮可保持旧接口上限做短时链路验证；完整任务若采用open_ended，必须由监视器设置有限总时间与取消（建议策略阶段180秒上限，准备另计，实际在测试前记录）。改成支持显式长duration也是可选方案，需补边界/取消测试，不能无界无人监管运行。

监视器在开始前安装终止处理，记录job_id；达到预算、反馈持续无效、驱动FAULT、现场停止或碰撞即取消并观察执行端。取消失败使用既有执行会话停止接口/现场急停，不反复启动新job。达到时长但没抓取记timeout/失败，不能只按平台SUCCEEDED算成功。

### 10.3 公平效果对照与完整任务

先冻结scene：底盘/升降/头部/相机安装、苹果与盒位置、光照、作业位、速度、模型、策略fps和执行点数。记录变化，拍固定视角场景图。

- 软件同输入对照：WSL FP32、板端ONNX CPU、板端NPU使用同fixture。
- 真实无动作对照：分别测WSL远端、整机CPU、整机NPU，得到网络/板端计算差异。CPU慢到明显不适合闭环时不必为凑对照冒险实物运行。
- 实物对照：只用精度/年龄条件合格的后端；无法安全执行CPU基线时使用已存历史trace并说明不完全同场景，不能冒充严格A/B。
- 第一轮保持0.05rad/s及相同准备轨迹、执行调度。迁移达成后才单变量改变每块执行点数或速度，分别记录。
- 完整成功定义：夹爪闭合时物体在爪内，提起离开支撑面，搬运至对应颜色盒，释放后物体留在盒内。视频必须覆盖全过程，画面遮挡则该次未确认。
- 10次试验记录全部，包括失败/超时/人工干预，不能删失败重算分母。试验前在报告冻结场景和预算；对照片段与模型阶段对齐。

## 11. 部署、回滚与资源清理

已有安装/回滚API只改变模型安装指针，不自动推理或运动。使用前核对当前安装历史；没有previous_model_id时不得假设回滚API一定可用，要保存明确可重新安装的旧ID。

源码部署沿用项目当前`../xr-h1-ros2/tools/xrctl lerobot`流程，接手先读`--help`确认子命令和影响。以下命令在相邻`xr-h1-ros2`根目录执行，显式remote，避免默认all：

```bash
python3 tools/xrctl lerobot status remote
python3 tools/xrctl lerobot diagnose remote
# 以下两条会改变远端状态；任务空闲、已核对目标后才执行。
python3 tools/xrctl lerobot apply remote
# apply已包含安装/重启；只需单独重启时才使用下一条，不必连续重复执行。
python3 tools/xrctl lerobot restart remote
```

`apply remote`会同步并安装/重启collector服务，不是纯文件同步；排除var、.venv*、config/local等。先核对部署工具实际解析的host/root（源自本机`.env.xr-sync`），不得直接将其全部内容打印到报告。新`.venv-npu`因此需要独立按依赖清单安装，不会跟代码自动同步。前端先npm run build，apply不替你构建。

单独`tools/service.py`支持install/start/stop/restart/status，但当前双端维护优先现有流程。重启只在任务空闲并清楚保持影响后进行，不为本任务重启Driver1。`bootstrap-ml`也不会自动配置新增RKNN环境。

回滚顺序：停止当前策略并确认终态/执行端不再更新→选择已保存旧模型和明确旧后端→必要时在空闲窗口恢复本次改动源码/依赖版本→health与只推理确认。不得用git reset回退用户未提交工作；只恢复本任务备份文件或明确的补丁。保存新模型与失败报告供诊断，不删除旧数据“清环境”。

退出/异常应关闭RKNN context、线程、IPC、相机订阅引用；共享服务只减引用，不能关掉其他采集任务的相机。平台关闭和job取消均测试，不能遗留下一轮锁死的进程。模型切换不复用旧obs/动作缓存。

## 12. 失败处理与未决选择

| 现象 | 必须采取的下一步 | 禁止做法 |
| --- | --- | --- |
| RKNN不支持算子/shape | 保存节点/shape/日志，评估精确等价分图或局部改写 | 未验证就删除注意力/位置编码/归一化 |
| 数值超AC-05 | 逐段比较pre/backbone/Transformer/post；敏感操作FP32；必要时弃INT8 | 只看平均MAE或用爪钳位掩盖漂移 |
| NPU很快但端到端慢 | 看JPEG/IPC/状态读取/队列/播放，按占比优化 | 把rknn_run的FPS当闭环FPS |
| full比split慢或相反 | 用同fixture同板负载比较，记录CPU/NPU/复制成本 | 依据TOPS或历史“骨干占95%”猜测 |
| 请求NPU却CPU运行 | 显式失败或auto可见回退，补协议/UI测试 | 静默回退继续实物 |
| 帧龄低仍画面落后 | 验证固定相机管线与时间戳质量 | 把相对估计当绝对采样时钟 |
| 目标往返且反馈跟随 | 连续原始观测离线重跑，查模型与输入分布 | 反复上机或直接归咎样本少 |
| 目标单向但反馈不跟 | 检查限速、拒绝/TTL/跟踪、目标实际下发 | 放宽目标跳变/反馈阈值 |
| 200ms不达 | 明确剩余瓶颈；评估split/量化；必要时另提轻量化或计算硬件方案 | 自行放宽验收、随意降低训练语义频率 |

OPEN-1：full/split最终选择由板端精度+总耗时决定，默认先full。\
OPEN-2：现有2.3.2是否能覆盖当前算子未知，先固定兼容组合，不自动追最新版。\
OPEN-3：绝对相机时间是否可信待确认，达标报告必须标识质量。\
OPEN-4：0.5°/0.02精度初筛及8/10任务目标为本方案提出标准，若现场几何要求更严应收紧并记录；变更需用户认可。\
OPEN-5：时间预算180秒仅建议；完整动作需结合低速示教时长决定，试验前冻结，不在失败后不断延长。

## 13. 报告与交接要求

每次run报告至少包含：Git HEAD与dirty文件清单/补丁hash、双端源码hash、device_id、芯片/SDK/runtime/driver、候选源模型/派生ID/hash、dataset/split/fixturehash、转换分支与命令、输入合同、精度表、P50/P95/P99/最大/丢弃率、30分钟稳定性、取消与故障结果、每次实物视频与轨迹、AC逐项状态。

建议目录：

```text
var/checks/onboard-npu/<run-id>/
  environment-{wsl,h1}.json
  source-hashes.json
  fixtures/manifest.json
  build/{conversion.log,backend.json,...}
  precision/{summary.json,outputs.npz,...}
  benchmark/{summary.json,trace.jsonl,resources.jsonl}
  hardware/<job-id>/{request.json,trace.jsonl,video.mp4,result.json}
  report.md
```

`progress.md`记录可核实开发事实，不标记抓取已解决；`.ai/memory/active.md`更新当前状态与下一步，用户未确认前不写成已解决的journal。新增/改名模块更新code-map。

最终开发交付需给出：改了哪些文件、为什么、执行了哪些命令、通过/失败/未执行的测试、使用哪个派生模型/后端、如何部署/回滚、是否完成完整抓取、失败时具体卡在哪里。任何AC缺证据保留未完成；Reviewer通过只代表实现审核，不替代实物验收。

## 14. 给接手AI的起始指令

> 请先读取本目录handoff.md与plan.md、仓库AGENTS.md及.ai路由，核对Git工作区和设备身份。按T00→T02先建立只读环境、原包散列和同输入参考，再开发RKNN转换与常驻后端。所有新增工具实现--help并按本文留证据；明确区分当前已有能力和新增能力。先完成无动作精度/性能/故障验证，再根据当前用户授权安排受控实物测试。不要只做计划就结束，不要改变模型/分辨率/安全阈值凑结果，不要把SUCCEEDED当抓取成功。遇到无法达到的目标，提交测量证据与具体下一步，不猜测归因。

官方资料：[RKNN Toolkit2与Lite2/Runtime](https://github.com/airockchip/rknn-toolkit2)、[RKNN Model Zoo](https://github.com/airockchip/rknn_model_zoo)。部署时查与选定SDK版本对应的官方文档和算子支持表；本文未验证当前完整ACT的RKNN支持情况。

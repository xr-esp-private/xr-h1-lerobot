# NPU任务开发记录

本文件记录开发/验证事实；不是用户确认问题已解决的记忆journal。状态：T00/T01/T02完成；RKNN转换与板端验证(T03+)未开始。

## 2026-11-06 16:2x — 接手AI — T02 真实连续验证fixture与FP32/ONNX基线

新增`tools/build_policy_probe_fixtures.py`（plan 9.2合同：--help无副作用、拒绝覆盖已存在输出、--split train仅限显式校准）。首版ONNX对照喂食键写成NodeArg对象导致全量重跑一次(修复为k.name)，产物以第二次完整运行为准。

fixture于`var/checks/onboard-npu/20261106-151653/fixtures/`：
- 样本1045、active子集865——与checkpoint evaluation.json/sampling.json完全同口径；
- 交叉核对：重算per-axis MAE与评估最大偏差0.000305°，joint MAE重算5.6108°对5.611°；
- 物化2090张原始PNG(782MB，逐张sha256)+samples.jsonl(全局index/episode/源录制/16维状态/16步标签+pad掩码/阶段粗分)+reference_fp32.npz(归一化+物理FP32，生产load路径含xr_active_state_v1，CUDA)；
- manifest记录weights/config/pre/post散列与数据集manifest散列；
- ONNX基线：64分层样本，物理输出vs FP32 max 0.0291°/mean 0.0049°（作为AC-05既有后端增量对照基线）；
- 阶段粗分(approach_or_open/close_or_transport/release_window)供来源级完整行为挑选，不作成功判据。

AC-02：source-after-t02.json与source-before.json的inventory严格相等——源模型经fixture构建后未变。全程无动作、无部署。

待办：T03转换环境(.venv-npu-convert安装中)与build_policy_rknn.py；板端探针。

## 2026-11-06 17:0x — 接手AI — T03进行中：板侧AC-01、转换工具、ONNX后端正式AC-05/06

- 板侧AC-01完成：probe_npu_environment.py经scp到板/tmp(零部署)用系统python只读运行——rknnlite importable(2.3.2)、numpy1.26.4/PIL10.2.0在位、librknnrt于/usr/lib/aarch64-linux-gnu、driver0.9.8、8核(大核4-7@2.2GHz)、内存可用5056MB。environment-h1.json已取回。
- 新增tools/build_policy_rknn.py(两段式：导出段.venv-lerobot复制checkpoint到build副本再导出——源SEALED零写入；转换段.venv-npu-convert rknn-toolkit2，分支1 full非INT8，target仅rk3576，拒绝覆盖已有输出)。导出段已跑完(policy.onnx在build副本，verify diff 0.000001)。
- 新增tools/check_policy_backend.py(AC-05/06对照：完整块逐关节+爪钳位前+NaN/Inf+0.5分类翻转(±0.02边界样本单独列不计失败)+右侧扰动0.001/0.306/10°与右爪翻转逐位不变)。
- **onnx_cpu后端正式AC-05/06通过**：全量1045 joint增量max 0.0172°(阈0.5°)/爪0.00114(阈0.02)/不变性全部bitwise；active865同max。报告precision/onnx-cpu-{full,active}.json。
- .venv-npu-convert安装波折：本机pip走127.0.0.1:7890本地代理下载torch797MB反复停滞(0KB/s)，改env -u proxy直连阿里镜像~180KB/s进行中。教训：大包下载先查代理路径。

正在进行：torch下载完成后立即执行RKNN转换段；随后板端Lite2真实初始化与AC-05/06板端复验。

## 2026-11-06 18:0x — 接手AI — T03/T04：转换成功、板端真实运行、full-fp16分支结论(精度FAIL/性能256ms)

**环境与转换**：
- .venv-npu-convert就绪(torch2.4.0+cpu 195MB走代理+rknn-toolkit2==2.3.2直连镜像)。兼容组合教训：pip默认拉onnx1.22(rknn-toolkit2用已删除的onnx.mapping)→固定onnx==1.16.2解决。
- build_policy_rknn.py两段续跑改造(同参数+ONNX哈希一致才续)；RKNN为C扩展直接写fd1，Python级redirect无效，改OS级dup2捕获conversion.log(3177行)。
- **转换成功**：policy.rknn 74.3MB，full非INT8图，0错误/0不支持算子/22子图；334条LayerNorm权重默认float16警告；产物跨构建非字节确定(哈希变，内嵌时间戳)，以build.json登记为准。

**板端(全部无动作)**：
- librknnrt路径问题：rknnlite只认/usr/lib/librknnrt.so，板上2.3.2库在aarch64-linux-gnu多架构路径；sudo install复制一份(目标原本不存在，不覆盖任何文件，版本与工具链完全一致2.3.2)。**真实NPU初始化成功**：runtime2.3.2/driver0.9.8/target rk3576/RKNPU f2/static shape——AC-03板侧通过。
- **AC-05首轮FAIL**：joint增量max 40.6°。根因=输入布局：rknnlite要求**NHWC**图像(即使模型NCHW)，喂NCHW被静默按NHWC解析。修复检查器后**降至5.13°**(p95 23.2°/mean 8.4°/爪0.20)——仍超0.5°阈值，FAIL。
- **关键定位**：x86模拟器(同编译IR)误差仅0.03-0.06° → 编译图数值正确，偏差来自**NPU设备fp16执行**(NPU无fp32)。修复前后证据precision-rknn-board{,-v2}.json。
- **AC-09快测**：200次纯推理 p50 245.8ms/p95 256.5ms/p99 263/max 267/0丢弃(fixture回放，非真实观测)。超200ms目标但不灾难。
- 板端benchmark工具修复：子集fixture只含部分PNG，池化改为跳过缺失文件。

**full分支结论(按plan 5.4依次尝试后)**：分支1(full非INT8)精度不达标。下一步=分支3 split(两路视觉骨干NPU+Transformer/头CPU FP32)；分支2(op_target把归一化算子留CPU)因掩码后右臂维度本就精确置零、左臂std量级正常，非首要嫌疑，且5549节点逐算子定位成本高。另缺一项对照：整机CPU上onnxruntime速度未测(需板端装ORT，独立venv)。
证据目录：run/build/{policy.rknn,build.json,conversion.log}、板端/tmp/onboard-npu/*.json(待取回)、WSL模拟器诊断。

## 2026-11-06 18:5x — 接手AI — T04 split分支：等价导出成功、板端组合验证进行中

- 新增tools/export_policy_split.py：SplitBackbone(图像mean/std+eps折入，公式(x-mean)/(std+eps)与vendor逐位一致)+SplitTransformer(复刻ACT.forward无VAE路径，相机顺序=config.image_features即head,left，含state归一化+active mask+反归一化)。CPU上追踪(混合设备常量折叠教训)。
- **等价自检：torch组合vs全模型0.0°(逐位相同，8真实样本)；ONNX子图组合vs torch 0.0000154°**——split在数学上与全模型等价。
- build_policy_rknn.py增--variant split --dataset(两段式含split导出与骨干转换)；backbone.rknn仅23.2MB(full 74.3MB)。
- 板端ORT：python3-venv缺失，改wheel解包PYTHONPATH方式(/tmp/onboard-npu/ort-libs，零系统改动)，ORT 1.19.2可用。
- check_policy_backend.py增split目录制品模式(NPU骨干NHWC+ORT Transformer组合)。
- 首次板端split检查跑完216样本后在报告哈希处崩溃(目录read_bytes，已修为按文件聚合sha256)；重跑stride8约109样本进行中。
- **性能早期信号：组合推理约3-4s/样本**(453%CPU满载4大核)——CPU Transformer是瓶颈；即使精度达标，split当前形态不满足闭环(全图NPU 256ms但5.1°)。精确数字待报告。

## 2026-11-06 19:0x — 接手AI — T04 split板端结论：精度PASS、总时延1.44s、压测进行中

**AC-05/06 板端split组合 PASS**(active stride8=109样本，真实NPU骨干fp16+ORT CPU Transformer FP32)：
- joint增量 max **0.0853°**(阈0.5°) / p95 0.026° / mean 0.009°；
- 爪钳位前 max **0.0035**(阈0.02)；0分类翻转、0非有限；
- 右侧扰动不变性 bitwise identical；
- 证明fp16误差确实集中在Transformer/归一化路径；骨干fp16仅贡献0.085°，远优于ONNX-CPU全图基线也不遑多让(0.017°，同为可接受)。

**性能分解**(board timing.py, 30次均值)：骨干NPU 145ms(双相机) + Transformer CPU(ORT) 1291ms = **合计~1.44s/次**。检查器全程~3-4s/样本含PNG解码与Python开销。
- 对照：全图NPU 256ms但5.1°；torch CPU 5.8s；WSL远程GPU环~0.7-1.5s(且观测会劣化到9-10s)。
- AC-09的200ms目标未达(7倍差距)——按plan不自行放宽，如实报告。可能的后续优化(未做)：Transformer动态INT8量化(CPU 2-3x)、骨干INT8(非瓶颈)、ORT线程调优。

**AC-10进行中**：板端30分钟duration压测(benchmark-split-stress.json+trace)，观察RSS/温度/频率/错误率。RSS初值~2.0GB(预解码池256样本×2图，属设计内一次性分配)。

当前split状态：数值上可上实物的唯一板端方案；速度1.44s意味着串行闭环重观测周期~1.5-1.7s(与WSL远程健康时相当，但消除WiFi劣化变量)。是否进入受控实测由用户决定(AC-09未达标准)。

## 2026-11-06 15:16 — 接手AI — T00 工作区/身份/源模型冻结

按用户指令接手（先无动作验证，后受控实测；SUCCEEDED≠抓取成功）。run目录`var/checks/onboard-npu/20261106-151653/`。

- Git：main@c284e3c，dirty仅.ai两文件+本任务文档（未跟踪），未reset/clean。
- 双端身份：WSL 2c95d073(trainer) health OK；H1 866dd6ca(collector)@192.168.3.12 health OK；无活动任务。
- H1环境（SSH HostKeyAlias=.17受信别名）：WoanTech RK3576 X1 V03、aarch64、rknpu 0.9.8、系统python rknn-toolkit-lite2 2.3.2、内存7922MB可用5080MB、/home/wlab/xr-h1-lerobot存在。
- WSL venv事实：.venv-agent无torch/onnx/onnxruntime/rknn（轻量符合约束）；.venv-lerobot有torch/onnx/onnxruntime无rknn；系统无rknn-toolkit2（转换环境T03需新建）。
- 源模型冻结：19个manifest文件size/hash全匹配；全目录inventory 21文件；unlisted=checkpoint/policy/policy.onnx（为今日验证导出，未动源manifest，按plan标unlisted）。source-before.json已存。
- 本步全部只读，无动作、无部署、无服务重启。AC-01/AC-02基线建立（终态判定还需T06/T02后source-after对比）。

下一步：T02 fixtures+FP32/ONNX基线（无动作、离线）。

## 2026-11-06 16:0x — 接手AI — T01 后端协议/schema定义与单元测试

新增`src/xr_lerobot/policy_backends.py`（平台侧纯stdlib，无torch/onnx/rknn导入）：
- BACKENDS枚举auto/torch/onnx_cpu/rknn；normalize_backend拒绝bool/None/大小写变体；
- validate_backend_variants：变体字段/路径回溯(safe_file语义)/重复名与路径/64位hex/精度枚举全校验；
- resolve_backend：auto保留旧优先(CUDA→torch源checkpoint；纯CPU且清单含policy.onnx→onnxruntime；否则torch兜底并要求如实上报engine)；显式rknn/onnx_cpu必须命中backend_variants同target唯一变体，缺制品或target不符即ValueError——调用方必须任务FAILED，禁止静默回CPU(AC-07逻辑基础)；
- select_variant拒绝多义变体；classify_observation_timing三级source_verified/relative_estimate/receive_only，stamp>0但无跨机校准证据仍判relative_estimate，禁止接收时刻冒充采样时刻(AC-08时间语义基础)。

新增`tests/test_policy_backend_contract.py`：40项全过(.venv-agent，0.04s)。含显式rknn缺变体不回退、target不符拒绝(rk3588)、schema恶意路径/坏hash/重复、auto三级优先与legacy兜底、时间质量降级。

事实核对：`follow_execution_api.py` local-policy-jobs确存`'velocity':.1745`硬编码与duration≤59上限(plan易错点1/10.2节一致)，本任务未改；后端/velocity参数透传留T05/T07接线。

## 2026-11-06 — /root — 开发交接文档准备

用户要求提供给其他AI完整实施与测试指导。已读取现有后端、ONNX导出、状态处理、相机时间估计、动作执行、本机API、模型安装/校验及相关测试，形成plan.md及handoff.md。前一轮只读SSH确认整机RK3576、系统Lite2 2.3.2、rknpu 0.9.8，未初始化候选RKNN、未新增实物动作。

发现并在计划中约束：本机API速度硬编码0.1745；install_model限定pytorch-portable；live worker顶层依赖Torch；相机时间为相对估计；旧导出工具向输入checkpoint写ONNX；模型16维与Driver1十四轴合同必须区分。

验证：源码路径和现有命令按当前仓库核对；新增工具/测试均明确标记为待开发。本文不构成任何AC实现完成的证据。

下一步：完成文档独立审核，再由接手AI执行T00和T02，冻结当前源码/模型及fixture参考；所有运动AC待前置测试及现场授权。

## 2026-11-06 — /root — 文档可执行性核查

核查相对链接、代码块闭合、JSON请求示例、17项AC与13项T编号、源码地图现有文件、测试文件存在性，均通过；8段Bash示例经bash -n语法检查，Python散列示例AST检查通过。实际执行该只读散列示例：源模型19个清单文件size/hash匹配，额外policy.onnx未登记，已写入plan事实与封存要求。

未执行项目功能测试、NPU编译、板端NPU推理或实物动作；这是纯文档交付，不能据此标记功能AC已通过。

## 2026-11-06 — /root + npu_doc_review — 审核与修订

独立Reviewer首次提出P1：只登记未清单ONNX的路径无法发现其被覆盖。已修改第9.1脚本为全目录inventory（含manifest、登记与未登记文件的size/hash），明确前后比较并将报告写到源目录外。实际源核验得到19个清单文件匹配、全inventory21文件；在临时微型fixture实跑文档脚本，未登记文件覆盖、新增和删除均被检出。

定向复审结果：pass，P0/P1/P2均无。最终4份文档链接/JSON/围栏、8段Bash语法及Python示例检查通过；plan为510行。此结论仅是指导文档质量，不代表NPU功能/性能/抓取完成。下一步仍由接手AI执行T00及T02。

## 2026-11-09 — 接手AI — T05/T07接线+板端部署+AC-11 observe-only PASS

- T05: live_policy_worker接入split后端——torch/ml_runtime改惰性导入(无torch环境可跑)；XR_POLICY_BACKEND枚举auto/torch/onnx_cpu/rknn；显式选择缺制品/哈希不符即SystemExit禁止回退；rknn调用期间dup2重定向fd1→fd2(rknnlite C层"I RKNN"横幅直写stdout污染JSON行协议——板端实测发现,修复后协议干净)；输入NHWC(PIL原生HWC)。修dims校验行引用未赋值policy变量的bug。
- T07: local-policy-jobs增backend(枚举校验)与velocity(类型/范围,替换.1745硬编码,默认兼容)参数；follow_sender按后端选解释器(rknn=/usr/bin/python3+PYTHONPATH注入var/onboard-npu/ort-libs不含numpy避免遮蔽系统1.26)。
- 测试: test_local_policy_backend.py(4过,agent venv——本库ValueError全局映射409非400,NaN/Infinity用原始body覆盖) + test_policy_worker_split.py(6过,ML venv——按plan 9.3装入锁定pytest 8.3.5) + 旧回归91过。
- 部署: 板端密钥核验(.17受信别名指纹=keyscan .12一致后装known_hosts)、.env.xr-sync更新host=.12(沿.17→.21先例)、xrctl apply remote成功。板端制品: 完整模型包374MB(平台按manifest校验文件完整性,极简子集不符合同——normalization/continuation/safetensors逐个补齐后改为整包rsync)、backend_split/{backbone.rknn,split_transformer.onnx,backend.json(哈希)}、ort-libs(65MB,无numpy)。WSL源SEALED模型未动。
- **AC-11 observe-only PASS**(job 4dc890a8): SUCCEEDED/execution=False/sent=0；**观测103ms**(WSL远程500-1500ms的对照彻底拉开)/推理1551ms。板端worker独立冒烟亦过(真实观测1502ms,输出合同合规)。
- 待办: 受控低速实测(velocity 0.05+backend rknn+open_ended,需现场安全确认)；AC-12取消/故障路径；T06派生包封装(当前板端注入制品,源未改)。

## 2026-11-09 — 接手AI — 受控实测：split@1.5s与执行流TTL不兼容(明确结论)

用户授权低速实测(velocity 0.05/rknn/observe_only false/confirm)。首次提交被安全护栏正确拒绝(停机后左肘J3垂22.9°>0.35rad拼接阈,拒绝直接回HOME,无运动；右臂8.7°合格)。用户手动抬臂后复测(左0.104/右0.151rad过护栏)。

**job dab85a3c**: HOME→环境恢复→作业位全过，NPU推理正常(policy.log干净)，策略接近阶段~9 chunks(seq至37)后FAILED：`Driver1拒绝 left: stream_ended(stream expired or finishing)`。臂动~1°、爪0.98未闭、反馈有效、自动安全停止、无残留指令。

**根因定性**：执行端运动流TTL=1s；接近初期每chunk动作小(<1s播完)，板端推理1.5s+观测~0.1s——下个chunk未到流已空闲超时被驱动关闭。WSL远程推理0.15s时同节奏可维持。这是plan 5.7预判的"推理时长×执行流合同"失配的实测确认，不是split精度/稳定性问题(AC-05/06/10均已过)。

**结论与下一步**：split@1.5s当前形态无法驱动1s-TTL流式执行(速度0.05小动作场景)。可行路径：①Transformer动态INT8量化(预期2-3x→0.5-0.6s环，低于TTL，需重跑AC-05精度)后复测；②执行调度层改造(plan明确属后续独立阶段，不与本实验混做)。证据var/checks/hardware-rknn-split-20261109/。

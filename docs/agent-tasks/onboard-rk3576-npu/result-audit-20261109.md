# NPU实验结论复核（2026-11-09）

范围：只读源码、已存报告与板端/tmp报告；增加本机离线数值对照。没有部署、修改生产代码/模型、重启服务或发送机械臂动作。

## 结论

现有RKNN full/core产物在已测样本上精度失败，这个事实成立；split在抽样上的后端增量误差较小、但慢，也成立。尚不能据此认定“RK3576硬件数值格式不能运行该Transformer，已经排除工程问题”。需要区分模型在低精度下的敏感性、RKNN编译/融合/算子内核、输入layout与后处理，以及执行流调度。

## 实验数字的实际含义

- `var/checks/onboard-npu/20261106-151653/precision-rknn-board-v2.json`：active/stride4，216帧；左7轴全16预测点的最大额外误差5.128495°，P95为每帧最大误差的分位数3.190072°、mean为每帧最大误差均值1.144644°，不是所有关节平均MAE。爪钳位前最大额外误差0.201750，且有开闭翻转。
- 板端`/tmp/onboard-npu/precision-core-board-v2.json`：active/stride8，107帧；CPU归一化+双NPU图最大额外误差5.141643°、P95 3.282632°、每帧最大误差均值1.150572°。该图仍包含投影、位置编码、编码器/解码器、动作头等，不能直接断言第一个错误是LayerNorm。
- `board-evidence/precision-split-board.json`：active/stride8，107帧；最大额外关节误差0.085309°，P95 0.025715°，爪最大额外误差0.003518。只证明该抽样上后端转换增量较小；不是任务抓取误差0.085°，也不是完整1045帧均已通过。
- `board-evidence/benchmark-split-stress.json`：预解码图片、warmup20、1轮1220次/1800.6秒，p50 1469.95ms、p95 1643.32ms；不是实时采样至动作提交延迟。报告自身`p95_within_target=false`。split“唯一达标”只能限定为抽样精度，不是整体实时/任务验收。
- full benchmark为预解码200次、p50 245.84/p95 256.45ms；core板端benchmark为40次、p50 261.97/p95 272.87ms。不同样本/轮数/预热不能混成完全同口径矩阵。
- 动态INT8的约500ms带问号，仓内未发现其生成脚本和对应精度/性能报告；尚不能复核62.9°的具体输入、样本和统计口径。不能称每一项都是已留证的板端实测。

以上相对路径以`var/checks/onboard-npu/20261106-151653/`为根。

## 可复现的工程问题及证据缺口

1. **Torch加载回归**：`tools/live_policy_worker.py:48`调用`select_device()`、`configure()`，后续调用`place()`，但当前模块未导入这三个名字，只有`_select_device`包装器。直接调用load实际抛`NameError: name 'select_device' is not defined`。它影响Torch参考/回退可运行性，不解释已经得到的板端RKNN5°，二者不可混淆。
2. **精度参数仅为标签**：`tools/build_policy_rknn.py:61`接收precision，实际config/build未使用；`--precision fp32`和fp16都是`build(do_quantization=False)`。这不是已经测试过真正NPU FP32，也不能据此比较两种实际精度。
3. **CPU计时线程配置不一致**：`check_policy_backend.load_backend`的split ORT session未配置SessionOptions；实际worker显式设`XR_ML_THREADS`（默认4）。1470ms不代表同线程/亲和性下已优化的极限。需要同输入、同线程/大核绑定/profile对照。
4. **分图存在大量导出展开节点**：本地split Transformer ONNX有1202个Squeeze、1232个Unsqueeze及2617个Constant。源码通过`list(cam_features)`逐token展开再stack。应查看ORT优化后的实际图及profile，验证是否可改为等价向量化concat，不能在未profile前断言这些节点已造成多少延迟。
5. **INT8测试并非NPU INT8能力结论**：已有`split_transformer_int8.onnx`是37个MatMulInteger、34个DynamicQuantizeLinear、2个ConvInteger的广泛动态量化图，包含状态投影与视觉特征投影。失败不能排除逐通道、权重选择性量化、敏感层保留FP32、其他量化方案。标准checker目录分支只读取`split_transformer.onnx`，旁边放`_int8.onnx`不会自动验证它；必须保存实际加载路径/hash和独立验证脚本。
6. **归一化范围不能靠注释猜**：core导出源码注释提出归一化可能±500，但Reviewer按全部1045 fixture实际算得mask后活动维abs max≤3.342。非活动侧极小std由mask消除。需查逐层张量，不能据此预先给FP16溢出定因。

## 新增离线对照

脚本：`var/checks/audit_npu_precision_20261109.py`；输出：`var/checks/npu-fp16-audit-20261109.json`。

固定当前训练权重、7个验证观测（0、232、256、504、736、936、1040）及同一组FP32骨干特征，只比较Transformer核心：

| 配置 | 7帧中全块左7轴最大额外误差 | 爪最大额外误差 |
| --- | --- | --- |
| CUDA混合FP16核心、FP32后处理 | 0.040476° | 0.0017542 |
| CUDA核心权重/输入half、FP32后处理 | 0.052176° | 0.0016627 |

补充验证相同7帧与相同缓存特征的`split_core.onnx` CPU FP32路径，相对Torch核心最大额外关节误差0.001742°。这填补了原core导出脚本未自检ORT core的证据缺口，支持该ONNX子图在这些输入上的数值一致性；RKNN转换/板端算子及layout仍需继续隔离。

诊断脚本仅在进程内临时注入缺失的load依赖，未修生产代码；half对照将核心硬编码FP32的零latent改成输入dtype，避免人为制造dtype不匹配。没有改变训练权重数值来源或原模型文件。

**局限**：这是7帧CUDA对照，未覆盖完整验证集；GPU与RK3576内核/累加/融合不同，内部操作也未保证每个中间计算均为16位。它不能证明RK3576一定能达到同样精度，但证明“16位模型格式本身必然导致本模型5°误差”缺少依据。要区分GPU累加精度、RKNN算子行为与模型敏感性，继续做板端逐层对照。

### 现有INT8图的独立复核

Reviewer另留可重现脚本`var/checks/audit_int8_precision_20261109.py`与报告`var/checks/npu-int8-audit-20261109.json`。不重新量化，使用当前INT8 ONNX，x86 ORT1.31.1、4线程，FP32 ONNX骨干→现有动态INT8余部，完全相同107帧active/stride8集合。结果：左7轴最大额外误差1.179116°、每帧最大误差P95 0.764306°/mean0.531531°，爪max0.051188，最差fixture1016。图hash和逐帧误差均已保存。

该量化图仍未达到0.5°/0.02门槛，不能部署。但本地1.179°与原声称62.9°差距很大，应先核对板端制品/ORT/ISA/特征layout/输入字节与误差统计。这个复核的骨干是FP32、平台是x86，**不是**ARM+NPU骨干复现，也不证明RK3576上的INT8一定可以达标。

## 建议继续的最小实验顺序

1. 修复并补测load依赖/精度参数元数据真实性；冻结模型、fixture索引、图hash、线程和输入layout，所有候选用同一集合。
2. 保存相同state_norm和两路feature_map，用FP32、GPU低精度、RKNN core分别跑。先隔离骨干误差，确认RKNN tensor属性的name/shape/layout及特征重排，没有根据rank猜NHWC。
3. 用RKNN官方accuracy_analysis的实际板端目标/子图或中间张量对照，找第一个明显偏离节点。分别核查投影、Q/K/V、缩放MatMul、Softmax、LayerNorm/残差、动作头；必要时做算子/融合开关的独立等价图，保留原始日志。
4. 根据定位只将敏感段留CPU FP32，测总耗时。不要一次把整段Transformer宣判无法NPU化，也不要承诺局部拆分一定更快。
5. split CPU余部按1/2/4线程和有效大核亲和性基准，记录优化后的节点profile；等价改写token展开后复测。INT8先补可重现命令和报告，再选择性量化/敏感层豁免，不能依据一次全面动态量化失败否定全部量化。
6. 执行流超时单独查保持续租。当前follow_sender已有约200ms keep_policy_target及推理等待future期间续租逻辑；仅“推理1.5s>TTL1s”不足以解释为什么续租没维持住，需实际目标/ACK时间线及Driver1收到时间。禁止以放宽TTL或缩短推理代替查明保持链路。

官方参考：[ORT量化与精度调试](https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html)、[RKNN逐层精度分析例子](https://github.com/airockchip/rknn-toolkit2/blob/master/rknn-toolkit2/examples/functions/accuracy_analysis/README.md)。接口必须以实际安装SDK版本为准，不直接升级系统库。

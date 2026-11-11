# H1真板同缓存精度复核（2026-11-09）

用户要求直接检查H1已有RKNN。本轮已经真实连接并执行NPU/CPU推理；没有运行机械臂、没有调用执行会话、没有部署候选或重启服务。

## 环境与制品

- H1：device_id `866dd6ca-0ff9-4d0d-9fd8-7837f23b3a96`，当前192.168.3.12；开始时活动任务列表为空。
- RK3576，RKNN Lite/Runtime 2.3.2，rknpu0.9.8；板端ORT1.19.2，CPU会话设4线程。没有安装或覆盖系统依赖。
- **实际使用整机已有**`/tmp/onboard-npu/core/core.rknn`，sha256 `4cf10a0e22be828ca6f56232fd0278defb3c6c8a490474300f459db36648d9be`，与WSL构建制品一致。
- 核心ONNX hash `e86c8e6aa1d4d3088f8045177c34c51ae34388f9dff11406dca5313a83973cda`；原INT8 ONNX hash `da1bfde54783776fced32762681a022670f3f2d5f766b1fd852f7867b9953296`。
- 新诊断文件仅写入整机`/tmp/npu-audit-20261109-acde7661/`和WSL `var/checks/npu-board-audit-20261109/`。原RKNN、源模型、服务配置、驱动均未修改；RKNN context正常release。

## 方法

在WSL以原FP32 ONNX骨干生成固定特征，并保存raw state、归一化且mask后的state、两路FP32特征和CPU参考输出；缓存传到H1后检查sha256。这排除了两台机器各自解码、取不同相机帧及网络时延造成的输入差异。

首组8帧：fixture序号24、232、256、504、736、936、1016、1040。相同缓存分别运行：x86 ORT FP32、ARM ORT FP32、RKNN core。RKNN输入尝试原隐式NHWC、显式NHWC、显式NCHW。CPU统一FP32恢复物理动作，关节rad转deg，爪开度不转度。

实际RKNN tensor属性：state_norm `[1,16]`；两个feature `[1,15,20,512]`、fmt=NHWC，输入存储dtype=FLOAT16。显式NCHW路径由Runtime内部转换，日志保留。三个格式分支的误差指标相同；未保留逐位输出，不能称其输出bitwise相等。

## 结果一：误差在RKNN核心路径上可复现

| 同8帧固定特征 | 左7轴全16点最大额外误差 | 爪最大额外误差 |
| --- | --- | --- |
| H1 CPU FP32 vs WSL CPU FP32 | 0.000020491° | 约0.000001073 |
| H1已有RKNN core vs WSL CPU FP32 | **4.540532°** | **0.203507** |

三种输入format得到相同最大误差指标，未出现一个简单显式转置就恢复精度的情况。固定相同输入时CPU参考一致，而当前RKNN核心明显偏离，支持将问题缩小到RKNN转换/Runtime低精度输入处理/设备算子执行这一段。仍未定位到具体首个偏离算子，不能直接认定为LayerNorm或不可改善的硬件格式极限。

这组结果使用FP32骨干缓存，故也排除了“只是NPU骨干误差累积”作为这次核心偏差的充分解释；它不是全链路抓取精度测试。

## 结果二：原INT8产物在当前H1软件栈不能运行

相同sha256的`split_transformer_int8.onnx`加载到H1 ORT1.19.2直接失败：

```text
NOT_IMPLEMENTED: Could not find an implementation for ConvInteger(10)
node '/encoder_img_feat_input_proj/Conv_quant'
```

因此当前这份产物＋当前运行库并没有有效的板端数值输出，不能用这次结果支持“62.9°”。原实验需补实际模型hash、推理脚本、ORT版本与误差口径，查明是否测过另一份产物。不能把算子未实现归因为神经网络在芯片上数学精度不够。

## 结果三：仅量化10个FFN线性层，可在H1运行但仍未达标

新增临时变体：只量化encoder四层和decoder一层各自linear1/linear2，共10个MatMul，动态per-channel QInt8；注意力、状态投影、视觉特征投影、归一化和动作输出等保留FP32。实际图含10 MatMulInteger、10 DynamicQuantizeLinear，原2个Conv保持FP32，从而避免当前Runtime不支持的ConvInteger。

该变体仅供诊断，未写入部署模型。相对FP32骨干＋FP32 core缓存：

| H1 ARM CPU FFN-only INT8 | 8帧初测 | 107帧active/stride8复测 |
| --- | --- | --- |
| 最大额外关节误差 | 0.363311° | **0.553874°** |
| 每帧最大误差P95 | — | 0.474432° |
| 每帧最大误差均值 | — | 0.271637° |
| 爪最大额外误差 | 0.0138352 | **0.0138450** |
| CPU核心耗时中位数 | 797ms | **819ms** |
| CPU核心耗时P95 | — | 897ms |

107帧最差fixture752。超过0.5°初筛线，不部署；当前速度也远未达到200ms目标。107帧缓存CPU基线与原CUDA参考额外差上界0.016113°，不足以将0.553874°解释成实际≤0.5°。

**局限**：CPU核心计时没有充分预热/重复/负载控制，只是诊断耗时，不是正式benchmark；不包含NPU骨干、真实观测、IPC和执行调度。还未测试真实NPU骨干＋该变体的组合误差、全部1045/865帧、开闭翻转与完整不变性，不能宣称精度验收已通过。

## 复现与证据

WSL仓库根现有诊断脚本（仅var，不入Git）：

- `var/checks/prepare_board_cache_20261109.py`：默认8帧；加`--all107`生成107帧缓存及graph/cache散列。
- `var/checks/run_board_cache_20261109.py`：板端相同缓存的CPU/RKNN和format对照，不导入任何机械臂API。
- `var/checks/build_ffn_probe_20261109.py`：临时FFN-only转换及x86初测，固定选择10个节点。
- `var/checks/run_ffn_board_20261109.py`：板端FFN对照，缓存参数支持cache.npz/cache107.npz。

证据目录`var/checks/npu-board-audit-20261109/`包括`cache-meta.json`、`cache107-meta.json`、`board-results.json`、原始stdout/stderr、`ffn-x86.json`、`ffn-board.json`、`ffn-board107.json`及构建图。板端脚本调用方式为`python3 <诊断目录>/run_board_cache_20261109.py <诊断目录>`及`python3 <诊断目录>/run_ffn_board_20261109.py <诊断目录> cache107.npz`；只对已经核对身份/目录和散列的H1使用，不自动选择安装模型。

独立Reviewer复核为pass-with-notes：缓存、模型散列与107索引一致，量纲正确；局限如上。该结论只验证隔离实验，不代表新模型部署或抓取成功。

## 下一步

1. 当前core.rknn可稳定复现偏差，继续对这份确切图做板端逐层/子图定位，保存中间张量并与ORT core对齐；先查第一个明显偏离点，再选敏感段保FP32，不能只看到最终5°就给整个Transformer定性。
2. 把本轮FFN变体作为可运行但不达标的比较基线；若继续量化优化，针对fixture752等最差样本做逐层消融，保留独立验证，不改阈值凑通过。
3. 完整链路仍需单独解决执行调度/保持续租；本轮没有运动，不能据此宣称stream_ended或抓取问题已解决。

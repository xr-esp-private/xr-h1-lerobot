> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 客户笔记本 CPU 训练确认

Status: done
Owner: Codex
Updated: 2026-10-12

本次确认范围为客户 Ubuntu 笔记本本机 CPU 上的 SmolVLA 样例微调、保存与新进程离线推理。CPU1–CPU4 已通过；整套网页/示教平台迁移、真实任务训练与控制性能另行验收。本轮不修改厂商项目、系统 Python 或 ROS/电机服务，不发送真实动作，不 commit/push。

## 设备与独立环境

- SSH：192.168.3.34，用户 wlab；报告和源码不保存密码。
- Lenovo 83GY / 昭阳悦 Pro15 IRL，Intel i7-13620H，16 逻辑线程，15.35GiB 内存，4GiB swap，Intel UHD，无 NVIDIA；Ubuntu 24.04.3、Python 3.12.3。检查时 home 可用约 379.6GiB。
- 验证目录：`/home/wlab/xr-h1-lerobot-cpu-check`；ML 环境 `.venv`，CPU Torch 2.8.0+cpu / torchvision 0.23.0+cpu，`torch.version.cuda=None`，pip check 通过。
- 厂商原有用户环境仍为 Torch 2.7.1+cu126，路径 `/home/wlab/.local/lib/python3.12/site-packages/torch`，未更改。当前 Windows/WSL GPU 环境和 microduck 未更改。
- 案例源码提交：`5e0d14b4244264187964f39540823d46d4014f72`，LeRobot 0.5.2。
- `lerobot/smolvla_base` revision `5e8d12a6e2975b0e5e5fce7c8caf47c371d257b6`；权重 SHA256 `7cd549ac2351fb069c0ddb3c34ad2d09cfc92b56a15dccdfc2e41467aaca01eb`，训练前检查通过。
- VLM 配置/tokenizer：`HuggingFaceTB/SmolVLM2-500M-Video-Instruct` revision `7b375e1b73b11138ff12fe22c8f2822d8fe03467`；使用已校验本地资产，训练和重载均离线。

## 验收结果

| ID | 输入/触发 | 通过标准 | 实测证据 |
|---|---|---|---|
| CPU1 | 独立 CPU 环境 | CPU Torch、固定源码/权重哈希，厂商环境不变 | 安装日志、pip check、环境快照；结束时复查原用户 Torch 版本和位置 |
| CPU2 | 官方 SmolVLA、人工数据、batch 1 | 实际前向/反向/优化、有限 loss、参数更新 | 5 优化步；action_out_proj.weight 最大变化 0.0004986776；metrics.json / weight-update.json |
| CPU3 | 保存后新进程离线重载 | 图像+状态+文字输出有限 1×4×14，完成反归一化 | reload.json：ok=true、actions_postprocessed=true、device=cpu |
| CPU4 | CPU/GPU 兼容与资源边界 | CPU 无 CUDA 操作；低内存/超时明确终止；GPU 路径保持可用 | 145 平台 pytest；客户笔记本真实子进程故障注入；RTX4060 实际 1 步训练/参数更新/独立重载通过 |

测试输入为合成 48 帧/4 集，按 episode 划分 3 训练/1 留出；1 路 64×64 RGB（模型内部补边缩放到 512×512）、14 维状态/动作、文字指令、chunk_size=4、n_action_steps=4。CPU FP32、4 线程、batch 1，冻结视觉/语言主体，仅训练动作专家（99,880,992 个可训练参数）。

| 测量项 | 结果 |
|---|---|
| 实际优化步数 | 5，分别完成梯度反传和权重更新；不是 5 个 epoch |
| 第 2–5 步平均耗时 | 2.077 秒/步 |
| 训练及独立重载阶段总耗时 | 54.98 秒，包含加载/评估/保存/重载/推理 |
| 训练/重载进程树峰值 RSS | 4.928GiB；系统最低可用内存约 8.88GiB |
| 保存 checkpoint 大小 | 约 1.681GiB |
| 新进程模型加载耗时 | 15.07 秒 |
| 重载后的 CPU 推理 | 1.652 秒/次，返回 4 组 14 维反归一化动作 |

成功运行目录：`var/checks/cpu-1791776017898072583`（客户笔记本验证目录下）。无遗留训练进程。低内存注入仅伪造可用内存读数，不实际耗尽机器内存；真实子进程被 SIGTERM 结束。超时注入真实等待并结束子进程，两者均记录非零退出和错误原因。

## 代码与复现

- `tools/ml_runtime.py`：`XR_ML_DEVICE=auto|cpu|cuda`，auto 优先可用 CUDA，否则 CPU；CPU FP32 与独立线程设置。显式请求不可用 CUDA 会报错。
- `tools/smolvla_worker.py`、`ml_worker.py`、`live_policy_worker.py`：SmolVLA 训练/重载及驻留 worker 支持设备选择，CPU 不执行 CUDA autocast/synchronize/显存统计；驻留 worker 仅完成代码适配，未宣称 CPU 实时控制已验证。
- `tools/check_cpu_training.py`：实际调用训练分发器，校验基础权重、监测进程树内存、低内存/超时终止，并保存训练/重载证据。训练验收后仅提取资源监测函数用于故障测试；训练/推理四个运行文件的本地/远端 SHA256 与验收时一致。
- `config/locks/trainer-cpu-check.txt`：Python 3.12 x86_64 验证依赖；CPU Torch 单独从官方 CPU index 安装。默认 trainer 安装器仍走原 CUDA 依赖，尚未改为客户 CPU 端完整安装流程。ACT 仍走 CUDA worker，本次 CPU 仅验证 SmolVLA。

已安装的客户验证环境可直接复跑（会生成新的样例、checkpoint 和日志，保留本次结果）：

```bash
cd /home/wlab/xr-h1-lerobot-cpu-check
.venv/bin/python tools/check_cpu_training.py --steps 5 --threads 4
```

CPU 依赖安装顺序（从已有固定 vendor 源码的项目根目录执行；权重/配置还须另行准备，本次笔记本已完成）：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.8.0 torchvision==0.23.0
.venv/bin/python -m pip install --no-deps -r config/locks/trainer-cpu-check.txt
.venv/bin/python -m pip check
```

客户验证快照中依赖文件名为 `config/requirements-cpu.txt`（与本机上述 lock 内容一致）；精确已安装快照在客户 `config/cpu-installed.txt`，本地证据 `var/checks/customer-cpu/installed.txt`。

## 证据与适用边界

本地忽略目录保存 `var/acceptance-cpu-training.json`、`var/acceptance-cpu-monitor.json`、`var/acceptance-cpu-gpu-regression.json`；安装/训练日志、metrics/weight-update/reload/source/evaluation 与环境快照在 `var/checks/customer-cpu/`。报告保存训练时源码哈希；资源监测重构后的脚本哈希另见 monitor 报告。数据、模型、环境、凭据不入 Git。

这证明本机 CPU 可以执行给定规模的 SmolVLA 微调及离线推理，不代表完整模型从零训练、真实 H1 技能成功、长时热稳定、多相机视频吞吐或实时跟随达标。笔记本尚缺 FFmpeg 系统组件，TorchCodec 提示缺 libavdevice60；本次图片数据测试成功，PyAV 可用，但真实视频训练仍需补齐依赖并验证。1.65 秒推理耗时不能直接视为现有 TTL/输出年龄约束下的稳定机器人控制；本轮未放宽约束。

下一步是把 CPU 安装/诊断/网页任务入口适配到客户笔记本，配置它作为 trainer 并与 H1 配对；接入 USB-CAN 后完成真实示教标定、action+图像采集，再测真实数据训练和任务效果。本轮没有在该笔记本安装网页服务，没有改 H1 服务或真实执行开关。

## 后续推进（2026-10-12）

用户批准自动CPU/GPU适配后，已完成正式客户平台部署到 `/home/wlab/xr-h1-lerobot`、ACT CPU支持、统一自动安装/诊断/网页/API及模型环境记录，CPU真实HTTP样例训练和推理、GPU回归通过；详见auto-training.md。上文“尚未迁移/ACT仅CUDA”描述首轮可行性验证结束时状态，现已被这一后续实现替代。原cpu-check环境及5步性能证据保留。

> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# CPU / CUDA 自动训练适配

Status: done
Owner: Codex
Updated: 2026-10-12

用户已批准同一套代码在 CUDA 可运行时使用 GPU，否则自动使用 CPU。范围覆盖独立安装器和 xrctl ML 安装入口、诊断/capabilities、ACT 与 SmolVLA 的训练/重载、网页设备/内存展示及模型环境记录；CPU 仍只允许 trainer 角色训练。训练中发生 OOM/数据错误不自动重启或切换设备；真实运动授权与执行时序不变。

| ID | 触发 | 通过标准 | 验证 |
|---|---|---|---|
| AUTO1 | 无 CUDA/驱动初始化失败/显式选设备 | auto 回退 CPU；可运行 CUDA 优先；强制不可用 CUDA 明确失败 | 单测及客户 CPU/现 PC GPU 实测 |
| AUTO2 | 新装 trainer/collector | trainer 选择对应依赖锁；collector 保持 ARM CPU；两个安装入口共用逻辑 | 安装命令测试、dry-run、真实 CPU pip check |
| AUTO3 | 网页/API 训练与模型保存 | CPU 显示可训练、日志实际设备/内存、ACT 和 SmolVLA 参数更新/重载；模型记录实际环境 | API/worker 测试，客户 CPU 样例和 GPU 回归 |
| AUTO4 | 部署上线 | 源码/静态资源哈希一致、原业务和机器人执行状态保持 | HTTP/部署证据；不发送真实运动，不 commit/push |

既有 CPU 样例性能见 cpu-validation.md。本轮沿用 progress.md/handoff.md，证据存放忽略目录 var。

## 实现与验收（2026-10-12）

- AUTO1：`ml_runtime.select_device` 默认 auto，CUDA 可用且小张量初始化/同步成功才使用 GPU；否则训练开始前回退 CPU。显式 cpu 不探测 CUDA；显式 cuda 不可用明确报错。CPU FP32，缺省4线程；GPU保留原2线程/SmolVLA bf16路径。运行中 OOM/数据错误不自动换设备重启。诊断是ML独立子进程，agent不导入Torch；平台启动后台刷新诊断，不阻塞HTTP。
- AUTO2：`tools/install_ml.py` 由独立 setup.py 和原 ROS `xrctl lerobot bootstrap-ml` 共用。trainer auto 优先检查已有 ML runtime，首次安装查询驱动；没有 CUDA 选 `trainer-cpu-ml.txt`（CPU Torch/vision 精确锁、无 NVIDIA/triton依赖），GPU用原 trainer-ml.txt；collector 始终ARM CPU锁。CPU已有环境将继续CPU；以后新增GPU时用 `--device cuda` 安装CUDA环境，再以运行时auto使用。
- AUTO3：ACT/SmolVLA训练、模型重载、SmolVLA离线及驻留worker统一设备选择；API能力依据ready与trainer角色，CPU也可训练。保留单设备任务互斥。网页显示CPU/GPU、CPU线程、批大小（默认1）和日志内存；模型记录实际执行设备，依实际Torch构建选择环境锁。
- AUTO4：原PC/H1独立平台已apply all，87个源码/工具/配置/静态文件哈希一致，HTTP资源一致，原8088正常，两端真实执行仍false。客户笔记本新安装独立项目 `/home/wlab/xr-h1-lerobot`，平台/ML环境分离，user systemd服务已启用；不覆盖原 `/home/wlab/xr-h1-lerobot-cpu-check` 验证记录，不改厂商项目或系统Python。

153项平台pytest与Vue类型检查/生产构建通过；自动安装器在客户笔记本实际选cpu，pip check通过。现PC installer auto dry-run选cuda，实际ACT与SmolVLA各1优化步/权重更新/重载device=cuda通过。客户通过真实HTTP API创建ACT/SmolVLA人工样例、各1步训练及模型封装、SmolVLA独立重载/另一次离线推理全成功，要求XR_ML_DEVICE=auto，未强制cpu。

CPU API训练任务：ACT `34ffcfd496de4e6c99e1b74a5a35ded7`，SmolVLA `f061046a3aee4fa9b0db568a58b58f07`；模型environment正确记录trainer-cpu-ml.txt和cpu；权重分别更新0.0001001805/0.0001000017。GPU回归输出 `var/checks/auto-gpu-1791777154588571238`。证据 `var/acceptance-auto-cpu-training.json`、`acceptance-auto-gpu-training.json`、`acceptance-deployment.json`、客户安装/API日志。客户浏览器实际显示“训练环境已就绪 / CPU训练·4线程”、2个可训练样例和0活动任务，无密码页。

访问地址：客户 `http://192.168.3.34:8092`，现PC `http://localhost:8092`，H1 `http://192.168.5.47:8092`。客户作为新的trainer有独立身份，目前未和H1配对、未连接示教臂；不复制旧PC身份/配对令牌。

## 新装与更新

```bash
# 干净仓库，完整安装；地址替换为本机实际LAN地址
python3.12 tools/setup.py --role trainer --host 192.168.3.34 --device auto
python3.12 tools/service.py install
.venv-agent/bin/python tools/prepare_vla.py

# 已有源码，仅安装/更新ML依赖并诊断
python3.12 tools/install_ml.py --role trainer --device auto
.venv-agent/bin/xr-lerobot diagnose --root "$PWD"

# 有需要时显式选设备，CPU和CUDA仍使用同一份源码
# XR_ML_DEVICE=cpu / cuda 可用于worker；config/local.json的ml_device缺省auto
```

客户CPU环境已安装并已准备固定模型资产，无需重复下载。复验会创建新的人工样例/模型，保留旧数据：在服务所在项目根目录运行 `.venv-agent/bin/python tools/check_auto_training.py --expected-device cpu`；GPU改为cuda。脚本会拒绝已有活动ML任务，超时请求取消，不发送运动。

本轮完成自动CPU/GPU训练通路，不声称真实H1技能成功或CPU实时控制达标；已有cpu-validation.md性能仅对应人工单图像、batch1和冻结主体设置。真实USB协议/卸力/42项标定/专家数据/长时热稳定/视频吞吐等待现场验收；CPU推理时序没有放宽。无commit/push，无真实运动。

客户最终同源部署核验：87个文件SHA256与当前PC/H1一致，HTTP静态资源一致；平台/ML两套pip check均通过，系统用户Torch保持原版本/路径。证据var/acceptance-auto-customer-deployment.json。

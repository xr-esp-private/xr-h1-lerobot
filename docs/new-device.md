# 同一套代码部署到 PC 与新 H1 板子

现场离线安装和版本回滚见 [LeRobot 离线安装与升级](offline-release.md)。下文为源码开发环境。

平台源码、网页、接口、数据与模型格式共用；`config/local.json` 指定角色。trainer 自动选择 CUDA/CPU 训练和离线推理，collector 开启只读采集/接收模型。H1 当前不运行 CUDA 训练，RK3588 推理性能尚未验证。

| 入库内容 | 每台设备重新生成或单独保存 |
| --- | --- |
| src、tools、frontend 源码与 package-lock.json | `.venv-agent`、`.venv-lerobot` |
| config 角色模板、依赖锁、源码提交、VLM 文件哈希；`vendor/xr_arm_reference` 固定核心快照及哈希清单 | config/local.json 与生成的 systemd 单元 |
| docs、tests、pyproject.toml | var 内身份/证书/配对、数据、权重、日志 |

`vendor/lerobot` 是上游依赖检出目录，不入库；安装脚本从 `config/source.json` 获取固定提交，版本不一致即停止。它与被示教适配器直接编译使用的 `vendor/xr_arm_reference` 不同：后者的固定 ROS 无关核心文件和 `source.json` 哈希清单需要随项目入库，否则干净克隆无法构建示教 native adapter。内网案例仓库不可达时，使用 `--source-url <可达镜像URL>`，镜像必须包含同一个提交。官方 SmolVLA 权重另行下载并校验 SHA256。换板需重新配对，不能复制原设备的 var/identity。

## 新板或另一台训练 PC 首次安装

前提：Linux、Python 3.12（含 venv/pip）、Git、FFmpeg、iproute2；源码构建网页还需 Node/npm。训练端为 x86_64，CUDA可用时使用GPU，否则CPU，采集端为 ARM64；新 H1 的原控制工程、Driver1、标定及 8088 控制台须单独部署。此平台不安装原厂栈或标定。

克隆本平台仓库后，在仓库目录执行以下命令：

```bash
# 新 H1 板子
python3.12 tools/setup.py --role collector
python3.12 tools/service.py install
.venv-agent/bin/xr-lerobot diagnose --root "$PWD"

# 训练 PC（Linux 或 WSL，自动选择 CPU/CUDA）
python3.12 tools/setup.py --role trainer --device auto
python3.12 tools/service.py install
.venv-agent/bin/xr-lerobot diagnose --root "$PWD"
.venv-agent/bin/python tools/prepare_vla.py
```

服务安装脚本以当前用户运行，collector 安装系统单元时调用 sudo；不要整体使用 `sudo python tools/service.py`。trainer 使用 systemd 用户单元，WSL 必须启用 systemd。安装路径由脚本所在位置推导，不要求与当前机器的 home 用户名相同。`--dry-run` 可先查看安装命令；已有角色不同时停止，不复用另一角色身份。

网页为 `http://<设备IP>:8092`，本机可用 `http://localhost:8092`，无需 HTTPS 或密码登录。发现使用当前局域网接口及其实际掩码。多网卡可在安装时用 `--interface` 指定发现接口。TCP 8094 可达时，后端支持无 mDNS 的主动发现，首次配对使用网页短时码。PC localhost 访问不等于其他设备入站可达；现有 WSL 防火墙条件见 README。

权重下载默认传输镜像 hf-mirror.com；可设置 `XR_HF_DOWNLOAD_ENDPOINT=https://huggingface.co`。最终来源固定为官方仓库提交，权重和 VLM 文件均进行哈希校验。下载和训练只在 PC 进行；H1 不需要复制 PC 的 CUDA 环境。

## 提交与后续更新

当前 `xr-h1-lerobot` 是 `xr-h1-ros2` 的同级目录；在 ROS 子仓库执行 commit 不会包含本平台。当前目录尚未创建自己的 `.git`，Git 向上解析到 `xr-h1-project` 父仓库。建立独立仓库时应以整个 `xr-h1-lerobot` 为根，再设置自己的 origin；本轮没有 init、commit 或 push。

新平台 `.gitignore` 已排除环境、vendor、运行数据和本机配置。依赖锁中的 editable 路径为项目相对路径。提交前检查 `git status`，不要强制加入 var 或环境；训练出的模型通过模型包传输，不通过 Git。

当前双端继续使用原工程 `tools/xrctl lerobot apply all` 同步源码/静态资源并重启，只同步此独立目录，排除 .git、身份、数据、环境和设备配置。新板首次安装可独立使用上述脚本；之后拉取本平台版本、构建网页并 `python3.12 tools/service.py restart`。

新板首次物理安装尚未现场验证；本机已检查安装命令生成、固定源码版本和角色保护，当前双端源码及网页通过哈希核对。系统包、可用空间和原工程硬件接口仍需在新板验收。

## 连续跟随的软件依赖（2026-10-12）

平台两端同源，但真实CAN单写者仍位于相邻ROS工程。新板真实跟随还需部署对应Driver1及body-gateway版本：GetState contract_version=3、stream_protocol=1、calibration_sha256必须存在，磁盘标定与加载哈希一致。旧驱动会明确拒绝流接口，不高频重发MoveJoints替代。当前仅本地构建新ROS代码；独立平台双端已更新，真实执行缺省关闭。先按follow-execution.md完成现场验收再设置allow_hardware_execution=true；当前策略推理在PC，模型传到H1不等于RK推理已完成。

CPU/GPU自动安装、诊断、网页和训练实测见 [auto-training.md](auto-training.md)。客户x86_64 Ubuntu笔记本已实际独立安装CPU版并跑通HTTP样例训练/推理；H1新板物理首次安装仍未验收。

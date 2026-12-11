# 安装、升级与服务

本项目安装在示教机上，整机保留原厂 ROS 驱动。运行环境为官方 `~/.venvs/h1-lerobot`，对应 torch 2.8、torchvision 0.23、lerobot 0.6.1；用 `source ~/h1_env.sh` 进入。安装器不会新建另一套运行环境，也不会升级这三个官方包。

## 从 Release 一键安装

示教机需要 Linux/systemd、`curl`、`tar`、`g++` 和 sudo 权限。执行者自行确认当前适宜停服和升级，然后执行：

```bash
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash
```

该命令始终安装最新正式版本。`releases/latest` 不包含测试预发行版；需要安装指定版本时，从对应发布页下载该标签的 `install.sh` 并传入同一 `--tag`，确保脚本和安装包版本一致。

默认目录为 `~/xr-h1-lerobot`，网页地址为 `http://<示教机地址>:8092`。安装器会配置并重启用户级 `xr-lerobot` 服务，USB 绑定助手一并安装或更新；按提示输入 sudo 密码，无需额外初始化。用户端不需要 GitHub CLI、Git 或 Node.js。

服务安装会自动将网页用户加入 `dialout`，并为原厂示教 USB（`2e88:4603`）配置持久权限规则：指定网页用户为设备所有者、组为 `dialout`、权限为 `0660`，同时更新当前已插入设备。无需手动 chmod、注销或重启电脑；不打开串口，也不更改左右绑定。安装也会将网页用户加入 `audio`；对 XR-AUD-23FC USB 声卡（`5852:7103`）额外授予指定用户的持久 `0660` 设备权限，并立即更新已插入的对应 ALSA 控制/播放/采集节点，因此已有用户服务无需重新登录也能使用。不会播放或录制声音；其他声卡使用标准 `audio` 组权限，新组成员对旧登录会话仍需重新登录。`--no-service` 会跳过这些系统初始化，之后执行 `tools/service.py install` 时统一配置。

默认优先使用已注册网页服务的运行目录，没有已注册安装时使用 `~/xr-h1-lerobot`。需要明确指定时加 `--dest "$HOME/xr-h1-lerobot-test"`。目标已是本项目安装时原目录升级；普通无关目录会被拒绝，不会覆盖。指定全新目录不会自动迁移另一目录的数据。

只安装、不配置或启动服务时加 `--no-service`。即使指定该选项，安装器也会在修改共享官方环境前停止已有网页服务，成功后保持停止；之后可执行 `python3 tools/service.py install` 统一配置和启动。安装包沿用 `xr-h1-lerobot-trainer.tar.gz` 文件名。

## 下载通道与自动切换

远程安装默认并行下载同一安装包的前64KiB，对 GitHub 直连、`https://ghfast.top/` 和 `https://gh-proxy.org/` 按有效下载速度排序。每条测速最多8秒，显示实测耗时，按最快可用通道下载；测速失败的通道列为最后备用。速度包含连接及首段传输耗时，用于选择起始通道，不代表大文件持续带宽；不支持Range的通道列为备用，不会在测速时完整下载大包。

每次文件请求均有连接、总耗时和低速超时；网络错误、错误页面、缺失文件或SHA256不符时自动尝试下一通道，并把失败通道降为后续文件的备用，减少重复等待。镜像只负责传输文件；版本、安装引擎、安装包和校验清单的可信SHA256摘要从直连GitHub官方API获取，镜像清单自身也须匹配官方摘要。无法取得可信元数据、全部通道失败或解包校验失败时退出，不进入停服与升级。

默认使用最新正式标签，解析后固定标签下载，不在各镜像间重新选择版本。公共镜像可能缓存未同步或暂不可用，安装器不会跳过校验来继续安装。此加速只覆盖GitHub Release下载，不改变pip源或官方环境快照复制速度。

如果最开始的入口脚本也无法直连下载，可执行：

```bash
curl -fsSL --connect-timeout 5 --max-time 30 https://ghfast.top/https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash
```

入口失败时将代理前缀改为 `https://gh-proxy.org/` 再试。入口尚未下载时，脚本里的测速和自动切换还不能运行。

已下载脚本后，可按需限制通道：

```bash
bash install.sh --direct
bash install.sh --github-proxy https://你的下载代理
```

`--direct`只用官方直连；`--github-proxy`使用指定HTTPS代理与直连一起测速，两项互斥。代理采用“代理地址/原GitHub完整URL”的格式。`--local`直接安装本地源码，不测速也不下载Release。

## 从源码安装与开发

本地开发使用 `main`。已克隆源码后：

```bash
source ~/h1_env.sh
cd ~/xr-h1-lerobot
git switch main
python tools/setup.py --device auto
python tools/service.py install
```

源码安装需要 Node.js/npm，`setup.py` 会构建网页；Release 已包含网页，`install.sh` 会跳过这一步。若已有构建好的网页，可用 `bash install.sh --local` 安装当前源码。

安装和显式 `setup/init` 会写入归一化后的本机配置。有线网卡默认 `auto`：优先采用通往整机的有效物理以太网路由，确认 `7447` 端口可达；否则检查同网段物理有线网卡。排除无线、回环和虚拟网卡，没有候选时等待接线，多条候选且无有效路由时提示手动指定。启动及网络变化后自动重新检测，反馈和相机订阅随链路重新建立，不自动恢复动作。仅探测配置的整机地址，不扫描整个网段、不修改网卡地址。

需要固定网卡时使用 `python tools/setup.py --interface <有线网卡> --skip-ui`，恢复自动使用 `--interface auto`；也可在停服后修改 `config/local.json` 的 `ros_direct_interface` 并重启网页。已有安装中明确指定的网卡在升级时保留，不静默改成自动。默认整机为 `10.42.0.2:7447`，本机必须已有同网段IPv4地址（通常 `10.42.0.1`）；自动检测使用该网卡实际地址，`ros_direct_local_ip` 作为多地址选择提示。示教工作站默认启用原厂有线真机执行入口，仍需操作者手动启动；已有配置中显式关闭的值在升级时保留。本机不再校验关节软限位，位置流按原厂关节顺序直接发布，越界由原厂驱动自身保护，见 [配置说明](docs/configuration.md)。

## 服务与日志

### 给维护 AI：现场源码补丁部署到 3.32

这是现场已有安装的少量 Python 文件同步方法。正式版本升级仍使用本文的一键安装流程；依赖变更、删除模块、前端或安装配置变化不能只运行下面的补丁命令。用户明确要求“部署到3.32”即授权本次停服、同步和重启；无需再次询问，自动验证不得发送真机动作。

目标固定为示教 PC `192.168.3.32`，SSH 用户 `xrrobot`，安装根目录 `/home/xrrobot/xr-h1-lerobot`，用户服务 `xr-lerobot`，运行 Python `/home/xrrobot/.venvs/h1-lerobot/bin/python`。不要向整机安装服务，也不要使用相邻 `xr-h1-ros2` 的部署工具。

Windows 上应使用 **WSL Ubuntu-24.04 内的 SSH 密钥**。Windows PowerShell 原生 `ssh` 未必有同一把密钥；若报 `Permission denied (publickey,password)`，先切到 WSL 重试，不要猜密码、输出密钥或更改现场认证。

1. 从 PowerShell 进入 WSL 和仓库，核对用户要求、`git status --short`、本次 diff、相关测试与待部署文件。保留已有未提交改动，不自行 commit/push。

   ```powershell
   wsl -d Ubuntu-24.04
   ```

   后续命令全部在 **WSL Bash** 中执行：

   ```bash
   cd /home/ceoifung/work/xr-h1-project/workspace/xr-h1-lerobot
   ssh -o BatchMode=yes -o ConnectTimeout=8 xrrobot@192.168.3.32 'hostname; systemctl --user is-active xr-lerobot; curl -fsS http://127.0.0.1:8092/api/v1/health'
   .venv-agent/bin/python -m pytest tests/test_leader_homing.py tests/test_leader_gravity.py tests/test_handheld_capture.py tests/test_wired_teleop.py -q
   ```

2. 使用 [tools/deploy_patch.py](tools/deploy_patch.py) 显式列出本次修改的所有 `src/xr_lerobot/` 下 Python 文件（脚本强制限定此范围）。下面是本次“重新调姿”补丁的完整清单；其他任务必须按实际 diff 调整，不能遗漏依赖文件或照搬清单。

   ```bash
   python3 tools/deploy_patch.py --host xrrobot@192.168.3.32 \
     src/xr_lerobot/follow_execution.py \
     src/xr_lerobot/handheld_capture.py \
     src/xr_lerobot/leader/capture_hold.py \
     src/xr_lerobot/leader/homing.py \
     src/xr_lerobot/leader/reader.py \
     src/xr_lerobot/leader/transport.py
   ```

   脚本先将 CRLF 转为 LF 并检查语法，通过 SSH 的标准输入传输内容；远端备份原文件至 `~/xr-h1-lerobot/var/upgrades/patch-<时间>/original.tgz`，然后停服务、写入指定文件、用官方解释器执行 `py_compile`、启动服务，最多等待约30轮健康检查，再核验所有文件的 SHA256。不会同步 `local.json`、数据、标定、密钥或测试文件，不会触发回零、补偿或整机动作。

   成功输出含 `ok: true`、备份路径、逐文件 SHA256、健康接口结果；本地日志保存在 `var/checks/deploy-patch/`。写入后编译、启动、健康或校验失败会恢复原文件并重新启动旧服务。若脚本/SSH中断，或回滚自身失败，必须人工确认文件和服务状态，不能宣称部署成功。

3. 部署后只读复核服务及 HTTP，不用自动点击“重新调姿”验收：

   ```bash
   ssh -o BatchMode=yes xrrobot@192.168.3.32 'systemctl --user is-active xr-lerobot; curl -fsS http://127.0.0.1:8092/api/v1/health'
   ```

   若失败，查看 `journalctl --user -u xr-lerobot -n 100 --no-pager`。人工回滚时，在远端安装根目录停服，使用本次日志中的**实际备份路径**解包，重启并重新检查健康：

   ```bash
   cd ~/xr-h1-lerobot
   systemctl --user stop xr-lerobot
   tar -xzf var/upgrades/patch-实际时间/original.tgz -C .
   systemctl --user start xr-lerobot
   curl -fsS http://127.0.0.1:8092/api/v1/health
   ```

4. 回复用户实际部署结果、测试失败/跳过情况和备份路径；`.ai/memory/active.md` 记录为 `awaiting-confirmation`。编译和健康通过只证明软件部署完成，是否不再下坠、是否追齐需操作者现场确认。

在安装目录中管理服务：

```bash
python3 tools/service.py status
python3 tools/service.py start
python3 tools/service.py stop
python3 tools/service.py restart
journalctl --user -u xr-lerobot
```

`install` 会同时更新系统 USB 助手和网页服务；`start/stop/restart/status` 只管理网页用户服务。网页始终以普通用户运行，保留 `NoNewPrivileges=true`。

服务重启会结束当前任务，用户自行选择执行时机。重启后需手动只查询连接左右 USB，不自动恢复示教或机械臂运动。首次或换口后，在工作台顶部完成 [左右 USB 绑定](docs/leader-serial-mapping.md)。

## 原目录自动升级与回滚

以后升级继续执行同一个latest安装命令，不需要每次换目录，也不需要手动复制数据。安装器不进行任务拦截或人工承托确认，直接停服；用户自行负责执行时机。流程为：

1. 解析最新正式标签，固定版本下载脚本引擎及安装包，核对SHA256并安全解压；失败时尚未停服。
2. 校验目录和备份空间，停止现有用户服务并确认退出；不查询或拒绝活动调姿、录制、训练任务。
3. 保存官方虚拟环境快照，将旧安装树移入备份。完整复制原 `var/`，包括身份、SQLite及WAL、数据集、模型、日志、标定、按键与姿态记录。
4. 在原路径部署新源码；保留 `config/local.json` 的原内容和自定义配置，发行配置随新版更新。旧运行源码不叠加到新源码中，避免保留已删除模块。
5. 在原路径更新依赖和editable指向、编译协议库；核验官方torch/torchvision/lerobot版本未改变。更新USB助手和服务，检查新版本、提交号、设备身份和源码路径。
6. 若安装、启动或健康检查失败，停止新服务，恢复旧目录、完整官方环境、系统USB助手、串口及声卡权限规则/本次新增的组成员资格和用户服务配置；同一设备的即时权限也恢复，已拔插替换的节点不套用旧权限；仅在升级前服务正在运行时启动旧服务。失败的新目录和环境保留供排查。

旧安装备份位于安装目录父级 `.xr-h1-backups/<目录名>/<事务ID>/`，官方环境快照位于环境父级 `.xr-h1-env-backups/<事务ID>/`，系统助手快照位于root管理的 `/var/lib/xr-leader-usb-backups/<事务ID>/`。`result.json`记录结果和备份位置。备份不会自动删除；确认新版运行和数据正常后再按需清理。

完整快照可能占用较大空间；支持时使用写时复制，否则复制文件。空间不足会在停服前拒绝。`var`外链、绝对符号链接或外部挂载不能保证隔离回滚时也会提前拒绝；指向 `var`内部的相对缓存链接可保留。

如果回滚本身失败，安装器会报告具体错误和备份位置，并保持服务停止，不能把这种情况当作已恢复。安装器只能处理正常进程中的失败与中断，不能保证断电或强制SIGKILL后的自动恢复。

需要跨机器或外部数据目录迁移时，仍应停服务后备份完整配置和数据，并在新目录核对引用关系，不能只复制运行中的SQLite主文件。服务重启后不会自动恢复机械臂运动或训练任务。

## 安装包核验

Release提供安装包、`install.sh`、事务引擎 `install_release.py` 和 `SHA256SUMS`。将四个文件放到同一目录后可执行 `sha256sum -c SHA256SUMS`。安装根目录中的 `release.json` 记录版本标签和源代码提交。包内容和发版检查见 [发布说明](docs/releases.md)。

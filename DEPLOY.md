# 安装、升级与服务

本项目安装在示教机上，整机保留原厂 ROS 驱动。运行环境为官方 `~/.venvs/h1-lerobot`，对应 torch 2.8、torchvision 0.23、lerobot 0.6.1；用 `source ~/h1_env.sh` 进入。安装器不会新建另一套运行环境，也不会升级这三个官方包。

## 从 Release 一键安装

示教机需要 Linux/systemd、`curl`、`tar`、`g++` 和 sudo 权限。执行者自行确认当前适宜停服和升级，然后执行：

```bash
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash
```

该命令始终安装最新正式版本。`releases/latest` 不包含测试预发行版；需要安装指定版本时，从对应发布页下载该标签的 `install.sh` 并传入同一 `--tag`，确保脚本和安装包版本一致。

默认目录为 `~/xr-h1-lerobot`，网页地址为 `http://<示教机地址>:8092`。安装器会配置并重启用户级 `xr-lerobot` 服务，USB 绑定助手一并安装或更新；按提示输入 sudo 密码，无需额外初始化。用户端不需要 GitHub CLI、Git 或 Node.js。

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

安装和显式 `setup/init` 会写入归一化后的本机配置。默认有线网卡为 `enp2s0`；如果不同，使用 `python tools/setup.py --interface <有线网卡> --skip-ui` 设置。默认示教机有线地址为 `10.42.0.1`，原厂整机为 `10.42.0.2:7447`。坐标绑定、14 轴限位和实体执行开关需要现场核对，见 [配置说明](docs/configuration.md)。

## 服务与日志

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
6. 若安装、启动或健康检查失败，停止新服务，恢复旧目录、完整官方环境、系统USB助手和用户服务配置；仅在升级前服务正在运行时启动旧服务。失败的新目录和环境保留供排查。

旧安装备份位于安装目录父级 `.xr-h1-backups/<目录名>/<事务ID>/`，官方环境快照位于环境父级 `.xr-h1-env-backups/<事务ID>/`，系统助手快照位于root管理的 `/var/lib/xr-leader-usb-backups/<事务ID>/`。`result.json`记录结果和备份位置。备份不会自动删除；确认新版运行和数据正常后再按需清理。

完整快照可能占用较大空间；支持时使用写时复制，否则复制文件。空间不足会在停服前拒绝。`var`外链、绝对符号链接或外部挂载不能保证隔离回滚时也会提前拒绝；指向 `var`内部的相对缓存链接可保留。

如果回滚本身失败，安装器会报告具体错误和备份位置，并保持服务停止，不能把这种情况当作已恢复。安装器只能处理正常进程中的失败与中断，不能保证断电或强制SIGKILL后的自动恢复。

需要跨机器或外部数据目录迁移时，仍应停服务后备份完整配置和数据，并在新目录核对引用关系，不能只复制运行中的SQLite主文件。服务重启后不会自动恢复机械臂运动或训练任务。

## 安装包核验

Release提供安装包、`install.sh`、事务引擎 `install_release.py` 和 `SHA256SUMS`。将四个文件放到同一目录后可执行 `sha256sum -c SHA256SUMS`。安装根目录中的 `release.json` 记录版本标签和源代码提交。包内容和发版检查见 [发布说明](docs/releases.md)。

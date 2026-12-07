# 安装、升级与服务

本项目安装在示教机上，整机保留原厂 ROS 驱动。运行环境为官方 `~/.venvs/h1-lerobot`，对应 torch 2.8、torchvision 0.23、lerobot 0.6.1；用 `source ~/h1_env.sh` 进入。安装器不会新建另一套运行环境，也不会升级这三个官方包。

## 从 Release 一键安装

示教机需要 Linux/systemd、`curl`、`tar`、`g++` 和 sudo 权限。结束活动任务并承托双臂后执行：

```bash
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/download/v0.2.0-test.20261207.1/install.sh | bash -s -- --tag v0.2.0-test.20261207.1
```

这是当前可用的测试预发行版。`releases/latest` 只指向正式发布，目前没有正式版可供该入口下载。以后选择其他版本时，应同时替换下载 URL 和 `--tag`，确保脚本与安装包来自同一 Release。

默认目录为 `~/xr-h1-lerobot`，网页地址为 `http://<示教机地址>:8092`。安装器会配置并重启用户级 `xr-lerobot` 服务，USB 绑定助手一并安装或更新；按提示输入 sudo 密码，无需额外初始化。用户端不需要 GitHub CLI、Git 或 Node.js。

安装到独立目录时，在命令末尾加 `--dest "$HOME/xr-h1-lerobot-test"`。目标目录必须不存在；安装器不会覆盖已有目录，也不会自动迁移旧数据。

只安装、不配置任何服务时加 `--no-service`，之后在安装目录执行 `python3 tools/service.py install` 可统一配置网页和 USB 助手。安装包沿用 `xr-h1-lerobot-trainer.tar.gz` 文件名以兼容下载地址。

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

服务重启前结束活动任务并承托双臂。重启后需手动只查询连接左右 USB，不自动恢复示教或机械臂运动。首次或换口后，在工作台顶部完成 [左右 USB 绑定](docs/leader-serial-mapping.md)。

## 升级、迁移与回退

1. 结束录制、训练与执行，承托双臂，停止原网页服务。
2. 保留原安装目录，备份其中的 `config/local.json` 和完整 `var/`。数据库可能使用 WAL，不要在服务运行时单独复制 `platform.sqlite3`。
3. 将新 Release 解压到独立目录，复制需要沿用的 `config/local.json` 和完整 `var/`，保留文件权限及数据/模型引用关系。
4. 在新目录执行 `bash install.sh --local`，安装当前代码、更新系统助手并切换用户服务。
5. 核对网页版本、数据、模型、标定、姿态与有线反馈，再由操作者手动连接 USB 和验证流程。旧目录保留至验证通过。

若需回退，停止新服务后，在保留的旧目录执行该版本的服务安装命令，切回原运行目录。用户服务定义的 `WorkingDirectory` 决定实际使用哪个目录，可用 `systemctl --user cat xr-lerobot` 核对。系统 USB 助手会随对应版本的标准服务安装同步更新。

旧配置在 `setup/init` 时迁移为单机配置，保留标定、姿态和限位；旧整机采集端配置会关闭实体执行。迁移不会把旧双机网络流程重新启用。

## 安装包核验

Release 同时提供安装包、`install.sh` 和 `SHA256SUMS`。将三个文件放到同一目录后可执行 `sha256sum -c SHA256SUMS`。安装根目录中的 `release.json` 记录版本标签和源代码提交。包内容和发版检查见 [发布说明](docs/releases.md)。

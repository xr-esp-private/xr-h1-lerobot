# LeRobot 离线安装与升级

适用于 Ubuntu 24.04 和启用 systemd 的 Ubuntu 24.04 WSL。训练与示教 PC 使用 `amd64-trainer`，H1 使用 `arm64-collector`。目标设备需要 Python 3.12、系统 pip、OpenSSL、systemd和 iproute2。训练端的安装包包含 FFmpeg，整机沿用系统 FFmpeg。使用 ROS2 的设备预装 Jazzy 与 CycloneDDS。H1 还需要现有 Driver1、身体网关、控制台和已加载的标定。

## 构建与分发

在发布机使用 Python 3.12、Node/npm 和 C++ 编译器，从已审核的源码版本构建。准备 Ed25519 发布密钥，私钥留在发布机，提前通过可信渠道分发公钥。

```sh
python3 tools/release/build_release.py --version 0.1.1 --arch amd64 --arch arm64 \
  --signing-key /secure/release-ed25519.pem --output /srv/xr-releases/0.1.1
```

发布文件包括 `xr-install`、它的独立签名、两个签名归档和 SHA256 文件。运行安装器前用可信公钥验签。签名覆盖清单，清单覆盖包内每个文件。安装端使用独立分发的公钥检查签名，并逐项校验后从本地 wheel 安装，现场无需连接依赖仓库。构建 ID 根据签名清单生成，包含当前实际构建文件和 Git 基线。

需要机器学习时，在发布机加 `--addon cpu`、`--addon cuda` 或 `--addon collector-ml`。也可用 `--addons-only` 单独补发。选装包须与基础包的版本、架构和源码基线一致。安装器探测既有 ML 环境与候选运行时的兼容性。已有可用环境可以沿用，探测失败时提供相应的选装包。模型权重单独分发。

## 本机使用

```sh
openssl pkeyutl -verify -pubin -rawin -inkey release-public.pem -in xr-install -sigfile xr-install.sig
./xr-install check xr-lerobot-0.1.1-amd64-trainer.tar.gz --trust-key release-public.pem
./xr-install install xr-lerobot-0.1.1-amd64-trainer.tar.gz --role trainer --trust-key release-public.pem
./xr-install status
./xr-install rollback
```

升级使用 `upgrade` 与新包，选装用 `--addon <归档>`。多网卡新装可用 `--interface`。新装 H1 如需使用规划回 HOME，提供 `--guard-home-ros-setup <外部 ROS 工作空间的 setup.bash>`。安装器以设备的运行用户执行。H1 通过现有 sudo 权限安装和切换 LeRobot systemd 系统单元，训练端使用用户单元。

默认根目录为 `~/.local/share/xr-lerobot`。程序在 `versions/` 下按版本并存，`current` 指向当前运行内容。首次安装在独立持久目录生成设备身份。旧站点使用 `--adopt-root <旧服务 WorkingDirectory>` 接管，原 `config/local.json`、`var` 及已验证的 ML 环境留在原位。旧站点的 ROS2 worker 若指向该站点旧代码目录，会切换到包内副本。

### 接管已有服务

先执行 `check`。安排首次接管的维护窗口，确认采集、训练、示教保持及整机任务均已结束，由现场维护人员停止旧 LeRobot 服务。旧版本尚无阻止新任务进入的安装互锁，安装器只接管已停止的旧服务。随后运行 `upgrade <包> --role <角色> --adopt-root <目录> --trust-key <公钥>`。Driver1 和身体网关继续运行。首次接管保留原服务定义以供回滚。

安装后的版本支持切换互锁。切换时先阻止新写请求，再核对任务、跟随、保持和整机状态。忙碌退出码为 `3`。切换只重启 LeRobot，并校验 HTTP 和原证书 HTTPS 两端的设备身份、运行构建 ID 及网页资源。失败时恢复上一版。安装中断后重跑原命令即可核对并恢复切换记录。此发布线的数据库变更必须兼容程序回退。

## H1 原生 ROS 2

同一个安装器通过 `--component ros2` 管理原厂 H1 Ubuntu 24.04 ARM64 的 Jazzy 原生包。包包含运行时和 `8088` 控制台，安装时使用设备专属的 `--device-config`。预检和状态查询可独立执行。原生驱动的安装、升级和回滚需要管理员权限与现场支撑确认。现场隔离首装和回滚步骤见同工作区 `xr-h1-ros2/packaging/tar-release.md`。

## 内网批量更新

维护机准备受控台账。每条记录包含 `device_id`、`role`、`user`、`fingerprint` 和备用 `address`。DHCP 变更过的设备可指定已验证的 `host_key_alias`。接管可以另填 `adopt_root`，选装可以另填本机的 `addon` 归档路径。台账放在维护机的持久目录。

```sh
./xr-install fleet --inventory ./devices.json --trust-key ./release-public.pem \
  --discovery-url http://127.0.0.1:8092 \
  --amd64 ./xr-lerobot-0.1.1-amd64-trainer.tar.gz \
  --arm64 ./xr-lerobot-0.1.1-arm64-collector.tar.gz
```

设备发现只提供地址。台账绑定设备 ID、TLS 指纹和已有 SSH 主机密钥。更新由管理员发起，逐台验包、切换并报告版本。首次试点使用示教 PC 和整机，验收网页、设备发现、配对与 ROS2 只读探针后，再更新训练服务器与 WSL。验收只做读取与诊断。

# XR H1 示教与训练

在一台示教机上完成双臂示教、录制、数据整理、训练和模型运行。浏览器访问示教机网页，示教臂通过 USB 连接，H1 整机通过有线 ROS 通信。

整机只需运行原厂驱动，无需安装本项目。平台使用官方 H1 Python 环境，不新建运行环境，也不升级官方的 `torch`、`torchvision`、`lerobot`。

## 发布版本

查看 [最新正式版本](https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest) 或 [全部版本](https://github.com/xr-esp-private/xr-h1-lerobot/releases)。下面的安装入口始终下载最新正式版，无需随版本修改命令。

测试预发行版不进入默认安装入口，需要通过对应发布页指定标签安装。

## 一键安装

示教机需先完成[官方 H1 环境安装](docs/official-h1-environment.md)：`~/.venvs/h1-lerobot`，对应 torch 2.8、torchvision 0.23、lerobot 0.6.1；并具备 Linux、systemd、`curl`、`tar`、`g++` 和本机 sudo 权限。官方环境的网线共享、一键部署、遥操、数采、训练和 rollout 都在该文档。

安装和后续升级都执行同一条命令：

```bash
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash
```

脚本启动后会并行实测 GitHub 直连、GHFast 和 GH-Proxy 的安装包前64KiB下载速度，优先使用最快通道；下载失败或 SHA256 校验失败时自动切换。若入口脚本本身直连下载困难，可使用国内加速入口，仍指向最新正式版：

```bash
curl -fsSL --connect-timeout 5 --max-time 30 https://ghfast.top/https://github.com/xr-esp-private/xr-h1-lerobot/releases/latest/download/install.sh | bash
```

入口下载失败时可把上述 `https://ghfast.top/` 换为 `https://gh-proxy.org/`。测速需先取得入口脚本；版本和可信摘要仍直接查询 GitHub 官方 API。详见 [下载通道](DEPLOY.md#下载通道与自动切换)。

默认安装到 `~/xr-h1-lerobot`，配置用户服务并启动网页：`http://<示教机地址>:8092`。用户无需安装 Git、Node.js 或 GitHub CLI。安装时按提示输入本机 sudo 密码，左右 USB 绑定助手会随服务一并配置。

| 选项 | 用途 |
| --- | --- |
| `--dest "$HOME/xr-h1-lerobot-test"` | 指定安装目录；已有本项目安装时原目录升级 |
| `--no-service` | 安装后不配置或启动服务；更新共享环境前仍会停止已有网页服务 |
| `--tag <标签>` | 选择下载的 Release 版本 |
| `--local` | 安装脚本所在的已有源码，不重新下载 |
| `--direct` | 只用 GitHub 直连，不访问公共镜像 |
| `--github-proxy https://镜像地址` | 自定义 HTTPS 下载代理，与直连一起测速，替代默认公共镜像 |

同一条命令既用于首次安装，也用于原目录升级。未指定目录时优先沿用已注册服务的运行目录，否则使用默认目录。安装器直接停止已有网页服务，不检查活动任务或增加承托确认，由执行者自行选择适宜时机。

升级保留完整 `var/`、本机配置和自定义配置，先保存旧代码与官方环境快照，再切换新版；安装或健康检查失败时回滚。完整快照需要额外磁盘空间，支持时使用写时复制，备份不会自动删除。具体路径和行为见 [安装与升级](DEPLOY.md)。指定新目录不会自动迁移其他目录的数据。

## 使用流程

1. **连接整机**：核对有线网卡与原厂 ROS，默认示教机为 `10.42.0.1`，整机为 `10.42.0.2:7447`；原厂位置接口、控制权与双臂反馈必须就绪。
2. **绑定示教臂**：首次使用或换 USB 插口后，在工作台最顶部按提示“拔掉两侧 → 只插左臂 → 再插右臂”，无需填写串口号；完成后分别只查询连接。
3. **设置采集**：核对手柄按键和夹爪，进入跟随调姿并保存作业姿态，或选择已保存姿态。
4. **录制片段**：通过手柄开始、结束和保存；调姿和返回起点不录入训练片段。
5. **整理与训练**：在数据中心管理片段并导出 LeRobot 数据集，在本机选择 ACT 或 SmolVLA 训练，随后从模型页检查和运行。

USB 插口用于通信和左右连接选择。已保存姿态与标定按物理左右臂复用，换口并正确绑定后不需要因此重做标定。网页连接和服务重启不会自动开始机械臂运动。

按键映射支持为前进、后退和原地左右转分别选择手柄侧及按键，长按持续发布、松键发零速，默认不绑定运动键。单条切换使用一个指定按键交替选择左右示教臂，释放另一侧同名按键。频率、速度和使用条件见 [按键映射与底盘移动](docs/handheld-capture-guide.md#按键映射与底盘移动)。

## 文档

| 需要做什么 | 文档 |
| --- | --- |
| 先装官方 H1 环境，并用 CLI 遥操、数采、训练、rollout | [官方 H1 环境](docs/official-h1-environment.md) |
| 安装、升级、管理服务、保留旧数据 | [DEPLOY.md](DEPLOY.md) |
| 示教、调姿、录制与返回起点 | [示教采集](docs/handheld-capture-guide.md) |
| 网页左右 USB 绑定与排查 | [USB 绑定](docs/leader-serial-mapping.md) |
| 数据导出、训练与模型运行 | [训练流程](docs/training.md) |
| 配置有线网络、训练设备和执行权限 | [配置说明](docs/configuration.md) |
| 看模块边界和运行进程 | [架构](docs/architecture.md) |
| 串口、网络、姿态保存常见问题 | [排查指南](docs/troubleshooting.md) |
| GitHub Actions、发版与包内容 | [发布说明](docs/releases.md) |
| 维护跟随限幅与时序 | [有线跟随合同](docs/wired-follow-timing.md) |

完整索引见 [docs/README.md](docs/README.md)。

## 运行与数据

```bash
source ~/h1_env.sh
systemctl --user status xr-lerobot
journalctl --user -u xr-lerobot
```

本机配置为 `config/local.json`，数据、模型、标定、姿态、数据库和日志在 `var/`。它们不提交 Git，也不放入 Release 安装包。训练任务日志位于 `var/jobs/<id>/output.log`。

Release 包含源码、构建后的网页、必要配置、语音资源和原生协议源码。示教机安装时编译 `var/native/leader-<哈希>.so`；整机原厂电机驱动不在安装包中。

日常开发以 `main` 为准；源码安装与检查方法见 [DEPLOY.md](DEPLOY.md) 和 [发布说明](docs/releases.md)。机械臂动作与高速跟随效果仍需现场验收，不能用软件测试替代。

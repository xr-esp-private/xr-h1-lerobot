# XR H1 示教与训练

在一台示教机上完成双臂示教、录制、数据整理、训练和模型运行。浏览器访问示教机网页，示教臂通过 USB 连接，H1 整机通过有线 ROS 通信。

整机只需运行原厂驱动，无需安装本项目。平台使用官方 H1 Python 环境，不新建运行环境，也不升级官方的 `torch`、`torchvision`、`lerobot`。

## 当前版本

可安装版本：[v0.2.0-test.20261207.1](https://github.com/xr-esp-private/xr-h1-lerobot/releases/tag/v0.2.0-test.20261207.1)（测试预发行版，2026-12-07）。[Release Action](https://github.com/xr-esp-private/xr-h1-lerobot/actions/runs/47768145190) 已成功，公开安装包已下载验包并核对 SHA256。

当前尚无正式 Release，`releases/latest` 不包含这个测试版。安装请使用下面的完整版本链接。

## 一键安装

示教机需先完成官方 H1 环境安装：`~/.venvs/h1-lerobot`，对应 torch 2.8、torchvision 0.23、lerobot 0.6.1；并具备 Linux、systemd、`curl`、`tar`、`g++` 和本机 sudo 权限。

结束示教、采集和训练，将双臂稳固承托后执行：

```bash
curl -fsSL https://github.com/xr-esp-private/xr-h1-lerobot/releases/download/v0.2.0-test.20261207.1/install.sh | bash -s -- --tag v0.2.0-test.20261207.1
```

默认安装到 `~/xr-h1-lerobot`，配置用户服务并启动网页：`http://<示教机地址>:8092`。用户无需安装 Git、Node.js 或 GitHub CLI。安装时按提示输入本机 sudo 密码，左右 USB 绑定助手会随服务一并配置。

| 选项 | 用途 |
| --- | --- |
| `--dest "$HOME/xr-h1-lerobot-test"` | 安装到独立测试目录；目标目录必须不存在 |
| `--no-service` | 只安装，不配置或启动网页及 USB 系统助手 |
| `--tag <标签>` | 选择下载的 Release 版本 |
| `--local` | 安装脚本所在的已有源码，不重新下载 |

安装器不会覆盖已有目标目录。升级和保留旧配置、数据的方法见 [安装与升级](DEPLOY.md)。安装到新目录不会自动迁移旧目录的 `var/` 和 `config/local.json`。

## 使用流程

1. **连接整机**：核对有线网卡与原厂 ROS，默认示教机为 `10.42.0.1`，整机为 `10.42.0.2:7447`；坐标绑定、关节限位与反馈必须就绪。
2. **绑定示教臂**：首次使用或换 USB 插口后，在工作台最顶部按提示“拔掉两侧 → 只插左臂 → 再插右臂”，无需填写串口号；完成后分别只查询连接。
3. **设置采集**：核对手柄按键和夹爪，进入跟随调姿并保存作业姿态，或选择已保存姿态。
4. **录制片段**：通过手柄开始、结束和保存；调姿和返回起点不录入训练片段。
5. **整理与训练**：在数据中心管理片段并导出 LeRobot 数据集，在本机选择 ACT 或 SmolVLA 训练，随后从模型页检查和运行。

USB 插口用于通信和左右连接选择。已保存姿态与标定按物理左右臂复用，换口并正确绑定后不需要因此重做标定。网页连接和服务重启不会自动开始机械臂运动。

## 文档

| 需要做什么 | 文档 |
| --- | --- |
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

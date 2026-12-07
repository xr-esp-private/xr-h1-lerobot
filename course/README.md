# XR H1 具身智能平台 实战课程

> 这份课程仍按旧的采集端/训练端双机架构编写，不作为当前安装说明。当前平台只装在示教机，整机使用原厂 ROS。请看仓库根目录的 README.md、DEPLOY.md，以及 docs/architecture.md、docs/configuration.md。

> 一句话课程简介：读完本课程，你将理解 XR H1 具身智能平台（`xr-h1-lerobot`）的**采集端（H1 整机）+ 训练端（PC 双臂示教）**双端架构，并能独立完成设备配对、整机数据采集、双臂示教、数据传输、ACT/SmolVLA 训练、模型下发与策略试跑的完整闭环。

**适合读者**：

- **普通用户（机器人操作者）**：第 1–7 章，全部围绕网页工作台的真实操作展开，每一步都有真机截图。
- **二次开发者（维护 / 集成者）**：第 8 章 + [API 接口参考](api-reference.md)，走读架构与核心代码，所有示例调用都是真实请求与真实返回。

**前置要求**：

- 一台已部署的 H1 整机（采集端，collector 角色的服务）与一台 PC（训练端，trainer 角色的服务），两端同处一个局域网；
- 本课程全部截图与 API 示例取自如下两台**真实设备**：

| 设备 | 地址 | 角色 | 主机名 |
| --- | --- | --- | --- |
| PC 训练端（双臂示教） | <http://192.168.1.5:8092> | trainer · leader | `ubuntu` |
| H1 整机（双臂采集） | <http://192.168.1.100:8092> | collector | `WlabRobot` |

- 网页与 API 走 HTTP 8092（局域网入口免令牌），后台设备配对通信走独立 HTTPS 8094（证书指纹 + 配对令牌）。见 `src/xr_lerobot/app.py:151-165`。

## 本课程对应的部署形态

两端共用同一份源码，按角色配置（`config/trainer.json` / `config/collector.json`）与各自的依赖锁（`config/locks/`）区分职责，以 systemd 服务常驻：

- H1（1.100）：系统级 `xr-lerobot.service`，运行目录 `/home/wlab/.local/share/xr-lerobot/current/app`；
- PC（1.5）：用户级 `xr-lerobot.service`（systemd --user）。

日志位置：H1 用 `journalctl -u xr-lerobot`，PC 用 `journalctl --user -u xr-lerobot`；训练任务 stdout 在 `var/jobs/<id>/output.log`；SQLite 在 `var/db/`。

## 本地体验（本课程实测所用方式）

本课程不要求你在生成机上从头部署——截图全部来自上面两台已部署设备。跟着课程操作时，你只需要：

```bash
# 1) 确认两端服务在线（课程第 2 章的巡检命令，实测可用）
curl http://192.168.1.5:8092/api/v1/health
curl http://192.168.1.100:8092/api/v1/health

# 2) 浏览器打开两端工作台
#    训练端 http://192.168.1.5:8092   采集端 http://192.168.1.100:8092

# 3) 在仓库内跑平台测试（不导入 Torch，需要 .venv-agent）
.venv-agent/bin/python -m pytest tests -q
```

若要在新设备上从零部署，走 `xr-h1-ros2` 仓库统一入口（`tools/xrctl bootstrap all` → `bootstrap-ml all` → frontend 构建 → `apply all`），或参考 `docs/new-device.md`。

## 课程站点构建

```bash
cd course
npm i -D vitepress
npx vitepress dev .      # 本地预览 http://localhost:5173
npx vitepress build .    # 静态站点输出到 course/.vitepress/dist
```

## 目录

1. [第 1 章：认识双端平台，打开工作台](01-getting-started.md)
2. [第 2 章：部署形态与服务管理](02-deployment.md)
3. [第 3 章：设备发现与配对](03-pairing.md)
4. [第 4 章：整机采集与数据回看](04-capture.md)
5. [第 5 章：双臂示教工作台](05-leader.md)
6. [第 6 章：数据传输与训练](06-transfer-training.md)
7. [第 7 章：模型下发与策略试跑](07-model-deploy.md)
8. [第 8 章：架构与核心代码走读](08-architecture.md)
- [API 接口参考](api-reference.md)（二次开发者必读）

---
*本课程由 code-to-course 生成于 2026-11-18。*
*代码版本：提交 `d9b2eb6d57648f07a38a76c5eb875a650a6eaa4c`（仓库 `xr-esp-private/xr-h1-lerobot`，私有仓库，请在本仓库内执行 `git show d9b2eb6` 查看）。两台参考设备上运行的版本：H1 build `1382ff3e04…`（release 0.1.1-rc.1，health 接口实测），PC build `5c6a5a0f75…`（0.1.1-rc.1）。若本地代码与截图界面有细微差异，以设备实态为准。*

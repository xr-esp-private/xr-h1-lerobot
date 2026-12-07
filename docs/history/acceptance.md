> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 一期验收记录

日期：2026-10-10。结论：双端环境与核心后台闭环已实现、已部署；浏览器交互验收和部分现场条件仍开放，不能将一期全部 AC 标为通过。

## 真实链路证据

- H1 两集 4 秒录制分别 19/20 条观测、各 18 张左侧相机 JPEG，含双臂 14 关节原始反馈，预览 MP4 可解码；两集有效图像/状态组合各 17 条，其余明确标无效。action=null，category=observation-only。
- 左夹爪反馈当前不可用，质量报告中有效计数为 0；右夹爪有效计数 19/20。没有用缺失夹爪数据伪造状态或标签。
- H1→PC 接收、完整哈希、原子入库通过；PC 与 H1 manifest 相同，源保留。
- 128MiB 网络测试包在确认接收 4MiB 后停止 PC 平台，重启后自动续传完成；重复发送去重，身份不变。该包明确标记网络测试 fixture，不冒充机器人数据。
- H1 录制中重启新平台：部分文件保留、未封存目录 QUARANTINED、任务 INTERRUPTED；既有封存集不变。
- ACT 合成样例共 3 episodes / 48 帧。训练 episodes 0/1、评估 episode 2，5 步 loss 约 0.6707→0.3644，评估 loss 约 0.2827；显存分配峰值约 236MiB，仅代表小模型验收。checkpoint 重载输出 `[2,14]`，有限值检查通过。
- 模型已从 PC 完整传回 H1，只到 STAGED；合成模型因未绑定 H1 标定被拒绝安装。兼容安装与旧模型回滚在隔离 fixture 中验证，包括篡改旧模型拒绝回滚。
- PC 与 H1 原生 LeRobot dataset 写入/读回 48 帧，并解码真实 H1 MP4。PC torch 2.8.0+cu128 / RTX 4060 Laptop，H1 torch 2.8.0+cpu / PyAV。SmolVLA 模块可导入，权重训练/执行未验收。

运行证据保存在本机 `var/acceptance-*.json`，不入 Git；模型任务目录还有 `metrics.json`、`evaluation.json`、`reload.json`。模型包附带 schema、处理器、归一化、源码提交与环境锁。

## 逐项对照主方案

| AC | 状态 | 证据 / 限制 |
| --- | --- | --- |
| AC01 部署探针 | 通过 | 独立 sibling 路径；H1 ext4 /data 上的 overlay，安装前约 22GB 可用；8092 独立；机器人地址读原 `.env.xr-sync` |
| AC02 双端环境 | 通过 | `xrctl lerobot diagnose all`；两端原生 dataset 写读/视频解码，PC CUDA 训练 |
| AC03 角色/身份/网页 | 通过入口与角色 | collector 训练 API 403；重启 identity 不变；线上 HTML/JS/CSS 哈希一致；PC 浏览器无需密码直接展示 TRAINER 总览，H1 HTTP API 角色正确 |
| AC04 发现与可达 | 部分通过 | 双向 mDNS 公告确已入库，角色正确；PC→H1 HTTPS 可达。H1→PC 主动 TCP 被防火墙阻断，未通过全方向 10 秒 API 可达目标 |
| AC05 配对与身份 | 通过 | 双端实际配对；设备通道未认证 401、过期码 403、证书身份不符拒绝；单次配对码与角色检查测试 |
| AC06 离线/WSL 兜底 | 通过当前网络兜底 | PC 主动接收、120 秒领取租约；停 PC 后重新开始可续传；设备历史保留。没有实际改变 IP/VLAN，地址变化现场验证待后续 |
| AC07 两集真实采集 | 后台通过，浏览器待验 | 真实两集、原始 JPEG/双臂状态/MP4/质量齐全；API 录制不依赖网页；零运动写接口。浏览器关闭场景尚未人工点击验证 |
| AC08 缺项与同步 | 通过一期仅观测边界 | 缓存时间明确标注，重复图像/缺帧/同步超限有掩码；左夹爪缺失显式记录；obs-only 禁止训练。真实传感器同步待 P7 |
| AC09 故障录制 | 通过已测场景 | 实际重启录制隔离、封存保留；相机 503 故障注入验证原始状态保留；满盘阈值注入拒绝。没有物理拔相机或真正填满分区 |
| AC10 重复发送 | 通过 | 实际重复 128MiB 包、manifest 一致、原件保留；同 ID 不同内容拒绝测试 |
| AC11 断传后重启 | 通过 | 实际停止/重启 PC 服务，4MiB 已持久分块续传；测试模拟断链后新 Platform 恢复 |
| AC12 错数据/路径/容量 | 通过 | 错块/整文件哈希、路径穿越/符号链接、空文件、坏视频、满盘、所有者检查，共 35 项平台测试 |
| AC13 样例训练/重载 | 通过 | 真实 CUDA ACT 训练、有限 loss/梯度、按 episode 隔离评估、checkpoint 重载 |
| AC14 幂等/取消/重启 | 通过已测 | 重复请求同 job、单 GPU 守卫；实际取消与 API 重启终止进程组、保留完整 safetensors；重启不重复训练 |
| AC15 模型包 | ACT 通过，SmolVLA 待验 | ACT 权重/processor/schema/归一化/评估/源码/环境锁/哈希；SmolVLA 实验预设尚未跑权重训练 |
| AC16 安装/回滚 | 合同测试通过，真实兼容包待验 | fixture 兼容安装/回滚、篡改拒绝；真实 H1 仅验证不兼容合成包拒绝激活，没有伪造 H1 标定以完成安装 |
| AC17 部署线上校验 | 通过 | xrctl 独立路径；源文件、HTML/JS/CSS SHA256 两端相同；API health/原 8088 控制台正常 |
| AC18 重启端到端 | 后台通过，人工完整流程待验 | 两端多次重启、身份/配对/数据恢复、真实采集上传与样例训练/模型交付通过；最终完整网页流程待验收；入口现已改为免密 HTTP |

## 可重复命令

平台：`.venv-agent/bin/python -m pytest tests -q` → 35 passed。既有工程：`../xr-h1-ros2/tools/test-xrctl` → 10 passed。前端：`npm run build` → vue-tsc + Vite 通过。

真实验收脚本见 `tools/acceptance.py`、`acceptance_training.py`、`acceptance_resilience.py`、`acceptance_collector_restart.py`、`acceptance_jobs.py`、`check_dataset.py`、`check_remote_environment.py`、`verify_deployment.py`。其中重启类脚本只操作本平台服务。

## 仍需完成

1. 完成采集/回看/传输/训练/模型的完整网页交互验收。PC 总览已直接打开；H1 网页浏览器工具超时，Windows 与 WSL HTTP 接口访问正常。当前 HTTP 网页无需证书信任或密码。
2. 若要求 H1 主动访问 PC，需 Windows 管理员配置范围化 Hyper-V 入站规则；当前接收路径无需此改动。没有改全局防火墙。
3. 后续真实 H1 安装/执行需验证模型、标定、schema 和推理性能；示教 action、SmolVLA 权重微调、RK3588 推理与真实运动属于 P7。

尚未 commit/push，未产生真实运动指令。

## 2026-10-10 网页入口简化

按用户要求改为 HTTP 8092、取消密码登录及登录 API；初次打开即加载工作台与数据，退出登录入口移除。网页不再读取浏览器存储的访问令牌。设备流量继续在 HTTPS 8094 校验证书和配对令牌；回归测试验证未认证及伪造 Host/转发协议头不能进入设备 API。

35 项平台测试、Vue 类型检查与构建通过。两端已部署，Windows 实际访问 HTTP health 正常，未携带凭据访问 capabilities/devices/datasets/jobs 均为 200。PC 浏览器实际显示 TRAINER 总览、数据集数量和 GPU 环境，无登录表单。验收脚本同步移除登录与密码文件读取；旧 login_info 命令仅输出网页地址。

旧文档中的 HTTPS 网页/手工信任证书条件已被本次用户调整替代；完整业务浏览器验收、真实兼容模型及 P7 的未验部分维持开放。

实际数据回归：既有真实 H1 observation-only 集再次发送至 PC 成功，源保留、两端 manifest 一致。证据 `var/acceptance-http-access.json`。

## 2026-10-10 — 标签改名与环境重新核验

按用户要求将网页品牌、页签标题改为“具身智能”，环境状态明确区分“采集环境已就绪”/“训练环境已就绪”。技术目录与依赖名称仍保留 lerobot。Vue 类型检查/构建通过，两端经 xrctl apply all 部署，线上源与静态哈希校验通过；PC 浏览器实际显示新标题与品牌、训练环境和 GPU。

重新执行 xrctl lerobot diagnose all：PC torch 2.8.0+cu128 / CUDA true / RTX4060 Laptop；H1 torch 2.8.0+cpu / PyAV；两端 LeRobotDataset 与 SmolVLA 模块可导入，vla_weights_validated=false。重新运行 acceptance_training.py，样例任务成功，ACT 5 步 loss 0.670658→0.364518；独立 episode 评估 loss 0.282631；checkpoint 重载有限输出 [2,14]；模型回传 H1 成功，未绑定合成模型被正确拒绝激活。证据 var/acceptance-training.json，训练任务 49a590f6d89d4256adc8eac2d3856143。

确定可用范围为双端基础运行环境、H1 observation-only 采集与传输、PC ACT 样例训练/重载和模型包回传。SmolVLA 权重训练、真实示教动作标签、H1 策略推理与执行尚未验收，不得宣称完整 VLA 功能已经完成。没有 commit/push 或真实运动。


## 2026-10-10 VLA 增量验收

证据 `var/acceptance-vla.json`（运行产物不入 Git）：官方 SmolVLA 基础权重 SHA256 `7cd549ac2351fb069c0ddb3c34ad2d09cfc92b56a15dccdfc2e41467aaca01eb`，固定 revision `5e8d12a6e2975b0e5e5fce7c8caf47c371d257b6`。48 帧合成数据、4 个 episode，保留末集离线评估；CUDA 5 步微调成功，action_out_proj.weight 最大变化 0.00049944。独立进程离线重载与另一个 API 推理任务均成功，输出 [1,4,14]，反归一化已执行。一次推理测得 0.70–0.77 秒，峰值分配显存约 1.17GiB；该数值不是 RK3588 或机器人闭环性能。

相同噪声/图像/状态改变文字后输出有差异，仅证明语言路径参与计算，不能证明任务遵循正确或已训练收敛。样例未绑定 H1、未发送真实运动。H1 真实 Driver1 contract 只读读取成功，标定哈希 `270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239`。collector 训练/推理角色拒绝、GPU 排他、幂等请求、无绑定动作禁止访问驱动均有测试。

平台 50 个测试通过，Vue 类型检查/构建通过。新板安装工具、独立 systemd 管理、锁定 VLM 资源下载已补齐；新板物理首次安装、真实动作数据训练、RK3588 推理、完整几何绕过和真机运动未验收。


## UI03 — 弹窗与数据管理

| 条件 | 结果与证据 |
| --- | --- |
| UI03.1 回看/日志/推理弹窗 | 原生 dialog；浏览器验证回看与日志、Esc 关闭、日志下载至 Downloads。推理结果入口改为同一弹窗组件。 |
| UI03.2 远端视频 | PC 代理 H1 视频 Range=0-1023 返回 206 与 1024 字节；浏览器 H1 视频 readyState=4、duration=3.44s。 |
| UI03.3 数据管理 | 搜索后仅命中临时记录；移入回收站后列表消失、恢复后哈希一致；永久删除页面未输入完整 ID 时禁用提交。 |
| UI03.4 使用保护 | 活动训练/传输/续传/接收、模型引用和上传、权限边界、重复请求、重启、符号链接、并发登记、删除后上传拦截均有 pytest 验证；64 测试通过。 |

浏览器临时记录 `ui-management-fa0e5151a710` 是复制现有视频形成的独立 UI fixture，已恢复；真实 H1 原始记录未删除。线上永久删除未执行，清理逻辑只在临时目录测试。回收站仍占磁盘，永久清理才移除文件；不级联其他设备数据。原 ROS 控制台和运动服务未改动。

## UI04 日志流与删除验收（2026-10-10）

- 78 项 pytest、Vue 类型检查及生产构建通过。覆盖版本/依赖/角色、终态但存活进程禁止删除、幂等键、独立模型/数据保留、清理故障重启续清理、中文跨块、SSE 游标越界/追加/续接/终态结束。任务清理同时去除事件缓存中的日志错误/已删除任务结果，仅保留审计元数据。
- 双端 `xrctl lerobot apply all` 成功，`verify_deployment.py` 核对 Python/工具/前端源码/静态资源哈希及原 8088 控制台通过。
- 浏览器勾选“完全删除，不放入回收站”验证按钮/不可恢复提示后取消，未删除原数据。任务清理两种模式提示验证后取消。
- 两端各创建专用 UI04 fixture，通过实际 HTTP API 完全删除/重复确认、空回收站、清日志/删记录验收；只删除自建临时内容。流式专用 producer 的 HTTP snapshot 在 0.005s 到达，新增日志在 0.760s/1.264s 分批到达并正常 end；不是用 producer 冒充 GPU 训练。
- 另在网页真实启动 ACT 合成数据 5 步训练 `51e2dc11fecc445382975b8cd32863b1`，弹窗自动出现，运行时禁删除，最终 SUCCEEDED/5 of 5/loss/显存与 checkpoint reload OK 显示。训练模型、checkpoint 和完整日志保留。此验证证明日志体验，不能代表 H1 技能训练效果。
- 本机证据 `var/acceptance-ui04.json`；截图 live-training-log.jpg / direct-delete-option.jpg 存于本次桌面可视化目录。VLA 直控真实动作未下发，之前的未完成项保留。

## 2026-10-10 双 USB-CAN 示教首期

软件：94 pytest 通过（16 项示教）、Vue 类型检查与构建通过；固定 ROS 无关核心桥接验证反馈解析/标定公式/查询-失能白名单。同款重复序列号重插场景使用双方 by-path，模拟验证身份不因 by-id 重定向而互换。独占后台读数、真实反馈新鲜度、标定/映射版本锁、片段哈希/废弃/满盘/服务停止封存、角色权限和 API 回看验证通过。

部署：两端依赖/服务就绪，60 文件哈希一致，原控制台健康；浏览器 PC 示教页、10Hz SSE、42 项标定弹窗已观察，未知反馈显示“未知/陈旧”，输出预览和录制不可用。H1 禁用USB接口（403）。证据 `var/acceptance-leader.json` / `var/acceptance-deployment.json`。

实机：只见一个 USB-CAN；921600 被动接收2秒没有电机帧，TX=0。准确封装、第二适配器、实际CAN配置/供电、卸力反馈、拖拽速率和真实42项标定/片段未通过验收，继续开放。没有 H1 跟随动作，样例或fake transport不替代实机证据。

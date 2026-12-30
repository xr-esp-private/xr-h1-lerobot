# GitHub Release 与打包

用户从 Release 下载并执行 `install.sh`，不需要 GitHub CLI、Git 或 Node.js。GitHub Actions 在发布端构建网页、生成安装包并上传资产。

## 正式版与默认安装入口

README和安装手册的默认命令始终使用 `releases/latest/download/install.sh`，脚本默认从最新正式Release下载安装包。正式版标签使用例如 `v0.2.0` 的形式，发布时设置 `prerelease=false` 和 `latest=true`。

测试预发行版使用例如 `v0.2.0-test.20261207.1` 的标签，不替换 `latest`。安装指定版本需使用对应标签的脚本URL并传入相同 `--tag`。`main` 上后续修改不会改变已发布标签或安装包。

## v0.2.7 — 示教会话结束后的卸力与断开

- 修复示教臂处于零重力或两侧保持状态不一致时，结束采集会话后无法卸力和断开连接的问题。
- 将「仅示教臂卸力」移到退出操作栏。结束会话后若示教臂仍在保持，请先托住示教臂，确认后卸力，再断开连接。
- 补充[官方 H1 环境安装指南](official-h1-environment.md)。PaliGemma tokenizer 安装脚本和缓存仍从 v0.2.6 下载。

## v0.2.6 — 示教回位、夹爪标定与训练集尺寸

- 示教臂离已录轨迹较远时，联动回 HOME 不再直接拒绝。示教臂先慢速对齐到整机，再沿安全路径一起回 HOME，到位后卸力。
- 零重力或电机已使能时，轨迹测试接管全部使能关节，不再把 status=1 报成电机状态异常。
- 夹爪标定与原厂一致：松开扳机为闭合，按住扳机到底为张开。
- 导出任务卡片与页面底色分开。训练集图像可选 640×480、480×360、320×240、224×168（原厂策略输入，高 168×宽 224）或保留相机原始 1600×1200。
- 单侧示教时，未拖动的一侧按镜像跟随。保存片段不再因原厂合同没有标定哈希而失败。独立前往作业姿态的速度上限为 30°/s，回 HOME 和策略准备仍约 10°/s。
- 另附 `paligemma_tokenizer_cache.tar.gz` 和 `install_paligemma_tokenizer.sh`。这是 PaliGemma tokenizer 缓存，由发布页额外挂上，不随安装包流程生成，后续标签不会自动带上。安装见 [官方 H1 环境](official-h1-environment.md)。

## v0.2.5 — 示教工作台界面

- 示教臂连接采用紧凑两行，优先选择左右已绑定串口；显示设备缺失、权限、占用、等待反馈与反馈就绪。保留人工串口/波特率选择及左右分别手动查询连接。
- 按键映射弹窗扩大，采集与整机运动横向配置；取消恢复草稿，保存期间锁定输入。
- 手柄示意图直接显示实际映射、长按时长和当前状态高亮，包含四个底盘运动键；旧配置、不同侧按键标定及极性保持兼容。
- 三路相机横排等高，可点击放大；手柄图减少握把和留白，不缩小按键标注。小屏自动纵向排列。
- 无自动连接、使能或运动行为变化；现场 USB、反馈和采集效果由操作者升级后验证。本机布局测试不代替实机验收。

## 安装包边界

`tools/build_release.py` 使用明确的运行文件白名单。安装包顶层目录为 `xr-h1-lerobot/`。

| 包含 | 排除 |
| --- | --- |
| `src/` 平台源码 | `var/`、数据库、日志、本机身份和标定 |
| Actions 构建的 `frontend/dist/` | `node_modules/`、虚拟环境和编译缓存 |
| 指定的默认配置、URDF 与资源描述 | `config/local.json`、`.env*`、密钥 |
| 运行所需的训练、ROS、原生协议和 USB 工具 | 数据集、模型、检查点和预编译 `.so` |
| 固定原厂协议源码、语音、README 和 DEPLOY | `.ai/`、测试、开发文档与 Git 元数据 |

完整文档在仓库的 [docs/](README.md)，不作为运行文件全部装入安装包。原生协议库在目标示教机编译生成；整机电机驱动由原厂提供。

## 发布前检查

先提交需要发布的源码，确认新增默认配置、worker、USB 助手及原厂源码都已进入 Git；不要用包含未提交文件的本地打包结果代替干净检出验证。

开发环境需安装项目的测试依赖。构建网页并运行与 CI 一致的发布检查：

```bash
cd frontend
npm ci
npm run build
cd ..
python -m pytest tests/test_workstation_install.py tests/test_release_install_script.py tests/test_install_transaction.py tests/test_leader_usb_binding.py tests/test_leader_serial_mapping.py -q
```

还应在拟发布提交的干净检出中打包、检查包内路径，并验证解压后的 API 导入和原生协议编译。发布验证只做软件检查，不向机械臂发送目标。

## 标签触发发布

`.github/workflows/release.yml` 在推送标签时运行；仅推送 `main` 不会发新版本。流程使用 Python 3.12、Node.js 22，执行构建、发布相关测试、白名单打包和校验和生成。

标签含连字符时发布为预发行版并设置 `latest=false`，例如 `v0.2.0-test.20261207.2`。无连字符的正式版本标签按正式Release发布并设为latest。选择未使用的版本号，并确认标签指向已验证提交，再推送标签。重试同一版本仅用于修复工作流失败，不用于悄悄替换不同代码。

每次 Release 上传：

- `xr-h1-lerobot-trainer.tar.gz`：运行安装包，保留既有资产名。
- `install.sh`：用户的一键安装入口。
- `install_release.py`：经校验下载的标准库事务引擎，用于原目录升级与回滚；安装包中也包含该工具。
- `SHA256SUMS`：安装包、入口脚本和事务引擎的 SHA256。

上传后，从公开Release重新下载安装资产，核对 `SHA256SUMS`、包内目录以及 `release.json` 的标签和提交号。正式版还需确认 `/releases/latest` 指向本次发布，默认安装脚本能够下载；README、DEPLOY和文档索引始终保留latest入口，不随发版改成固定版本链接。不要只凭工作流已触发就认定发布成功。

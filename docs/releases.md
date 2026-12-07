# GitHub Release 与打包

用户从 Release 下载并执行 `install.sh`，不需要 GitHub CLI、Git 或 Node.js。GitHub Actions 在发布端构建网页、生成安装包并上传资产。

## 当前测试版

[v0.2.0-test.20261207.1](https://github.com/xr-esp-private/xr-h1-lerobot/releases/tag/v0.2.0-test.20261207.1) 对应代码提交 `ba191b6b358fac8b3c29e48d729901a5d0f2b047`，已通过 [Release Action](https://github.com/xr-esp-private/xr-h1-lerobot/actions/runs/47768145190)。

该预发行版不替换 `latest`。当前只有测试预发行版，安装需使用对应标签的脚本 URL 并传入相同 `--tag`，见 [README](../README.md)。`main` 上后续的文档修改不会改变已发布标签或安装包。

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
python -m pytest tests/test_workstation_install.py tests/test_release_install_script.py tests/test_leader_usb_binding.py tests/test_leader_serial_mapping.py -q
```

还应在拟发布提交的干净检出中打包、检查包内路径，并验证解压后的 API 导入和原生协议编译。发布验证只做软件检查，不向机械臂发送目标。

## 标签触发发布

`.github/workflows/release.yml` 在推送标签时运行；仅推送 `main` 不会发新版本。流程使用 Python 3.12、Node.js 22，执行构建、发布相关测试、白名单打包和校验和生成。

标签含连字符时发布为预发行版并设置 `latest=false`，例如 `v0.2.0-test.20261207.2`。无连字符的正式版本标签按正式 Release 发布。选择未使用的版本号，并确认标签指向已验证提交，再推送标签。重试同一版本仅用于修复工作流失败，不用于悄悄替换不同代码。

每次 Release 上传：

- `xr-h1-lerobot-trainer.tar.gz`：运行安装包，保留既有资产名。
- `install.sh`：用户的一键安装入口。
- `SHA256SUMS`：两项安装资产的 SHA256。

上传后，从公开 Release 重新下载安装资产，核对 `SHA256SUMS`、包内目录以及 `release.json` 的标签和提交号。同步更新 README、DEPLOY 和文档索引中的当前版本及安装链接；正式版与预发行版的安装入口应明确区分。不要只凭工作流已触发就认定发布成功。

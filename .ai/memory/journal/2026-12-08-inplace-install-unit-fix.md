# 原目录升级与用户服务启动修复

- date: 2026-12-08
- confirmed: 用户在本会话亲自安装后明确回复“安装成功，可以打开”。
- intent: 支持原目录一键升级，保留数据配置，升级前停服，失败回滚；不增加活动任务或承托确认。
- files:
  - install.sh、tools/install_release.py: 下载校验、原路径切换、完整状态和官方环境快照、失败恢复。
  - tools/service.py: 正确生成WorkingDirectory，并在替换前使用真实用户级systemd校验。
  - tests/test_install_transaction.py、tests/test_workstation_install.py: 回滚边界、无效unit无进程判定和真实unit校验。
- data: 用户配置、var、官方venv、用户unit、USB助手快照；数据保留的逐项现场效果未获单独确认。
- pitfalls: v0.2.1对WorkingDirectory加引号，纯文本mock漏检；无效unit停服exit5又误标回滚失败。v0.2.2改用真实systemd-analyze --user verify，区分无进程与仍有进程的停止失败。
- follow-ups: USB/调姿/高速跟随实机效果仍待用户确认；镜像下载为后续独立任务。

distilled: 2026-12-08

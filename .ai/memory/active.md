# Active Context

- current: 2026-12-09 汇总本轮界面改动，提交并推送main，已发布正式v0.2.5。
- status: done；用户在查看本地8092后回复“可以”，明确授权全部界面调整提交/推送main并发正式版，准备自行到示教机升级测试。
- scope: 紧凑示教连接、默认已绑定端口/真实状态；宽弹窗双栏按键映射；图内实际功能标注/高亮含底盘键；去掉额外列表；三路视频横排/大图、紧凑手柄图。
- tests: 7项连接helper单测，17项连接浏览器、24项图示浏览器、9项布局浏览器，58项连接相关与125项采集相关回归此前通过；每部分独立review通过。本轮CI所用248项Python回归通过，前端构建及10项helper测试通过；独立发布review无阻断，继续干净检出打包与Actions。
- known-test: 历史frontend/tests/transfer-tasks.test.mjs引用已删除源文件，main基线已存在，本次不改无关旧测试。
- local-deployment: 当前WSL xr-lerobot用户服务8092为隔离界面预览，代码/静态资源来自工作区，var/local-ui-preview/root独立数据；仅允许保存按键配置，禁止USB连接/采集/运动。旧安装保留；90-local-ui-preview.conf为覆盖配置，旧unit备份var/local-ui-preview/old-service-unit.txt。
- runtime: 官方运行环境~/.venvs/h1-lerobot，整机仅原厂ROS；自动测试不发实机动作，不自动升级/重启示教机。用户自行执行Release脚本升级。
- field-pending: 旧v0.2.4底盘长按停止、USB换口/姿态保存与高速跟随等实机效果尚未确认，不能借本轮界面认可宣称硬件效果解决。
- history: 前一轮完整记录见archive/active-before-ui-release-20261209.md；上次正式版v0.2.4源码2c800b1、latest校验通过。安装器不检查活动任务/承托确认，用户自行决定升级时机。

- release-result: v0.2.5已正式发布且为latest；源码a74cad8，Actions 48211250730全部成功；下载4附件均匹配GitHub官方摘要/SHA256SUMS，129个包文件逐项匹配干净检出，排除var/local.json/依赖/模型。证据var/checks/ui-release-v0.2.5/release-verification.json。用户自行在示教机升级；本次没有远端部署或发送运动。

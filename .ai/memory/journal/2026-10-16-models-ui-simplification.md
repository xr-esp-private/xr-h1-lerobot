# 名称、诊断工具与统一模型部署收敛

- date: 2026-10-16
- intent: 用户要求名称改“训练与示教”，移除诊断3工程工具，并将模型部署改为先选整机、再选版本的统一入口。
- files: App.vue统一部署/只读版本表/高级测试折叠；LeaderPage.vue移除原始录制、模拟UI与回看定时器；FollowControlPanel.vue说明SmolVLA测试/真机语义；app.py允许collector上的paired trainer读取与安装，rollback仍仅admin；test_ui_workflow.py/test_platform.py补HTTPS权限与合同校验回归。
- deployment: 两端var/deploy-backups/models-ui-20261016T074436Z/source-web.tar.gz；trainer config仅改name，H1同device_id的peer/discovered同步改显示名；身份/指纹/配对/标定保持。证据var/checks/models-ui-20261016.json。
- verification: 316pytest、Vue build、完整14轴及统一部署fixture（传输成功才安装/失败不安装/样例不可选/高级折叠）与独立复核通过；两端58源/静态SHA匹配；线上只读0POST/0pageerror，真实proxy安装状态GET200。
- pitfalls: proxy来自paired trainer不是admin，旧安装API必403，必须有TLS身份测试；前端纯mock掩盖此问题。现有线上2模型都是synthetic样例，不能当真实任务训练成果。
- follow-ups: 真实专家素材端到端与模型效果仍待现场；此次无真实模型传输/安装或策略运动，无commit/push。

distilled: 2026-10-23

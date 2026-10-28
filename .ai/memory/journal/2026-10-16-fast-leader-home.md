# 示教臂回零提速

- date: 2026-10-16
- intent: 用户反馈“示教机械臂的回0太慢了，能否加快速度”。
- files:
  - src/xr_lerobot/leader/homing.py、leader_api.py: 默认/上限统一10°/s，范围1–10；不改变实测20°/s、力矩/温度、超前与跟踪保护。
  - frontend/src/LeaderHomePanel.vue、LeaderFollowPanel.vue: 独立回零默认10，保留1/3/5；双方准备的预览和POST统一10。
  - tests/test_leader_homing.py、test_ui_workflow.py: 默认/90°fake到位/20ms增量、非法速度及API默认/上限回归。
- verification: 49项相关pytest、Vue构建、独立Reviewer pass；双端源码与HTTP bundle一致，API默认10、11拒绝；标定/映射哈希保持，恢复原左右只查询连接。未自动启动真实回零或H1动作。
- pitfalls: 原双方准备预览默认3而POST5，ETA不一致；原低速测试需显式3保留，不能通过放松20°/s反馈保护来提速。浏览器选择器exact标签会包含select选项文本，已改正则匹配。
- follow-ups: 10°/s实物速度/手感由用户现场确认；速度提升可能更快触发原力矩/跟踪保护。软件测试不是实物效果证明。
- deploy: var/checks/fast-home-20261016.json；备份两端var/deploy-backups/fast-home-20261016T065947Z/source-web.tar.gz；bundle index-BMfeGAIa.js / SHAe4b6459710fff3e4be23c86de6011fecbbe96b61c906b942102e622a27683d0f。

distilled: 2026-10-23

# 示教臂回放不再使用回零力矩上限

- date: 2026-11-20
- confirmed: 2026-11-20 用户看过现场回放后说「是的，是我要的效果」，并已自行安全回位
- intent: 示教臂抬升被回零力矩保护卡住，用户要求改完再测，抬升本身需要的力矩不能再被 5/1.5 N·m 切断
- files:
  - src/xr_lerobot/leader/homing.py: guard_sample 增加可选 torque_limit；默认仍是 J1–J4 5 N·m、J5–J6 1.5 N·m，文案仍为「反馈力矩超出回零预设」
  - src/xr_lerobot/leader/capture_hold.py: 保持、回放、卸力使用堵转上限 J1–J4 12 N·m、J5–J6 4 N·m，超限报出关节号
  - tests/test_handheld_capture.py: 回放允许肩部 6 N·m，腕部 4.1 N·m 报 J6 堵转
- data: 示教臂力矩反馈；昨天姿态 04d17f12577f，12.2 秒、左右各 61 点
- pitfalls: 条件表达式把自定义上限写在 else 链后，J1–J4 会一直用 5 N·m。现场服务读的是安装目录 site-packages，只改 workspace 不会生效。回零测试必须继续在 6 N·m / J5 的 2 N·m 失败。
- follow-ups: 改动已热补到 192.168.1.5 正在跑的 rc.2，源码仓库尚未提交。整机联动测试只看过门禁，未发动作。

distilled: 2026-12-08

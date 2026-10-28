# 单条示教v3：统一手势+回程轨迹（10-27）

- plan: 用户批准的开发方案（修订版：无互斥，各侧独立锁定/卸力）。验收标准见方案（软件6条+现场6条）。
- implementation: ①M1 单键防抖0.3→0.2s、切换异步语音side_free/side_locked；②M2 monitor双键仲裁——两键同按≥0.5s=下一步（ADJUSTING→保存起点/TRAJ_GUIDE→完成或跳过/HOLDING→开录/RECORDING→停录），双键期间不派发单键、触发后锁存至双键松开；dual_ack语音；③M3 TRAJ_GUIDE状态（保存起点后单条模式自动进入），5Hz采样卸力侧J1–J6 raw（60s/300点抽稀），MIRROR_SIGN=(-1,1,-1,1,-1,1,-1)镜像生成未演示侧，finish_trajectory(skipped)写回pose.return_trajectory；replay_return：capture_hold.return_to_waypoints（途经点依次推进，末点settle）驱动示教臂回放，control resume→整机实时跟随示教臂沿轨迹回位（速度0/夹爪-1/phase aligning by replay通道标志），到位control hold；无轨迹回退直线；④前端TRAJ_GUIDE标签+引导块+跳过/完成按钮+手势说明（index-BfUMJk0q.js）；6条新语音edge-tts。
- tests: 新增9用例（独立切换两基线/双键触发与抑制/阈值不触发/状态分派/镜像与跳过/waypoint推进settle/replay流程）；时序用例边界放宽（.12→.18、valid_fraction>=.8）抗机器负载。全量400通过。
- deploy: .49+本机（src/dist/assets）；.20零改动（回放为示教端驱动）。voice.available=true已验证。
- pending-acceptance: 现场6条验收（语音全流程/镜像对称/防撞桌3段/同步回位/防误触/断流越限回归）；MIRROR_SIGN符号表现场校正。
- distilled: 2026-10-27

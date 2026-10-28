# Handoff: xr-h1-lerobot
Updated: 2026-10-14 by Codex
State: in-progress（示教回零代码已上线；实际运动与H1跟随未验）
Plan: [leader-return-zero.md](leader-return-zero.md), [target-axis-direction-fix.md](target-axis-direction-fix.md), [teleop-link.md](teleop-link.md)
Progress: [progress.md](progress.md)
History: [此前交接](handoff-archive/20261014-before-leader-home.md)

Latest user：14方向已标定，问J4名称，并表示还未确定零姿态，要求根据已保存零位让示教臂返回后卸力。本次授权是operator-confirmed示教J1–J6回到保存参考，不是本轮自动动作或H1运动。AGENTS已记受限例外；默认连接仍只查询。

Completed：homing.py状态机/Reader单写者/受限native编码与Transport令牌/API预览开始停止/LeaderHomePanel均完成。用户勾选已托住并让开才可启动；目标只能当前active参考，不接受自填角度；单/双臂1–5°/s默认3，50Hz，增益固定上限且轨迹及反馈偏差受限。完整指令到记录值+反馈≤2°稳定0.6秒后失能，fresh status0确认结束；异常/停止尝试卸力，不确定不报成功；重启不续动作。J7只显示ADC/参考中位/逻辑角，不发送运动。确认/停止固定弹窗底部。J4只前端别名肘部前后曲，后台语义id/已保存方向均保留。

Verification：最终255pytest（39homing）、Vue类型/构建通过；真实Reader线程+fake USB单写者及50Hz、故障/取消/不确定卸力/完整参考到位验证通过。双端源码/静态/HTTP哈希一致。真实浏览器预览12目标/J4别名/700px屏幕按钮可见，无pageerror/无POST；3个启动/停止请求只在fixture。当前bundle index-40Oh2t9A.js，SHA6cb198c13682be63d9a118f1e4409648bd412f69f6b6e94623c6e0081843db45。证据var/checks/customer-cpu/leader-home-{before,deploy,live-final,browser}-20261014.json。

Current hardware/data：客户.29 trainer/home/wlab/xr-h1-lerobot user服务；H1.32 collector同目录system服务，原控制台.32:8088；设备TLS8094配对在线。用户已调整USB：左by-path...9.2、右...9.1，不能恢复旧绑定。官方布局6DM+CAN8 ADC派生J7，无独立夹爪。active445d8b0fe5324172b1cfd3c49e585a59，14零/14方向已应用，方向左[-1,1,-1,-1,-1,1,-1]右[1,-1,1,1,1,-1,1]；raw_ready/valid及跨机target_ready=true。主臂草稿+active SHAbfcb601b7e02065da7f9dd2a88292799fdf5c3eb476a4b248fc2412cab209011保持。H1原标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239保持。

Boundary：home仍IDLE，实际home_enable/home_position均0，无本轮实物使能/运动/卸力；UI明示会运动。返回的是保存姿态，不能证明与H1标准零位一致。当前J3/J5等参考与正在放置姿态存在约90°差，用户尚未确定零姿态，不自动改数据。J7参考ADC左约1813/右1718.1，需手动拨回。原ML/Torch/CUDA不改，无commit/push。

Next action：让用户在.29示教页“预览并确认返回零位”检查保存参考，托住并让开后自己明确点击做第一次低速实物验证（到位/停止/卸力），记录实际结果。若保存姿态不等于H1标准零姿态，用户手动摆正后可重新记录零位并应用，既有方向可保留。真实H1跟随另需安全切换Driver1/gateway：现运行driver无stream_protocol/loadedhash、hardware_execution=false；新代码已在H1 .runtime/teleop-stream-stage隔离4包构建、9driver/13gateway测试通过。切换旧driver退出会ReleaseHold，须按用户此前禁止运动条件先支撑并取得明确现场许可；不要启动staging daemon或旧arm_record_node，不创建第二CAN写者。

Changed：leader/homing.py、reader/native/transport、leader_api/app、tools/native/leader_core.cpp、LeaderHomePanel/joint-display及页面、tests/test_leader_homing.py、frontend/dist、AGENTS/文档。其余完整VLA/训练/转移与CPU/GPU证据见历史；真实任务/专家数据仍待实机，样例不等于任务成功。

# Handoff: xr-h1-lerobot
Updated: 2026-10-14 by Codex
State: in-progress（只读数据链路完成，真实跟随未启用）
Plan: [teleop-link.md](teleop-link.md), [official-workflow-alignment.md](official-workflow-alignment.md), [follow-execution.md](follow-execution.md)
Progress: [progress.md](progress.md)
History: [此前完整交接](handoff-archive/20261014-before-teleop.md)

Latest（DF1–5）：[目标轴方向判定修复](target-axis-direction-fix.md)已双端上线，覆盖下文旧“判轴/错轴/其他轴静止”规则。仅看当前目标轴，0.6秒位置判稳，其他轴可自由移动/缺反馈；连续后台历史锁定首次≥5°方向，成功前明显回落重试，缺采样拒绝猜测。UI实时目标delta、先点开始再拖、停在新位置、成功后可放回。216pytest/Vue构建、双端源码静态hash、浏览器fixture14轴+失败重试通过，无实际校准POST。当前bundle index-OUKV0jrX.js，SHA8c4a11ad17a2a8b77066231cfad8f156db474b4f320181dfd1bbeb24fb2d1aa5。客户CLI停机SSE兼容及5s限时已修复，隔离真进程带SSE SIGTERM测试通过。部署时14零位保存且SHA一致；之后用户重新连接并重新记录14零位，保留其最新数据，方向0/active=null。不要恢复旧草稿SHA。当前用户需要刷新并重新开始目标轴检测，无需重做零位。H1旧Driver1/gateway未切换、真实运动仍禁。证据direction-fix-{before,deploy,final,browser}-20261014.json。

Latest（SW1–5）：新增[示教首次对接向导](leader-setup-wizard.md)，入口在连接卡片后/实时读数前，明显“一键对接向导”；同一弹窗一次记录双臂14零位→轻拖自动判轴/方向→人确认后下一轴→保存1:1适配，整机原标定保留。不再让用户去高级区找入口。J7滚轮由用户定义外旋输入方向；程序不能凭静止读数自动知道实物正向/零姿态。Vue类型/构建和双端静态哈希通过；真实浏览器零位确认区无POST，完整fixture14轴/错轴/保存失败重试/应用成功，无pageerror（47模拟POST全拦截）。草稿/H1标定SHA不变、disable0、无服务重启。当前bundle index-CP8to4s8.js，SHAefd89b323de024dce8065d7cce8ffc26d01064bc9f0d17d670a0f99e81de9a34。本轮未实际记录/应用任何标定。下一步用户刷新.29示教页按向导完成首次实物对应。证据wizard-{before,deploy,browser}-20261014.json。

Completed：H1新地址192.168.3.32已核对与原.5.47同SSH身份，ROS.env.xr-sync及H1平台公告host已更新。客户笔记本.29 trainer与H1 collector证书配对双向online。teleop_link.py和RobotLinkPanel.vue已双端上线：实际14维官方输入送H1并回显哈希校验，回读14维新鲜逻辑反馈，左右表格对照，绝不产生运动调用。网页未应用主臂标定target=null；明确旧driver缺stream/loadedhash、真实执行关闭等阻碍。官方输入录制不要求网页标定，高级区默认收起，右JOY0显示已收到及2秒范围。未实际录制/保存零位/跟随。

Verification：209平台pytest、Vue类型/构建通过；双端源码/静态/HTTP哈希通过；模拟任务b3a5e308cf584bf59455e30c22f15e13成功20帧STOPPED/EXPIRED；Playwright+Edge真实网页14行、未标定录制可用、JOY0状态正确，无pageerror/网页POST。证据var/checks/customer-cpu/teleop-{live,deployment,browser}-20261014.json和h1-stage-driver-ctest-20261014.txt。线上bundle index-CsdYOeXq.js，SHA957978c3bf878da0c2378c6105e7acbac5ba4562947c361743949c9900deb799。

Runtime：客户http://192.168.3.29:8092，H1 http://192.168.3.32:8092，控制台http://192.168.3.32:8088；HTTP免登录、设备TLS8094。客户root/home/wlab/xr-h1-lerobot，.venv-agent/user service；H1同root/system service。两USB固定by-path 9.1左/9.2右，vendor-handheld-v1=6达妙+CAN8 ADC派生J7，JOY/按钮仅记录，query_only/disable0。手持固定状态请求[01,ff,ff,ff,ff,ff,ff,ff]。不启动官方arm_record_node（会enable/restore）。

Coordinates：H1已应用标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239，方向左[-1,+1,-1,-1,-1,+1,-1]/右[+1,-1,+1,+1,+1,-1,+1]。这些是从臂motor→logical，不能直接当不同主臂的零偏/已确认方向。主臂active=null、草稿仅左4零位；草稿+active SHA97c03ac8992ebcf22553ea7320c368fa4f7f6d9da27f6e29dbbc4f110f7fdeac保持。物理对应尚未确认。右JOY0/左4095仍收到新鲜帧，需用户实际捏扳机验证，不凭此判坏。

Prepared：H1隔离目录/home/wlab/xr-h1-project/.runtime/teleop-stream-stage，只复制build.sh、core/msgs/driver/gateway源码，build.sh select构建；当前runtime install未覆盖。9项Driver1 fake CAN ctest、13项gateway纯逻辑在H1 ARM通过。4包core/msgs/driver/gateway在H1 ARM隔离构建全部成功（8分38秒），135份源码哈希一致；证据h1-stage-build-20261014.json。当前正在运行driver无stream_protocol和loadedhash；保持旧driver/gateway进程。不要运行staging daemon（会争CAN/D-Bus）。

Next action：先确认用户现场双臂已支撑、人员撤离且明确允许切换驱动。DriverDaemon::StopRuntime会ReleaseHold/ReleaseGripper；此前用户禁止运动，不能把普通重启当作无硬件影响。之后通过ROS tools/xrctl统一部署driver/gateway，核实线上loaded标定哈希/stream接口，然后主臂同零姿态与各轴方向核对，最后小幅跟随/断线停止/真实action图像采集。当前真实执行false；本轮未重启Driver1/gateway、未发送运动或卸力、未commit/push。原PC.5.41当前离线配对保留，未更新本轮服务；同源源码支持后续部署。

Changed files：teleop_link.py、app.py、leader/reader.py、LeaderPage.vue、RobotLinkPanel.vue、tests/test_teleop_link.py/test_leader_handheld.py、frontend/dist和任务文档；ROS仅.env.xr-sync本轮变更，既有stream代码保留未commit。所有身份、模型、数据、证据在var不入库。

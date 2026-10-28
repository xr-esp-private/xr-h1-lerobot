# Handoff: xr-h1-lerobot
Updated: 2026-10-15 by Codex
State: in-progress（真机跟随代码/服务/网页已就绪，实际运动效果待现场验收）
Plan: [live-leader-follow.md](live-leader-follow.md)
Progress: [progress.md](progress.md)

Current：trainer192.168.3.49/collector192.168.3.53，双端HTTP8092/TLS8094在线。用户已确认现场支撑，可以切换。xrctl lerobot stream-activate remote --supported已成功；同一driver/gateway已从当前ROS仓库正式发布到H1 /home/wlab/xr-h1-project/install，driver二进制SHA23677fe0b400593022cae4337770684011bfab14bcbc0fb84d39e61dc6a7d09c。原单元备份.runtime/stream-cutover-20261015。标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239保留，stream_protocol1，loaded hash匹配，14新鲜反馈，active_commands为空，单writer。collector allow_hardware_execution=true。

UI：示教页LeaderFollowPanel连接真机只读、明确确认后启动hardware/leader/record=false、常驻停止和日志，10/30/60秒默认30，速度.05rad/s约2.9deg/s。不录制不依赖相机。J7hold冻结会话起始整机位置。master active6b04b790d1824abc9a96e300c98380d2和草稿保持，12关节valid；左USB9.2右9.1。bundle index-eObZkAbY.js双端hash一致。

Verification：最终273平台pytest（含系统Python隔离回归）、Vue构建、10xrctl测试及连接/显式启动/停止browser fixture通过；真实browser连接后ready、无确认不可启动、确认后可启动，但没有点击启动、无POST、未创建真实会话。跨机6项readiness均true且motion_sent=false。

Next：用户现场在.49示教页连接真机→选10秒→确认并启动，轻拖核对实物方向/速度/停止。代理不自行启动验证运动，不能把界面就绪称为已验证实物跟随。若方向/零姿态不符先停止再修主臂适配。停止/反馈失效/TTL及J7保持软件已有覆盖。

Operational：stage/install为当前生产运行来源，勿删除。普通xrctl apply会渲染回主install，需先将新版本构建到主install避免回退。回滚先禁用collector硬件执行配置并重启平台，再现场支撑执行stream-rollback remote --supported。无commit/push。

Evidence：var/checks/customer-cpu/live-follow-{deploy,verify,activated,ready}-20261015.json；Windows visualization live-follow-{browser,online,ready-browser}.json。

Correction/latest fix：用户已自行尝试过hardware job813bfaf8ddc348a48e52adc8766160e0，collector session80adec1c922248669f0fe863ddbe7b4f FAILED/seq0/received0，原因bridge系统Python导入core触发httpx缺失。改用stdlib artifacts.safe_id（begin/finish），新增python -S隔离fakebackend测试，双端实际系统Python运行通过；sender改为显示远端具体detail。USB短暂掉线也已恢复，12轴valid，query_only/disable0。第一次ready browser超时后恢复重跑成功，真实页面确认后按钮enabled、无代理POST。硬件执行已启用但没有成功实物跟随证据，用户需重新点10秒验证。

Latest 2026-10-15：旧absolute模式96帧仅对齐超时，已上线relative默认从当前位置跟随，新增start_mode，固定偏移保存在job/result，不改标定。用户授权受限物理诊断：direct左J1 1deg往返实测0.81deg/返回0.15deg；同网页后台TLS+relative合成1deg输入测试jobde90d687e0a64af89636c6282d177610成功37帧0aligning，实测0.37deg/返回0.31deg，其他0.022deg，非专家数据，无录制。完整人工拖拽仍未验。
Important：用户要求当前ROS目录修改并部署，已完成tools/xrctl lerobot stream-publish remote --supported；139源文件SHA、4正式包构建/9ctest/13gateway通过，服务已运行正式install，已不依赖stage。替代上文旧stage说明；旧stream-rollback仅还原单位不足以还原已重建二进制，回旧版需备份包和单位一并恢复。正式备份.runtime/stream-install-before-publish-20261015，ROS验收.runtime/stream-publish-acceptance-20261015.json。273pytest通过，bundle index-eObZkAbY.js。证据physical-j1-result、relative-j1-{result,full}、relative-mode-deploy-20261015.json。

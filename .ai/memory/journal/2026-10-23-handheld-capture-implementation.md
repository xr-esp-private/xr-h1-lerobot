# 手柄连续采集实现与双端发布

- intent: 网页预设名称后，用手柄开始/结束多片段；声音仅提醒；本轮首次回零，片段间双方电机原位保持，同sid不退出；串口掉线播报；ACT学会夹爪开合。
- implementation: handheld_capture.py后台状态机及按键长按/消抖；capture_voice.py+12个离线WAV；leader/capture_hold.py仅J1–J6固定实测姿态，Reader单写者、增益渐变和健康守卫；homing控制令牌直接转交保持，无卸力空档。capture_generation隔离旧ROS帧，同会话保持零速度并续租。HandheldCapturePanel提供配置/试听/确认/停止全部。
- act: policy_schema.py定义14+2名称、反馈新鲜度和检查点校验；原始录制→专家验证→导出→ACT16维训练→保存处理器/worker→拆14轴和独立两爪流。旧14维兼容。夹爪有效性和年龄从Driver1桥接进入原始数据及推理；取图/缓存耗时会推进年龄，不补假反馈。
- pitfalls: JSON端点body需标dict；回零耗时超过原HTTP/bridge3秒，现用独立长超时；取消用同worker可见的文件，在每侧发出前后与轮询检查，任何异常逐侧Halt；故障原因必须同时走ROS/HTTPstop，避免先正常封存；断线lease需人工支撑清理才能重连；首帧等待和ready语音需响应STOPPING；旧worker/token不能污染新轮。
- verification: 平台344 pytest通过（含23新增专项）；Vue类型/构建通过；16维ACT合成两步CPU训练、重载shape[2,16]；独立确定性checkpoint fixture实时worker[4,16]验证两爪顺序。两轮独立复核：采集控制pass-with-notes，ACT pass，剩余均现场物理验收。
- deployment: trainer192.168.3.49、collector192.168.3.23；通过xrctl统一服务管理实现仅切换平台，不重启底层driver/gateway。各36个源/静态/音频文件SHA全部一致，备份var/deploy/handheld-capture-20261023/backup。修正collector host旧.22为.23，mDNS与trainer配对地址已自愈，两端discovery_error=null。camera_ros_feed=true。
- online-check: 双端health正常，collector active_id=null、两爪valid=true且反馈新鲜；trainer leader.valid=true、左右JOY标定启用，旧USB连接以query_only恢复，disable/home_enable/home_position均未发送；采集enabled=false。真实网页新面板可见、语音试听播放成功，现场确认复选框保持未选。
- evidence: var/checks/handheld-capture-20261023/{manifest.json,live-verification.json,*-before.json}；var/checks/act-gripper-1792722877229486299/result.json；界面截图C:/Users/ceoifung/.codex/visualizations/2026/10/23/01a16665-27b6-7562-a215-52c1aedf871b/handheld-capture.png。
- next: 现场核对实体键/极性与声音可听性，持续托住，以首次5°/s准备确认保持/卸力，再连续三段同sid验收；随后取回、导出ACT训练与真实抓放验证。保持非机械刹车，掉线侧不能保证受力。本轮无实物运动/无commit/push。

distilled: 2026-10-23（入口、操作指南与边界已同步code-map/active）

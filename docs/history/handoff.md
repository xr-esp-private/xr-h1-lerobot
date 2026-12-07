> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 最新交接：双端网页与完整首次标定（2026-10-16）

最新追加：名称“训练与示教”，trainer设备TAB取消、3工程诊断入口移除，统一整机→模型版本→部署；策略测试收高级。左USB原口重插后反馈恢复，标定未丢；假未标定提示与paired trainer安装403已修。316pytest/构建/浏览器/线上只读复验通过，双端bundle index-CjHWFjoQ.js（以此替代以下旧bundle）。当前只有样例模型，真实训练闭环仍待现场。

最新追加：示教回零默认/上限10°/s，保留低速；49相关pytest与线上预览通过，双端bundle index-BMfeGAIa.js，实物新速度未自动执行。见docs/leader-return-zero.md。

State: 双端已部署，线上只读浏览器复验通过；trainer192.168.3.49、collector192.168.3.195。

工作台直接连接左右USB与整机；首次向导零位→关节方向→夹爪张合→保存，同向导可仅重测夹爪。连续段/恢复/失败状态与单侧配置保留修复，整机监控跨页可停止。305pytest、Vue与完整14轴/连续片段fixture通过。原左右只查询连接恢复valid=true；标定、映射、身份与整机合同保持，无自动动作。最终bundle index-rFYMD9pk.js；实施/备份与限制见[ui-implementation-20261016.md](ui-implementation-20261016.md)。

真实素材录→取回→导出→训练→安装仍待现场，左JOY/左夹爪硬件问题未修复。以下为历史交接，不覆盖最新active与实施文档。

---

# Handoff: 双臂实时跟随修复与上下文初始化
Updated: 2026-10-15 by Codex
State: deployed / physical-acceptance-pending
Plan: [rt-follow-fix.md](rt-follow-fix.md)
Progress: [progress.md](progress.md)

当前trainer192.168.3.49、collector192.168.3.53，HTTP8092/设备TLS8094。已正式部署wire_version2 UInt8压缩签名协议、非录制source内存会话/后台审计、40ms授权目标插补、新鲜推进ACK判断、实际接收率/延迟UI；DriverCore状态锁/时钟竞争修复已正式发布。绝对逻辑角、原速+continuous、J7 hold保持，无额外网页速度/总时长限制。单CAN writer及标定/限位/温度力矩/TTL/停止保持。

当前bundle index-DI9lg-9s.js SHA f206cfbfed6a88d3aabadb966069be1ef29f0ce001c3b29690a2acc0db90de6f；native SHA 6f961c1aefa3f602f4d68d8fecb7a1e89e16d01e0ec089c903e4c26155fc7f7f，路径/home/wlab/xr-h1-project/install。部署与全部正式服务active已核对；原H1标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239、主臂active6b04b790d1824abc9a96e300c98380d2保留。左USB9.2/ACM1、右9.1/ACM0 query_only已连接，valid=true，disable0。末次臂活动槽均空。

验证：293平台pytest、Vue构建/fixture/真实GET-only网页ready、9native本地/H1正式（assert启用）通过。真实跨机FakeDriver完整双臂报文65秒3250帧发布49.64Hz/接收42.38Hz，ACK中位38.06ms/最大间隙351.54ms，Stop成功；150帧断流EXPIRED成功，伪造/重放忽略，无数据集。旧实现并发负反馈年龄回归失败，修复后通过。完整证据var/checks/customer-cpu/rt-follow-acceptance-20261015.json；ROS同名.runtime证据。

遗留：用户硬件会话91ca8b...在竞争补丁前driver_ended_or_state_stale结束，失败瞬时状态未保留，不能确认该次就是竞争；最新驱动后实物双臂跟随/停止/手感仍待现场复测。无线有偶发长ACK间隙，软件压测不是实物性能证明。录制同步写盘路径未做本次性能验收。代理本轮没有自动启动真实运动。

备份：/home/wlab/xr-h1-project/.runtime/stream-install-before-publish-20261015T080441Z；两端platform var/deploy-backups/before-rt-20261015T071836Z（H1）/before-rt-20261015T071938Z（trainer）。网络省电原值见wifi-power-20261015.json。回退须匹配wire2双端与native，不能只还原服务单位。用户此前已授权上线；旧自动审批拒绝不再是当前阻塞。

用户最新要求以code-compass初始化本项目：AGENTS既有规则保留，仅追加路由；.ai/index/code-map.md与.ai/memory/active.md作为冷启动入口，记忆/规则不含密码、令牌、模型或数据。尚未commit/push，父工作空间Git仍将本目录整体列为未跟踪，勿声称已提交。

## 2026-10-16 最新补充：回零启动超速

16:40用户10°/s双臂回零启动约0.413秒后左侧超实测20°/s保护，双侧确认卸力。已上线1秒缓加速与轴/速度/phase故障快照，保护阈值和即时检查保持；319pytest及独立复核通过。当前USB仅查询、反馈/零位有效，无自动回零或跟随。先现场托住并确认5°/s，再验10°/s；若再失败读取home.fault，禁止因本次信息不足提高阈值。物理根因及改动效果未确认。见journal/2026-10-16-home-startup-overspeed.md和var/checks/home-startup-20261016.json。

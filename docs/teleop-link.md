# 遥操笔记本与在线H1连接
Status: in-progress
Updated: 2026-10-14

用户提供H1新地址192.168.3.32，要求打通.29遥操输入与整机双臂。保留此前禁止运动；本轮以真实输入跨机到达、反馈回读和坐标/驱动就绪诊断为验收，实际跟随另需现场核对。

| ID | 验收 |
| --- | --- |
| TL1 | 核对SSH为原H1、更新.env.xr-sync与H1公告地址；保留身份/模型/数据/标定 |
| TL2 | .29 trainer与.32 collector证书绑定配对，双向在线 |
| TL3 | 网页只读联调将真实14维官方输入发至H1，回显输入及14维实测逻辑角、方向/零位；无任何使能/回零/运动调用 |
| TL4 | 未标定不生成目标，旧驱动无stream能力/加载哈希则明确显示，不能声称真实跟随可用 |
| TL5 | 测试角色/坏数据/陈旧/缺反馈/无隐式转换，双端部署哈希与真实网页验证 |

实现：独立teleop_link.py和RobotLinkPanel.vue，复用已配对TLS通道。H1只调用driver_bridge snapshot（GetState），不创建执行会话。没有active主臂标定时目标为null，不复制H1电机零偏为主臂零偏。TL1–5完成后仍需主臂零姿态/方向物理对应，以及新driver/gateway部署和现场跟随验收。

## 当前证据

- .32 SSH ED25519与原.5.47一致；.env.xr-sync和H1平台公告已改新地址；两端身份/标定未更换。
- .29↔.32配对在线；真实14维原始输入经teleop/inspect回显哈希核对，H1返回14个新鲜逻辑反馈。主臂active=null，target=null；H1标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239保持。
- 网络模拟任务b3a5e308cf584bf59455e30c22f15e13成功20帧、STOPPED/EXPIRED，simulation/execution=false。输入和反馈快照成功不等于实时控制性能达标，现场时序仍需验证。
- 209平台pytest（新增19项联调测试和1项JOY测试），Vue类型/构建通过；两端HTTP index-CsdYOeXq.js SHA957978c3bf878da0c2378c6105e7acbac5ba4562947c361743949c9900deb799一致。
- Playwright+Edge真实网页14行对照、未标定录制按钮可用、高级区默认收起、右JOY0已收到；无pageerror/无网页POST。
- 新driver/gateway源码复制到H1独立.runtime/teleop-stream-stage并按build.sh select构建；未切换现有install或重启驱动。原因：DriverDaemon::StopRuntime会ReleaseHold/ReleaseGripper，用户禁止运动期间不可通过升级让当前臂意外卸力。

证据位于var/checks/customer-cpu/teleop-{live,deployment}-20261014.json和本线程teleop-browser.json。主臂草稿与active SHA97c03ac8992ebcf22553ea7320c368fa4f7f6d9da27f6e29dbbc4f110f7fdeac保持。真实执行仍false，固定USB/手持查询恢复，disable=0。不commit/push。

隔离构建最终结果：4包（core/msgs/driver/gateway）8分38秒全部成功，135份staging源码哈希与本地相等；ARM driver二进制SHA 23677fe0b400593022cae4337770684011bfab14bcbc0fb84d39e61dc6a7d09c。9项driver ctest和13项gateway测试通过；线上driver保持旧版、14反馈有效、H1标定哈希不变。证据h1-stage-build-20261014.json。TL1–5只读链路验收已完成，真实运动准备仍OPEN。

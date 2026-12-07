> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 示教控制HTTP响应中断（2026-11-05）

现场为示教机192.168.3.29→H1 192.168.3.21，任务648731f631914cb99e46fc3a929e2208，会话6ac5d9c21bd244c280bce4796ab4aa57。北京时间10:19:25因capture_fault:Server disconnected without sending a response.结束，随后sender报告执行会话FAILED。这是采集控制器触发的终止，不能倒因为H1首先崩溃。

证据：两端平台NRestarts=0；trainer原PID9072、collector2032、driver1251，H1服务从11月4日运行至事件后。ROS日志在终止前仍有目标/确认；最终接收seq23136。动作流走ROS2，但会话管理、保持/恢复、片段启停仍有HTTP请求。HTTP响应前关闭异常未被PeerTarget.call的原ConnectError/ConnectTimeout恢复处理覆盖，原始异常冒泡后触发HandheldCapture.fault，主动停止整轮。旧日志缺请求路径与完整异常栈，无法确定此次具体是哪个控制请求，也不能将TCP关闭的根本诱因直接归为无线或keepalive。H1内核10:19:23有无线扫描日志，仅时间相关，不作为因果结论。

前5条a951cf7f...、743bedf6...、4decb27b...、08ea2850...、08a42326...分别100/150/101/127/168帧，均SEALED且quality.errors为空。第6条5d783508...为46帧，quality含本次故障且任务FAILED，属于异常中断保留数据，不当作完整成功示教。未修改或删除任何片段。

修复只改follow_sender.PeerTarget.call：GET以及follow-sessions/{sid}/{recording,capture-control}携非空event_id的去重操作，遇RemoteProtocolError/ReadError最多共请求3次，并保留原event_id/body。collector既有capture_events去重先于动作，可核对响应丢失后的既有结果；非白名单POST不重放，结果不确定与重试耗尽转为含请求路径的中文错误；HTTP拒绝仍立即报错。未对任意运动指令进行盲重放，没有无限重试或自动新开会话。

157回归通过（含10项新HTTP恢复检查及现有真实Execution去重/采集编排测试），Reviewer未发现阻塞。确认trainer DISABLED/RELEASED且无活动job后，仅部署trainer follow_sender.py；旧文件备份/home/wlab/deploy-backups/xr-h1-lerobot/20261105T022459Z-http-response/follow_sender.py。重启原trainer用户平台、原绑定双USB按query_only重连，文件SHA055176961f47d78f466f20736eaa76a64c8a98ebb5c65161b975c9af56847da6匹配。只读联调两次network/ROS/feedback/target全true，无blockers，execution=false/motion_sent=false。未重启H1驱动或相机、未启动录制或真实动作。

证据var/checks/http-response-deployment-20261105.{json,log}及peer-response-recovery-tests-20261105.log。本次软件及部署验证完成，长时间现场采集效果待用户确认；此修复不能保证所有底层网络问题都已消除。

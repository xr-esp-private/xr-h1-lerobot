# 首次回零后卸力并跟随调整

- intent: 用户指出滚轮未知且不能在示教臂受力锁定时调整整机手腕；要求首次准备回零后直接卸力并跟随调整，按键只启动录制，不能因J7/双方姿态差拦截。
- finding: 旧现场11:43:45回零SUCCEEDED，实际处于HELD/HOLDING；J7差41.8°/22.4°被record_start门槛阻拦，home进度错误回写为56%。证据var/checks/capture-home-diagnosis-20261023/snapshot.json。
- change: 首次回零/建立同sid后，支撑语音→卸力→恢复跟随→调整语音→ADJUSTING；此阶段不录片段。首次开始仅开录制，后续HOLDING开始仍支撑提醒后卸力恢复；不再前置姿态差门槛。
- boundary: collector仅continuous/source/leader手柄会话取消resume姿态比较，仍验证新鲜反馈与TTL；其他模式保持门槛，正常目标限位/版本/反馈合同/故障和代次隔离保留。初始J1–J6回零一致性仍核对；J7不做准备/开始门槛。
- ui-voice: 明确“回零并跟随”“跟随调整中”及持续支撑确认；新增离线adjusting.wav。不录音。
- progress: home保持移交完成时每侧progress=100，避免终态聚合覆盖为56%。
- verification: 27专项、全量349pytest与Vue构建通过；独立Reviewer进行中。11文件双端已暂存并验证SHA，尚未激活。
- operations: 线上旧会话仍HELD，不能自动停止/重启；完成所有验证和远端暂存后再请求用户现场托住并结束本轮。
- pitfalls: 之前仅免除首次J7检查，仍在按开始和整机resume双处拦截；必须沿全流程排除，不能只改错误文字。
- status: deployed / ready-for-onsite-test

- live-note: 等待复核期间，旧线上会话因ROS2 ACK年龄1.308s超过1.3s保护退出；本地保持仍HELD，没有自动卸力/重启。此故障发生在旧版本、与尚未激活的新代码无关，ACK可靠性留作现场观察。

## 复核与上线
- Reviewer pass，无新增P0/P1/P2阻断；独立27专项复跑通过，主任务全量349pytest及Vue构建通过。
- 用户明确确认已托住并可重启。发布整机后，训练端活动保持检查仍拒绝；依照本次支撑授权补执行supported disable，确认DISABLED/RELEASED后再发布训练端，没有绕过活动门禁。
- 两端11文件源码及HTTP静态SHA一致，bundle index-BFTC4RyU.js；新adjusting.wav存在且voice.available=true，原左右USB仅查询连接恢复，leader.valid=true，整机无活动会话。
- 新版本未自动回零/跟随/录制；下一步由操作者显式启用，验首次卸力跟随调整及至少两段同sid采集。旧历史回零56%记录保留；新回零完成状态测试为100%。
- 证据var/checks/handheld-free-adjust-20261023/live-verification.json，备份两端var/deploy/handheld-free-adjust-20261023/backup。
distilled: 2026-10-28

# 示教端连接真机并跟随（不录制）
Status: in-progress
Updated: 2026-10-15

用户要求在示教页连接真机并启动双臂跟随，本期不录制。
AC1：显式连接只读核对身份/反馈/标定/stream能力；显式确认启动后发送已适配J1–J6，J7冻结会话起始位置。
AC2：record=false不依赖相机，不创建录制任务或数据集；停止入口常驻，服务/源/网络失效结束会话，无自动重启。
AC3：同一Driver1服务升级，保留标定/单CAN写者；隔离包和回滚准备完成后，现场双臂支撑并明确确认才执行切换（旧StopRuntime退出会ReleaseHold）。
AC4：后端/前端fixture验证，双端部署源码与HTTP产物核对；不主动启动真实跟随，不commit/push。

## 当前结果
2026-10-15：示教页新增LeaderFollowPanel，连接真机只GET；明确勾选现场对应关系后启动hardware/leader/record=false，默认30秒，可选10/60秒，约2.9°/秒；停止按钮常驻，日志弹窗可看。后台不录制时读取follow-driver-state而不访问相机，创建前再次检查取消。271pytest通过，Vue构建通过，10项xrctl测试通过；浏览器fixture连接/禁止未就绪启动/显式启动/停止通过，全部运动请求仅fixture。真实页面连接GET-only通过，start按驱动未就绪禁用，无POST。双端HTTP index-BA5fdTJ4.js与本地哈希一致。

xrctl lerobot stream-plan remote已验证已构建二进制SHA23677fe0b400593022cae4337770684011bfab14bcbc0fb84d39e61dc6a7d09c与标定SHA270f655a34036c5e53b811b66250115624786aba8a5e3420b5b108a2d043d239。新增stream-activate/stream-rollback必须--supported；仅切换原driver/gateway单元到已隔离验证的install，备份原单元，保留标定。未执行切换，未开启allow_hardware_execution，未创建真实会话。

下一步：用户确认现场双臂支撑并让开后，执行tools/xrctl lerobot stream-activate remote --supported，核对服务/stream_protocol=1/加载标定hash/fresh14反馈/唯一CAN写者。成功后才将collector config/local.json allow_hardware_execution设true并通过xrctl lerobot restart remote重启独立平台；复核只读连接，用户自己点网页确认并启动10秒验证。未收到现场确认前保持当前运行版本。切换失败恢复备份单元；仍须保持禁止自动运动。

## 2026-10-15 现场确认后激活
用户明确回复“可以了”，现场支撑/让开已获确认。执行xrctl lerobot stream-activate remote --supported成功，同一driver/gateway运行隔离install，原单元备份保持。Driver1 stream_protocol=1，loaded calibration SHA与磁盘合同一致，14fresh反馈、active_commands两侧null，单driver PID。collector allow_hardware_execution=true并经xrctl重启独立平台。trainer逻辑12轴valid，跨机network_verified/feedback_ready/target_ready/stream_ready/loaded_calibration_matches/hardware_enabled均true、motion_sent=false。
真实网页GET连接后显示就绪，未确认时禁止启动，勾选后按钮可用；没有点击启动，没有运动POST。代码/服务/网页准备已完成，实际跟随效果待用户点10秒现场验收。证据live-follow-{activated,ready}-20261015.json和Windows live-follow-ready-browser.json。
注意运行时指向.runtime/teleop-stream-stage/install，目录须保留；普通xrctl apply重渲染单元到主install前需将连续跟随版本构建到主install，否则会回退接口。回滚需先关闭collector硬件执行配置，再在现场支撑条件下执行stream-rollback remote --supported。

### 激活后的修复
用户首次现场启动返回409，实际原因是bridge system Python导入core→httpx缺失；改为stdlib artifacts.safe_id并双端部署，python -S fake-backend覆盖snapshot/begin/update/finish通过。sender已透传具体错误，用户失败session seq0，不等于跟随跑通。USB临时掉线后按原绑定恢复，最终真实网页ready+确认按钮可用验证通过。实际跟随与方向效果仍待用户再次启动，不由代理自动重试。

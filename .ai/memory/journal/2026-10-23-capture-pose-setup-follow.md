# 跟随调姿后记录起始姿态

- intent: 用户指出未驱动整机无法判断初始位置是否合适，要求先跟随调姿再记录起点。
- pitfalls: 上版把已保存起点作为进入全部跟随的前置条件，导致首次配置死循环；不能仅让用户盲摆示教臂。
- change: 显式进入设置起点的跟随模式，不要求已有姿态；同sid不录制调姿，记录键先定住示教源、等待整机跟到位再双方保持并保存实际姿态，然后进入HOLDING可开录。
- status: deployed / ready-for-onsite-test
- verification: 365完整pytest、Vue类型检查/构建通过；独立Reviewer pass-with-notes，43专项独立复跑，无P0/P1；P2建议以后增加稳定窗口抖动的确定性时钟测试。

- safety: 旧disabled/FAULT盲存接口和手柄监听移除；仅本轮ADJUSTING可保存，不接受外部角度。先本地保持并等待整机J1–J6误差<.035rad持续0.3秒，再远端保持，复核本轮持有租约后保存实际14轴及示教12轴；不因J7误差拦截，调姿不创建片段。
- deployment: 双端确认无活动会话且示教仅查询后，经统一平台服务停止/发布/启动，28文件SHA及HTTP资源校验一致，bundle index-GQ5KorLB.js。没有重启Driver1或自动实物动作；左右USB仅查询恢复，DISABLED/RELEASED、未记录起点。
- evidence: var/checks/capture-pose-setup-20261023/live-verification.json；双端备份var/deploy/capture-pose-setup-20261023/backup。setup/adjusting提示按原离线压扩限峰方案生成，support改为跟随期间不得离开；声音available=true、playback_only=true。
- next: 用户托住并显式进入跟随调姿，看整机及画面摆姿态，左3保存保持后直接左2开录；现场验右2保存后双方返回和下一段同sid。

- browser: 已读线上DOM，确认“尚未记录”时显示跟随调姿入口和已存起点入口，提示和左3/左2/右2正确；未点击实物操作。浏览器自动截图/键盘滚动接口超时，截图未取得；不将DOM静态核对当成真实运动验收。
distilled: 2026-10-28

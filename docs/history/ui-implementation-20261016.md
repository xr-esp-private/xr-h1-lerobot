> 历史记录：本文保留当时的设计、排查或验收背景，不作为当前安装和操作说明。当前入口见 [文档索引](../README.md)。

# 双端界面与夹爪标定更新（2026-10-16）

状态：已部署trainer192.168.3.49与collector192.168.3.195，线上只读浏览器复验通过。由用户批准docs/ui-review-20261016.md的方案并追加夹爪标定优化。

## 界面与流程

- PC默认进入示教工作台，主跟随/片段录制置顶。工作台直接提供左右USB连接和首次完整标定；J7/回零/版本维护归工作台折叠区；RAW/角度对照/原始输入记录/软件模拟归诊断。
- H1默认运行监控；显示当前执行来源、目的、录制/封存/保存/失败状态。运行监控跨页常驻，保留停止入口；移除collector训练表单导航。
- 数据中心统一回看与传输，PC远端按钮改为“取回PC”；LeRobot导出迁到本机数据中心，成功可进入训练。训练默认ACT基线，环境样例迁诊断。
- 模型策略试跑迁模型页；leader日常真机入口唯一化。模型部署顺序为传输校验完成后安装，分阶段显示结果，不自动执行。
- 片段完成后可开始下一段；刷新恢复后台会话目的、目标、活动录制/封存；录制中停止跟随仍跟踪保存结果。保存失败不再显示成功；示教回零超时不再显示完成。
- 整机监控接口显式白名单输出，不暴露ROS签名密钥；修复原片段录制代理白名单的三段路径判断，新增只读会话代理用于恢复。

## 夹爪标定

- 按用户最终纠正，夹爪作为完整首次向导第三步（零位→方向→夹爪→保存），左右分卡：松开扳机采张开位置→按到底采闭合位置→百分比预览→保存并启用，或保存为停用；同向导提供仅重测夹爪快捷入口。
- 必须新鲜合法JOY反馈才能采集，输入0合法；支持正反行程，两个端点间隔至少64；输入不变化/缺反馈有就地提示。
- 跟随/回零/原始输入录制中锁定配置并解释原因；预览与保存不会驱动夹爪，映射对下一次跟随生效。
- 修复后端单侧保存覆盖另一侧；停用保留已存端点，未启用时也可保存新合法端点；关节/J7映射仍保留夹爪配置。

## 验证与发布

- 全套平台pytest：305 passed。Vue类型检查与生产构建通过。
- 隔离浏览器fixture：连续3段、刷新录制恢复、切页保留、失败显示、录制中停止后封存、单侧夹爪保存、过期采集禁用、数据页隐藏工作台、collector跨页停止、policy进入示教页停止；桌面1366×768与窄屏390px截图。
- 独立Reviewer第一轮提出停用端点丢失、collector跨页停止、policy停止、封存状态4项；全部修复后复核pass。Scout额外发现录制代理路径、Fragment v-show与停止后片段显示，均修复并补验证。
- 发布前两端无活动任务，示教双USB断开，整机driver active_id为空；备份两端var/deploy-backups/ui-20261016T063458Z/source-web.tar.gz。
- collector经相邻tools/xrctl lerobot apply remote；trainer同步本次源码/前端并用tools/service.py restart。未重启Driver1、未修改标定/身份/模型/数据，第一轮保持USB断开；修正版按发布前原绑定恢复左右只查询连接，未触发运动/卸力/回零。
- 两端25个相关源码/静态文件SHA一致，HTTP bundle `/assets/index-rFYMD9pk.js`，SHA256 `51fc0f8cdeecbf0ccf1d3cc2fbe64ed9eec40288229de80d5668abba792d82dc`；设备身份、示教标定/映射哈希与整机合同保持。
- 线上浏览器：默认工作台、独立夹爪标定、数据中心导出与整机运行监控通过；所有非GET请求拦截，0 POST、0 pageerror。
- 本机证据：var/checks/ui-deploy-20261016.json；Windows本任务visualizations目录check-ui.cjs、ui-fixture-results.json、check-online-ui.cjs、online-ui-results.json及截图。凭据未写入项目文件。

剩余：真实至少2段素材的取回→导出→训练→安装及模型效果验收仍待现场；左JOY/夹爪硬件问题仍待处理。此次未自动执行实物验收、未commit/push。

## 用户反馈后的修正版

用户指出初稿将工作台连接与首次夹爪标定拆散，已改为工作台直接连接左右示教臂，首次向导依次执行零位、14轴方向、夹爪张合、保存适配；仅夹爪重测复用同向导，未保存修改、保存失败、配置重读失败均阻止继续，失败仍可关闭/重试。完整14轴隔离fixture和原录制fixture通过，线上只读复验0POST/0pageerror。

修正版备份两端var/deploy-backups/onboarding-20261016T064857Z/frontend.tar.gz；证据var/checks/onboarding-deploy-20261016.json。原左右USB只查询连接恢复后valid=true，标定/映射哈希保持。新增本任务visualizations/check-onboarding.cjs、onboarding-results.json及onboarding-gripper.png。

## 最新收敛：反馈诊断、设备名称与统一模型部署

- 用户跟随中左侧J1–J7整路反馈中断，串口打开但无回包；原标定及绑定仍匹配。软件重开无效，用户将左USB重新插回原口后恢复。具体电气原因未确定，不能宣称硬件永久修复。
- reader独立报告calibration_ready和具体侧/轴反馈原因；映射/跟随报同一原因，未收到完整输入时只返回本地诊断；现场确认为warnings，不误报未标定。反馈恢复只GET重检，不自动恢复动作。修复同值watch清确认及缺反馈响应须设备身份白名单的问题。
- trainer“设备与标定”TAB取消，回零/J7/版本维护/配对并入工作台折叠区；“示教原始输入记录”“无示教臂联调”“训练环境验收”移出网页，后台测试能力保留。
- 设备名持久改为“训练与示教”，H1同device_id的peer/discovered显示名同步，身份、证书指纹、配对与标定不变。
- 模型页采用统一整机→训练版本→部署表单，版本表显示类型、时间和来源；高级输出检查/SmolVLA策略试跑默认折叠，明确真机模式会运动。
- 修复跨机安装原admin依赖导致403：collector允许本机admin及paired trainer安装/读取，回滚仍admin；模型/标定/哈希/schema校验不变。TLS角色测试及样例不兼容拒绝回归通过。
- 全套316pytest、Vue build、完整14轴、连续片段/恢复及统一部署浏览器fixture通过，独立复核pass。线上GET-only 0POST/0pageerror，真实proxy安装状态GET200；没有实际传输/安装模型或策略运动。
- 最终双端58源/静态SHA一致，bundle index-CjHWFjoQ.js / SHA823dd496b1da867924abdd80f342dfca13a98871857663e23e837eb79bf62843。
- 证据var/checks/models-ui-20261016.json及feedback-ui-20261016.json；两端备份var/deploy-backups/models-ui-20261016T074436Z/source-web.tar.gz，trainer另保留原local-config.json。本任务visualizations新增check-models.cjs/models-fixture-results.json/online-models-unified.png。
- 当前线上模型都是环境验收样例；真实专家素材录制→取回→导出→训练→部署及效果仍待现场。无commit/push。

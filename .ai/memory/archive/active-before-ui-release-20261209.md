# Active Context

- current: 2026-12-09 示教臂连接紧凑行、已绑定串口默认选择、真实反馈状态及不可用原因；保持左右手动连接，完成后直接更新本地8092。
- status: awaiting-confirmation；紧凑连接区已部署本地8092，build、7项选口/状态单测、17项浏览器验证、58项相关回归及独立review通过；待用户查看效果。
- authorization: 用户要求修改窗口布局并审查更新手柄提示；仅本地修改和隔离验证，不推送、不重启现场服务、不发实机动作。
- installation-confirmed: 用户明确回复v0.2.2在3.12“安装成功，可以打开”；此项已记录journal/progress。数据保留逐项效果未独立确认。
- download: install.sh内嵌标准库下载器，无额外bootstrap依赖。并行安装包前64KiB测速direct/GHFast/GH-Proxy，单路8秒，按有效下载速度排序；网络/低速/HTML/校验失败切下一通道。
- trust: 版本和asset/SHA256SUMS的SHA256摘要仅直连GitHub官方API；镜像清单自身、清单条目、资产字节均须匹配官方摘要。官方元数据缺失或全部通道失败在停服前退出；未验证probe不执行，仅作测速。
- options: --direct仅直连；--github-proxy指定HTTPS代理与direct测速；--local不访问网络。入口脚本本身可经镜像取得，内部测速须在脚本启动后。
- testing: bootstrap20项含选择/失败/损坏/伪造engine+sums拒绝；发布相关加runtime-env共80项通过，bash语法/diff通过。3.12临时下载段已验证原v0.2.2包，未执行engine；Range测速+官方摘要版已在3.12 temp重测通过：direct测得81.9KiB/s但正式请求失败后切gh-proxy完成，hash与原包一致；失败通道后续降为备用。
- deployment: 当前开发main；现场3.204~/xr-h1-lerobot-run，3.12用户xrrobot。整机原厂驱动不改；无自动USB连接、补偿、回零或运动。凭据不记文件。
- pending-field: USB网页左右绑定、换口调姿保存、高速反向跟随效果尚未由用户确认；不能用软件发布完成替代实机结论。
- history: 本次之前的完整上下文见archive/active-before-mirror-download-20261208.md；既有v0.2.0/0.2.1/0.2.2发布及现场证据保留，不重做已完成工作。

- release-v0.2.3: main源码7294cc6c7d8a0d60b630d7990bc713b856f508ce，Actions47973315308成功。latest=v0.2.3且draft/prerelease=false；3.12从GHFast公开latest取入口，与官方asset digest一致，实际新版下载段选择direct(60.6KiB/s vs gh-proxy51.3/ghfast43.4)，完成engine/包/清单独立校验；126条目，public SHA256=a05c20a142eb624ab642a5a398d0f6726d6d8bbd841fad30bbbfc54e9eae5f45，receipt标签/commit正确，var/local.json/环境/course/依赖缓存/密钥条目0。仅temp下载和解包审计，不执行engine、不停服、不操作硬件。证据var/checks/stable-release-v0.2.3/{verification.json,published-remote-download.log}。本功能未获用户体验确认，不写镜像功能journal/progress。

- button-motion-authorization: 用户要求每个运动动作自由选择手柄侧及按键，长按持续发送，左右=原地转向；单条切换一个指定键交替左臂/右臂。仅代码和离线/隔离验证，不授权自动实机运动或现场服务重启。升级镜像体验仍待用户确认。

- button-motion-implementation: handheld_buttons.py做选侧绑定/冲突与.3s长按释放基线；handheld_base.py独立20ms线程，IPC续租至少10Hz、ROS输出5–20Hz分离，capture锁只取快照，IO不阻塞手臂channel，token/sid双检查，end/fault先禁用再stop屏障。wired_base.py在原有worker发布/cmd_vel，独立输入/packet/lease TTL与序号，主动3零速、无订阅保留pending补零、完成及让权清pending不干扰后续控制者。旧无side的toggle默认left兼容，单键先保持前一侧再释放另一侧；single-arm范围只切本侧保持/卸力。默认底盘4键均不绑定。
- button-motion-ui: 手柄侧+方向键逐功能配置，速度/频率可调，按所选侧校准换算；真实本地API保存right标定up4/right1等并重载回显正确。预览18092使用独立var、lifespan off、禁止其他POST、硬件开关false；未启动ROS/USB/运动。证据var/checks/handheld-base-20261208/，本地预览进程已停止。镜像下载效果仍待用户确认。

- button-motion-final-checks: 独立review最终通过；新增base异常停止时零速publish失败捕获回执并保留pending重试，不打断arm worker。命令QoS为reliable/volatile/depth1、lifespan.2s，避免缓存旧速度。真实浏览器保存并重载已通过左右不同校准，390/1440无横向溢出，操作按钮固定可见；preview-only API白名单且lifespan关闭，硬件开关false。底盘实际停稳无原厂ACK，文档明确只代表本机ROS发布；未发真机动作。待干净检出与v0.2.4正式发布。

- release-v0.2.4: 源码2c800b1666663413cf7c759d2316553aec243838已推送main，Actions48010110116成功；latest=v0.2.4，draft/prerelease=false。公开GHFast入口hash与官方一致，测速选择GHFast44.3KiB/s，engine/包/清单独立官方摘要匹配；129文件，public SHA256=2d06e9c7cd1632b99455887e05677b33aa4c602ca69b7b251c4734f6b04304dc，receipt标签/commit正确，var/local.json/环境/course/依赖缓存/密钥条目0。证据var/checks/stable-release-v0.2.4/verification.json及handheld-base-20261208/ui-verification.json。只做离线/本地隔离预览与公开下载，不执行安装、不重启现场、不发硬件命令；新功能不写journal/progress，待用户反馈。

- mapping-layout-implementation: HandheldCapturePanel.vue 原生dialog最大1240px，采集功能/整机运动宽屏双栏、880px以下堆叠，固定底栏；取消/Esc/关闭恢复草稿，保存期间禁改配置。提示按实际侧/标定方向显示，纠正双臂交替切换、单臂卸力/保持及活动侧手柄限制的旧说明，新增长按运动说明；未改后端动作逻辑。
- mapping-layout-verification: var/checks/handheld-layout-20261208/ 保存截图、verification.json与completion-audit.json；1440/1024/390无横向溢出，真实隔离API保存/冲突/延迟锁定/刷新回显及5组状态提示通过，无硬件POST，预览进程已停止。前端build通过，现有21项测试通过，transfer-tasks.test.mjs既有引用缺失文件失败（HEAD亦缺源文件）。未commit/push、未部署或重启现场，不写journal/progress。

- handheld-guide-audit: 根据用户旧版截图补查；连接/新鲜反馈及完整标定优先提示，默认方向图不作为操作指引；未回作业姿态、轨迹测试、联动HOME不高亮采集键；图示与原始信号灯按activeHigh显示，防止按下为0时反显。新增8项浏览器边界检查、build及独立review通过，最新verification.json为24项；未推送或部署，等待用户效果反馈，不写journal/progress。

- diagram-direct-update: GripDiagram新增可选annotated图内引线标注及短状态/长按提示；采集主图按status.config实际绑定、配置弹窗按草稿；开始/记录/结束按状态高亮、底盘可用键绿色及发送中状态，单臂/旧toggle/混合极性兼容。删除control-guide列表及其样式。后端仅额外公开switching/worker_busy，避免自动流程误标可用。
- diagram-direct-evidence: var/checks/handheld-layout-20261208/diagram-{verification,completion}.json及diagram-{adjusting,motion,mobile}.png；24项浏览器检查、125项handheld_capture/base回归、vue-tsc/Vite及独立review通过。仅隔离本机API/假状态，无硬件请求，预览进程已停止；未commit/push、未部署、未写journal/progress。

- local-preview-8092: 2026-12-09 用户要求本地部署并明确指定8092；原WSL xr-lerobot旧版本服务已停，原安装/数据未改。90-local-ui-preview.conf覆盖同名用户服务，以当前工作区代码+frontend/dist启动var/local-ui-preview/local_ui.py，root数据独立，lifespan off，仅放行按键configure写操作，无USB/ROS/运动操作。Windows http://localhost:8092 返回200，真实整页浏览器确认双栏弹窗/两路annotated图正常且无JS错误；旧unit备份var/local-ui-preview/old-service-unit.txt。隐藏Windows wsl.exe sleep infinity保持WSL运行（PID27840）。未推送，未部署远程示教机。

- camera-grip-layout: CaptureCameraPreview三路等宽同排，按已选相机数铺满，点击原生dialog放大且暂停对应缩略流，关闭恢复；手机单列。annotated手柄viewBox由320高压为244，上下裁留白、握把82→40，按键/标注位置字号保持。移除重复底部警告，保留顶部状态与短标定徽标；旧标定图不变。
- camera-grip-evidence: var/local-ui-preview/layout-verification.json及layout-{2058,1440,1024,390}.png；实际8092验证9项含等宽/等高、放大/Esc、1/2/3相机、图内标注边界/字号、映射弹窗；2058右栏685.5px/左625.5px。构建、独立review及MJPEG相关测试通过。当前8092直接使用最新dist，无需重启；未操作硬件/未推送，不写journal/progress。

- connection-compact: LeaderPage左右连接改为紧凑两行，leader-connections.ts优先已绑定串口并保留人工选口/波特率，不自动连接；同node/path别名冲突、权限/未挂载/占用原因明确。串口打开与反馈就绪分开，原厂布局要求六电机+新鲜手柄反馈，未把使能电机反馈当作缺失。高级参数与卸力分开；连接继续query_only，请求在await前快照。
- connection-compact-evidence: frontend/tests/leader-connections.test.mjs 7项通过；var/local-ui-preview/connection-{verification,deployment}.json、connection-{1440,390,deployed}.png。17项浏览器验证（硬件场景为模拟响应，未开串口）、58项leader/handheld/serial_mapping回归、build及独立review通过；实际8092零自动POST/零JS错误。未推送，未部署远端，无硬件动作，不写journal/progress。

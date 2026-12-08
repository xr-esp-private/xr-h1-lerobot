# Active Context

- current: 2026-12-08 按键映射新增底盘前后/原地左右转持续发送，单条切换改指定侧单键交替左右示教臂。
- status: awaiting-confirmation；v0.2.4正式发布并设latest，252项相关检查、独立review、干净检出构建验包、Actions及公开镜像下载校验通过；待用户实际配置按键和现场长按/切换体验确认。
- authorization: 用户明确要求4个底盘动作任选手柄侧和按键长按持续发送；左右=原地转；一个指定键交替左右示教臂。已有main推送/正式发布授权，本轮不操作现场服务或机械臂。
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

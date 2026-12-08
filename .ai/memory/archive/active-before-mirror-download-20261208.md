# Active Context

- current: 2026-12-08 为安装脚本加入镜像并行测速、最快通道选择、失败切换及独立官方摘要校验，拟发布v0.2.3。
- status: in-progress；下载测速/fallback实现和18项bootstrap检查通过，待完整发布检查与review。用户已确认v0.2.2在3.12安装成功、网页可打开；此前真实USB/调姿效果仍待验证。
- authorization: 用户确认双臂已承托且结束任务，允许安装重启；后续明确继续完成标准升级。当前升级只作用于3.204，不重启整机原厂驱动，不自动USB连接/补偿/回零/示教运动；凭据不记入文件。
- running: 3.204 ~/xr-h1-lerobot-run；实例1c2480067c3d9c886d6ddba041a60960，官方Python不变，NoNewPrivileges=yes。
- pose-fix: leader/calibration.py.native_mirror_gains只按标定版本、归档及方向/比例证据取左右参数，不再比较当前/姿态USB路径；归档内部证据一致性仍校验。handheld_capture调用同步。现场双侧6轴归档读取通过；标定/姿态/配置记录哈希不变。镜像补丁备份~/deploy-backups/mirror-usb-reuse-20261207-1796612286014150685。
- web-usb: frontend/src/LeaderUsbBinding.vue置LeaderPage工作台首项；leader/serial_binding.py+leader_api.py为后端。承托确认后断开读取，拔两侧检查0设备→只插左检查唯一设备→保持左臂再插右识别唯一新增；不需tty号，按USB位置而非重复序列号识别；过期/歧义/掉左侧/活动任务均阻止推进。完成自动刷新下方左右选择，不自动连接。
- privilege: tools/service.py install已将受限助手安装/更新作为第一步，install.sh默认流程会一并配置；--no-service延后所有服务。用户否定额外初始化步骤，文档和UI均改标准安装流程，不能再让用户单独运行初始化。
- helper: tools/install_usb_mapping.py安装root拥有的固定副本/usr/local/lib/xr-leader-usb；xr-leader-usb.socket(mode0600,指定用户)+@.service按需启动，SO_PEERCRED核验UID，仅probe和验证后固定两设备映射。无任意路径/规则/命令入口；与CLI共享map_leader_serial.py.apply_selected。12秒绝对monotonic截止及SIGALRM，子命令有限时，systemd18+1秒终止早于客户端25秒，排队过期请求不执行。
- field-check: 标准service.py install已实际完成助手配置和网页重启；root副本uid0/mode0644，socket active且真实probe ready/protocol1，API serial-binding ready=true/IDLE，网页已提供index-CNcdMy2U.js，含顶部面板和引导。重启后arms={}、采集DISABLED；本轮未代用户实际重新映射。
- preservation: 本机local.json、全部标定JSON及DB中leader/leader-profile记录升级前后完全一致。备份~/deploy-backups/web-usb-binding-20261207-1796625580068362602；证据var/checks/web-usb-binding-20261207/{manifest,deployment-receipt}.json。
- validation: 本轮相关154项通过，前端构建通过，独立review两轮修正后通过，系统unit语法检查通过，socket隔离进程/UID拒绝/硬截止/插拔状态机/主安装先配置助手均覆盖。全量曾589 passed/3 failed/12 skipped，3个策略实时调度测试失败；单独复测8 passed/1 failed（慢反馈watchdog用例仍失败），涉及follow_sender/follow_execution/policy模块哈希与本轮改动前现场一致，本轮未改策略实现，不能宣称全量通过。
- next: 用户审阅main上的新版README及文档；此前现场还需按顶部USB向导验证左右绑定、连接后复测换口调姿保存和高速跟随。用户确认后才写journal/progress。
- inherited-fast-follow: 前一轮已部署目标连续步差限幅、12ms消费窗口、去双重节拍/无效速度、hold冻结已发角修复。原厂100Hz/timeout.2s/step.1rad，步差比较上一成功目标而非实测角。577/12软件检查通过，但高速摆动/反向/保存保持现场手感仍待确认；证据docs/wired-follow-timing.md和var/checks/wired-follow-timing-20261207/，不擅自标完成。
- context: 单机精简及本轮功能代码已提交、发布并合入GitHub main，当前文档清理也在main开发。用户已清除旧goal，不自动推进其他目标。机器人管理Wi-Fi3.36、有线10.42.0.2；连接状态按实时只读核验，不沿用旧ready结论。
- history: 更早记录在archive/active-before-web-usb-20261207.md、active-before-20261207.md及active-before-20261207之前所链接历史。旧“实测角接受窗”推断已被匹配ELF证据纠正。

- layout-followup: 用户截图指出确认框居中错位；已修复继承label column样式，改横向确认项与同排操作按钮，统一卡片内边距和收紧间距，窄屏改上下堆叠。纯静态资产已更新到现场，无服务重启；桌面1440浏览器截图及computed布局检查通过，390窄屏computed布局无横向溢出。当前assets/index-bRZzs14G.js、index-cZYK8baP.css，备份~/deploy-backups/usb-layout-20261207-1796625855577028926。未代用户点击运动或绑定。
- release-prep: release.yml已修测试tag预发行且latest=false、说明固定tagcurl安装并传--tag；Python3.12和32项CI验收、SHA256SUMS。install.sh --dest改临时解包再安全移动，避免覆盖同父目录已有正式安装；白名单加敏感/状态路径禁入及必需helper文件。将完整已授权单机精简和本轮修改提交到codex发布分支，干净检出验证后发布测试tag，用户端只需curl安装脚本，不需要gh。高置信凭据模式扫描无命中；不把var/和缓存提交。

- release-published: v0.2.0-test.20261207.1，源码提交ba191b6b358fac8b3c29e48d729901a5d0f2b047，源分支codex/workstation-release-20261207。Actions run47768145190已success；Release为prerelease且不替换latest。用户明确授权推送及发布，已执行；随后明确要求合并main，发布分支已以fast-forward合入本地main，本次记录随main同步；测试tag不变。Git全局https下载代理会阻塞push，本轮用带用户名的直接GitHub HTTPS URL绕过，不改用户全局配置。
- release-evidence: 拟发布提交干净worktree /home/ceoifung/work/xr-h1-project/workspace/xr-h1-release-check-20261207 中npm ci/build和32项发布/安装测试通过；解包API导入与原生Core编译通过。实际GitHub安装包125文件/5131875 bytes，SHA256=1943c8761ea77a2573e49c0e30c61ef303d07ea8db080cd4e1541d0ad6d5b4d6；敏感/状态目录条目0，SHA256SUMS核验通过，release.json版本和提交正确。证据var/checks/published-release-20261207/{verification.json,archive-files.txt,SHA256SUMS}及clean worktree var/release/audit.json。用户端公开curl安装脚本即可，不依赖gh；测试版须使用固定tag URL并传--tag。

- main-integration: 按用户要求，将已通过干净检出验包及GitHub Actions的发布分支codex/workstation-release-20261207（41a6127）快进合入main，无冲突、无代码重写；额外仅更新本条上下文记录。测试Release标签仍指向已验证的ba191b6，实际机械臂验证仍待用户确认。

- docs-cleanup: 用户要求保持本地main并更新最新文档、删除根已发现问题.md。删除82个Git跟踪的旧课程/资源、docs/history、handoff-archive、agent-tasks和问题清单；旧内容由Git历史追溯，.ai工程历史保留。README/DEPLOY明确当前只有测试预发行、使用固定tag URL+--tag而非不可用的latest；补训练/排查/发布手册和索引，docs现保留9份手册。更新USB网页先左后右、主安装含助手、姿态不绑定旧USB路径、模型设备配置与ACT续训API真实边界、数据迁移和回退。修正.ai FAQ及路由以免继续引用已删除组件。install.sh只改help文字，不改安装逻辑。
- docs-validation: 12个当前入口/手册、37个相对链接均通过，失效课程/历史路径引用为0，bash -n和git diff --check通过，独立审核的两处训练流程描述已修正后复核通过。本轮未跑无关全量测试、未部署或重启现场、未更改测试Release标签。文档效果awaiting用户审阅。

- stable-release-prep: 上轮遗漏Git跟踪的course/node_modules/.package-lock.json，导致GitHub目录仍存在；本轮已从index删除并验证绝对路径后删除本地course全部缓存。新增仓库检查禁止course/依赖缓存重新进入Git。README/DEPLOY/docs索引统一永久latest入口，默认安装测试证明无tag时下载最新正式包；不再要求手改版本。release.yml正式版本显式latest=true/prerelease=false，测试版本仍latest=false。Python包/__init__/core/npm/package-lock版本统一0.2.0。本轮不操作现场服务或机械臂，等待正式发布验证；不得把“正式Release”标记误记成实机效果已确认。

- stable-release-published: v0.2.0正式版，源码d782d6f70ea3019a7c050a37599753fa51836007，Actions run47773727361成功，prerelease=false、latest=true。README永久latest入口已在GitHub main核对；公开latest脚本下载成功，安装包通过断点续传完整下载并验SHA256SUMS及GitHub资产digest。125文件/5132977 bytes，SHA256=e27c04cca08c96e11dbca1d2a3672189522ff1ac796e5810f97feced1104a1ed；course、var、node_modules、本机配置、环境和密钥条目为0，release.json的标签/commit正确。GitHub contents/course?ref=main返回404，本地course不存在。35项发布检查、干净worktree npm ci/build、解包API导入/native编译/版本一致性通过；实际机器人未部署本次正式版，未操作硬件。证据var/checks/stable-release-v0.2.0/{verification.json,archive-files.txt,SHA256SUMS}。

- upgrade-authorization 2026-12-08: 用户明确不要活动任务拦截、承托确认，默认执行者已安全，安装直接停已有服务。已更新部署规则。此授权仅用于用户执行安装，不授权自动验收发真机动作。
- upgrade-implementation: install.sh先固定latest标签并校验engine和包SHA、安全解包，下载安装引擎固定自身版本v0.2.1支持目标tag独立；引擎tools/install_release.py在原路径事务切换，先停服再保存全官方venv和旧安装树，完整var和local.json/自定义配置复用，新代码不叠加旧模块。失败恢复root/venv/系统助手文件和socket/用户unit及原active状态；失败新数据保留。相对内部cache链接可用，外链/挂载/磁盘不足提前拒绝。sudo凭据只经终端getpass一次、内存-S传递，不存文件；安装/build进程失败杀进程组后再回滚。helper已由事务统一更新，service跳过重复sudo，保留客户unit设置。新服务以版本/commit/device_id/source_root检查，官方核心ML三包版本变化即回滚。

- upgrade-release-v0.2.1: 用户授权的原目录升级已推送main，正式标签源码b9f51463cdd1230022ea7d3f3a749564f06288dc；Actions47966767033成功。latest=v0.2.1且draft/prerelease=false，四项公开资产已重新下载、核对SHA256SUMS和GitHub digest；公开包126条目，SHA256=43d6708198ec14889b232b7acf0fe7e7ca473b591c2ec86e5d0ea4d4ef6a4c76，release.json版本/commit正确，var/local.json/course/node_modules/环境/密钥条目0。干净worktree58项检查、npm ci/build、解包API/native编译通过；CI54项发布检查通过。证据var/checks/stable-release-v0.2.1/verification.json。没有部署现场、停止现场服务或发送硬件目标；用户实际原目录升级和回滚体验尚未确认，不写journal/progress。

- upgrade-v0.2.1-field-failure: 192.168.3.12/xrrobot只读日志证实WorkingDirectory外层引号被当成路径字符；unit bad-setting。旧root/venv/unit已回滚，但stop返回5被记rollback_errors而未启动旧服务。当前MainPID=0/ControlPID=0/ControlGroup空、inactive；本轮未改变现场文件或服务。修复scalar路径不加引号，安装前真实systemd-analyze verify；badunit stop非零仅在明确无进程时接受，其余失败保持拒绝。新增真实unit新装/升级/legacy验证和4类stop状态测试；旧纯文本mock漏检不再作为systemd验收。

- upgrade-release-v0.2.2: 源码336952351c5808896f267a07afee8d0598525610已推送main，Actions47968773572成功，正式latest/draft=false/prerelease=false。四项公开资产重下后核对SHA256SUMS和GitHub digest通过；安装包126条目，SHA256=8c616503d68a2c2fa5e7182a2924c5cb671ee559e1c0c53149e7b91d30f076d0，receipt版本/commit正确。unit两处写入前使用systemd-analyze --user verify，真实用户依赖回归通过；无DBus/XDG环境下的CI测试使用临时runtime隔离，65项通过，前端构建与解包API/native通过。证据var/checks/stable-release-v0.2.2/verification.json。本轮3.12仅只读排查，未远程安装、改unit或启停服务，待用户重新运行latest命令验证。

- mirror-download: install.sh内嵌下载器，不引入额外bootstrap文件。direct/GHFast/GH-Proxy并行实际小文件测速，8秒界限，按耗时排序，失败列后备；请求超时/低速/HTML/校验异常依次切换，成功原子落盘。新增--direct/--github-proxy。版本和所有asset及SHA256SUMS摘要仅直连官方API，镜像不能自给hash放行；官方元数据缺失则停服前退出。3.12仅在temp运行下载段验证v0.2.2真实包，选择gh-proxy(.97s vs direct1.27s/ghfast2.59s)，校验同已发包；未执行engine或启停现场服务。后续加固官方摘要后的版本待重测。

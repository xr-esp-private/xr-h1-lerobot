# Active Context

- current: 2026-12-08 安装脚本镜像测速、最快通道、失败切换，拟发布v0.2.3。
- status: awaiting-confirmation；v0.2.3正式发布并设latest，80项检查、独立review、干净检出构建验包与Actions通过，3.12公开新版下载段通过，待用户实际安装时确认测速/切换体验。
- authorization: 用户要求镜像下载、失败切换、保留校验；已有main推送/正式发布授权。本轮不操作现场服务或机械臂。
- installation-confirmed: 用户明确回复v0.2.2在3.12“安装成功，可以打开”；此项已记录journal/progress。数据保留逐项效果未独立确认。
- download: install.sh内嵌标准库下载器，无额外bootstrap依赖。并行安装包前64KiB测速direct/GHFast/GH-Proxy，单路8秒，按有效下载速度排序；网络/低速/HTML/校验失败切下一通道。
- trust: 版本和asset/SHA256SUMS的SHA256摘要仅直连GitHub官方API；镜像清单自身、清单条目、资产字节均须匹配官方摘要。官方元数据缺失或全部通道失败在停服前退出；未验证probe不执行，仅作测速。
- options: --direct仅直连；--github-proxy指定HTTPS代理与direct测速；--local不访问网络。入口脚本本身可经镜像取得，内部测速须在脚本启动后。
- testing: bootstrap20项含选择/失败/损坏/伪造engine+sums拒绝；发布相关加runtime-env共78项通过，bash语法/diff通过。3.12临时下载段已验证原v0.2.2包，未执行engine；Range测速+官方摘要版已在3.12 temp重测通过：direct测得81.9KiB/s但正式请求失败后切gh-proxy完成，hash与原包一致；失败通道后续降为备用。
- deployment: 当前开发main；现场3.204~/xr-h1-lerobot-run，3.12用户xrrobot。整机原厂驱动不改；无自动USB连接、补偿、回零或运动。凭据不记文件。
- pending-field: USB网页左右绑定、换口调姿保存、高速反向跟随效果尚未由用户确认；不能用软件发布完成替代实机结论。
- history: 本次之前的完整上下文见archive/active-before-mirror-download-20261208.md；既有v0.2.0/0.2.1/0.2.2发布及现场证据保留，不重做已完成工作。

- release-v0.2.3: main源码7294cc6c7d8a0d60b630d7990bc713b856f508ce，Actions47973315308成功。latest=v0.2.3且draft/prerelease=false；3.12从GHFast公开latest取入口，与官方asset digest一致，实际新版下载段选择direct(60.6KiB/s vs gh-proxy51.3/ghfast43.4)，完成engine/包/清单独立校验；126条目，public SHA256=a05c20a142eb624ab642a5a398d0f6726d6d8bbd841fad30bbbfc54e9eae5f45，receipt标签/commit正确，var/local.json/环境/course/依赖缓存/密钥条目0。仅temp下载和解包审计，不执行engine、不停服、不操作硬件。证据var/checks/stable-release-v0.2.3/{verification.json,published-remote-download.log}。本功能未获用户体验确认，不写镜像功能journal/progress。

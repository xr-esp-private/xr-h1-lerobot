# 工程规则

- UI按完整用户流程组织：日常连接在工作台；首次对接覆盖零位、关节方向、夹爪张合与保存。不能仅因组件属于配置就把业务前置操作移到另一页。
- UI状态以后台job/session为准；保存失败、等待超时和状态未知不能显示成功。单侧或单功能配置更新必须保留其他侧/功能；反例是保存左夹爪清空右侧、J7修改丢grippers。
- 浏览器fetch模拟不能代替API路由验证；录制代理三段路径应测试白名单，不能只验证前端按钮可点击。

- 与用户用中文沟通。先读code-map和active，再按模块读代码；不要全量读取源码或环境。
- 根AGENTS既有约定继续有效；初始化只追加路由，不覆盖历史规则。
- 平台Python>=3.12、FastAPI/Uvicorn，前端Vue3+TypeScript+Vite；版本以pyproject.toml、frontend/package.json和config/locks为准。
- 示教机唯一解释器是官方 `~/.venvs/h1-lerobot`。网页进程不导入 Torch；训练和策略用同一个解释器以子进程运行。不要再创建 `.venv-lerobot`，也不要把 `vendor/lerobot` 0.5.2 装进运行路径。
- 单机平台，无collector/trainer部署角色；CPU/GPU仅为训练设备选择。
- configuration.py归一化config/local.json，默认值与config/default.json一致；有线是唯一硬件路径。
- var、vendor、虚拟环境、local.json、凭据、数据、日志与模型不入Git，不复制到.ai。
- 本目录为独立Git仓库，GitHub标签发布；无明确用户要求不得commit/push。
- 验证按改动选择：`.venv-agent/bin/python -m pytest tests -q`；前端`cd frontend && npm run build`含类型检查。
- 路由/规则/记忆的Markdown更改检查路径与模板约束即可，不为纯文档更改新增产品测试。
- 行为变更不能只以发送Hz或样例训练成功宣称真机效果通过；区分软件、跨机FakeDriver、受限实物与完整双臂验收。

- 2026-12-09用户明确要求底盘按键采用其键盘遥控脚本的直接`/cmd_vel`发布语义：人工勾选后按键持续发Twist、松键发零；不得新增“其他发布者存在/来源GID/订阅者计数”运动门禁。保留手柄新鲜度、USB/ROS代次失效、速度/序号/续租/零速和重启默认关闭；机械臂原有控制权检查不受此例外影响。

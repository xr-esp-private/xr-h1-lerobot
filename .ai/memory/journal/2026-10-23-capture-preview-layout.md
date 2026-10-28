# 手柄采集紧凑布局与三路预览

- intent: 用户认为手柄连续采集布局过松，要求紧凑，并在右侧同时查看三个相机以确认取景。
- change: 左侧紧凑配置/按钮/信号/声音与准备，右侧头部大图+左右并排预览；小屏自动换行。新增CaptureCameraPreview.vue复用整机JPEG，通过训练端配对代理，无需启用采集即可看画面。
- lifecycle: 三路独立刷新（每帧完成后500ms再取下一帧，实际刷新率随网络响应变化）、超时/异常提示、保留最后帧并标注；切换目标清空，epoch隔离旧响应；页面隐藏/离屏/暂停/卸载取消请求并回收资源。
- boundaries: 代理仅放行GET cameras/{left,right,head}，保留配对认证、二进制响应/错误码、no-store；不改ROS相机订阅或采集/运动控制流程。
- pitfalls: 全局label纵向/input全宽会使原复选框纵向拉开；本次显式内联checkbox并移除旧form-row。LeaderPage由v-show隐藏，不能仅依赖卸载停止预览。
- verification: 347pytest通过，Vue类型检查/构建通过；独立Reviewer pass-with-notes（建议浏览器验生命周期）。发布前确认采集DISABLED、保持RELEASED、整机无活动会话；六文件双端暂存SHA一致。
- status: deployed；双端已通过统一服务管理重启，原左右USB查询连接恢复，源码及HTTP静态六文件SHA一致。未触发实物动作。
- online: 三路代理GET均200/image/jpeg/no-store，网页三路均完成1600×1200解码；暂停/恢复、取消目标清空旧图、重新选择恢复均验证。初始离屏显示暂停，滚入视野后自动取图。未通过浏览器工具完成窄屏验收，不把CSS媒体查询等同运行验收。
- evidence: var/checks/handheld-preview-20261023/live-verification.json；前端bundle index-TubfwWje.js；完整网页截图 C:/Users/ceoifung/.codex/visualizations/2026/10/23/01a16665-27b6-7562-a215-52c1aedf871b/handheld-capture-preview.png。
- tooling: 浏览器原生AX/reload及部分截图/尺寸操作反复超时，DOM snapshot与截图在恢复后可用；最终完整截图显示三路实时画面，临时viewport已reset。

distilled: 2026-10-23

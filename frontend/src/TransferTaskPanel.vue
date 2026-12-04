<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import Modal from './Modal.vue'
import DemonstrationExportPanel from './DemonstrationExportPanel.vue'
import type { Item } from './platform-api'
import { transferKinds, transferKindOf, taskGroup, taskStatus, canRetry, canRemove, transferPercent, transferredBytes, taskTime, taskDuration, byteLabel, receivedItems, receiveSummary, sortTasks, isTransferJob } from './transfer-tasks'

const props = defineProps<{ jobs: Item[], datasets: Item[], models: Item[], devices: Item[], busy: boolean, loading: boolean, now: number, focusJobId?: string, localOnly?: boolean }>()
const emit = defineEmits<{ log: [job: Item], retry: [job: Item], cancel: [job: Item], remove: [job: Item], train: [id: string], data: [id?: string], pull: [], created: [job: Item], refresh: [] }>()
const kind = ref('all'), status = ref('all'), search = ref(''), expanded = ref(''), showExport = ref(false), exportBusy = ref(false)
const page = ref(1), pageSize = 12
const all = computed(() => sortTasks(props.jobs.filter(j => props.localOnly ? j.kind === 'dataset-export' : isTransferJob(j))))
const counts = computed(() => ({ active: all.value.filter(j => taskGroup(j) === 'active').length, attention: all.value.filter(j => taskGroup(j) === 'attention').length, done: all.value.filter(j => taskGroup(j) === 'done').length }))
const kinds = computed(() => [{ id: 'all', label: '全部任务', count: all.value.length }, ...Object.entries(transferKinds).map(([id, label]) => ({ id, label, count: all.value.filter(j => transferKindOf(j) === id).length }))])
function outputId(j: Item) { return j.dataset_id || (j.kind === 'dataset-export' && j.state === 'SUCCEEDED' ? j.id : '') }
function sourceIds(j: Item): string[] { return j.spec?.dataset_ids || j.spec?.episode_ids || (j.spec?.episode_id ? [j.spec.episode_id] : []) }
function title(j: Item) {
  const result = props.datasets.find(d => d.episode_id === outputId(j))
  if (result?.task) return result.task
  const ids = sourceIds(j)
  const names = [...new Set(props.datasets.filter(d => ids.includes(d.episode_id)).map(d => d.task).filter(Boolean))]
  if (names.length) return names.length === 1 ? names[0] : `${names[0]} 等 ${names.length} 个任务`
  const model = props.models.find(m => m.episode_id === j.spec?.episode_id)
  return model?.dataset_task || j.spec?.task || (transferKindOf(j) === 'model' ? '模型版本传输' : j.kind === 'dataset-export' ? '生成示教训练集' : '整机录制数据')
}
function deviceName(id?: string) { return props.devices.find(d => d.device_id === id)?.name || '整机' }
function route(j: Item) {
  if (j.kind === 'dataset-export') return '本机生成'
  return j.kind === 'receive' ? `${deviceName(j.spec?.source_device_id)} → 本机` : `本机 → ${deviceName(j.spec?.target_device_id)}`
}
function description(j: Item) {
  if (j.kind === 'dataset-export') {
    const d = props.datasets.find(d => d.episode_id === outputId(j))
    if (d) return `${d.samples?.toLocaleString() || '—'} 帧 · ${d.episodes?.toLocaleString() || '—'} 个有效片段`
    return `${sourceIds(j).length} 条录制 · ${j.spec?.downsample === 'none' ? '原始分辨率' : (j.spec?.downsample || '原始分辨率').replace('x', ' × ')}`
  }
  return receiveSummary(j) || (sourceIds(j).length > 1 ? `${sourceIds(j).length} 条数据` : transferKindOf(j) === 'model' ? `版本 ${String(j.spec?.episode_id || '').slice(0, 12)}` : '录制数据与图像')
}
const filtered = computed(() => all.value.filter(j => (kind.value === 'all' || transferKindOf(j) === kind.value) && (status.value === 'all' || taskGroup(j) === status.value) && `${title(j)} ${j.id} ${sourceIds(j).join(' ')} ${taskTime(j.created_at)} ${j.created_at || ''}`.toLowerCase().includes(search.value.toLowerCase().trim())))
const pages = computed(() => Math.max(1, Math.ceil(filtered.value.length / pageSize)))
const visible = computed(() => filtered.value.slice((page.value - 1) * pageSize, page.value * pageSize))
watch([kind, status, search], () => { page.value = 1 })
watch(pages, n => { if (page.value > n) page.value = n })
watch(() => props.focusJobId, id => { if (id) { kind.value = 'all'; status.value = 'all'; search.value = ''; page.value = 1; expanded.value = id } }, { immediate: true })
const speeds = ref<Record<string, number>>({})
let previous: Record<string, { time: number, bytes: number }> = {}
watch(() => props.jobs, () => {
  const now = Date.now(), next: typeof previous = {}, values: Record<string, number> = {}
  for (const j of all.value.filter(j => transferPercent(j) !== null)) {
    const bytes = transferredBytes(j), before = previous[j.id]
    if (before && now > before.time) values[j.id] = Math.max(0, (bytes - before.bytes) * 1000 / (now - before.time))
    next[j.id] = { time: now, bytes }
  }
  previous = next; speeds.value = values
}, { immediate: true })
function eta(j: Item) {
  const speed = speeds.value[j.id]
  if (!speed || speed < 1024 || !j.total_bytes) return ''
  const seconds = Math.max(0, (j.total_bytes - transferredBytes(j)) / speed)
  return seconds < 60 ? '预计不足1分钟' : seconds < 3600 ? `预计剩余 ${Math.ceil(seconds / 60)} 分钟` : `预计剩余 ${(seconds / 3600).toFixed(1)} 小时`
}
function localResults(j: Item) {
  const ids = [...new Set([outputId(j), ...sourceIds(j), ...receivedItems(j).filter(r => ['ok', '本机已有跳过'].includes(r.status)).map(r => r.id)])]
  return props.datasets.filter(d => ids.includes(d.episode_id))
}
function onCreated(j: Item) { showExport.value = false; exportBusy.value = false; kind.value = 'export'; status.value = 'active'; search.value = ''; expanded.value = j.id; emit('created', j) }
function selectStatus(value: string) { status.value = status.value === value ? 'all' : value }
</script>

<template>
  <div class="transfer-workspace">
    <section class="transfer-intro">
      <div v-if="!localOnly"><p class="transfer-lead">从整机录制，到可以训练的数据。</p><p class="transfer-subtitle">取回、导出和模型传输，在这里查看进展与处理结果。</p></div>
      <div class="transfer-create"><button v-if="!localOnly" class="secondary" :disabled="loading" @click="emit('pull')"><span aria-hidden="true">↓</span> 从整机取回</button><button :disabled="loading" @click="showExport = true"><span aria-hidden="true">＋</span> 生成训练集</button></div>
    </section>
    <div class="transfer-overview" aria-label="任务状态概览">
      <button :class="{ selected: status === 'active' }" @click="selectStatus('active')"><i class="status-dot active"></i>进行中<strong>{{loading ? '—' : counts.active}}</strong></button>
      <button :class="{ selected: status === 'attention' }" @click="selectStatus('attention')"><i class="status-dot attention"></i>需处理<strong>{{loading ? '—' : counts.attention}}</strong></button>
      <button :class="{ selected: status === 'done' }" @click="selectStatus('done')"><i class="status-dot done"></i>已完成<strong>{{loading ? '—' : counts.done}}</strong></button>
      <span>页面关闭后，任务仍会继续</span>
    </div>
    <section class="transfer-list" :aria-label="localOnly?'导出任务列表':'传输任务列表'">
      <div v-if="!localOnly" class="transfer-type-tabs" aria-label="任务类型"><button v-for="k in kinds" :key="k.id" :class="{ selected: kind === k.id }" :aria-pressed="kind === k.id" @click="kind = k.id">{{k.label}}<span>{{loading ? '—' : k.count}}</span></button></div>
      <div class="transfer-filters"><label class="transfer-search"><span class="sr-only">搜索任务</span><input v-model="search" type="search" placeholder="搜索任务名称、日期或 ID" /></label><label><span class="sr-only">筛选任务状态</span><select v-model="status" aria-label="筛选任务状态"><option value="all">全部状态</option><option value="active">进行中</option><option value="attention">需处理</option><option value="done">已完成</option><option value="stopped">已取消 / 已中断</option></select></label><span>{{filtered.length}} 项 · 进行中优先</span></div>
      <article v-for="j in visible" :key="j.id" class="transfer-card" :class="{ focused: focusJobId === j.id, 'needs-attention': taskGroup(j) === 'attention' }">
        <div class="transfer-card-main">
          <div class="transfer-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><template v-if="transferKindOf(j) === 'export'"><path d="M4 5h7l2 2h7v13H4z"/><path d="M8 11h8M8 15h5"/></template><template v-else-if="transferKindOf(j) === 'model'"><path d="m12 3 8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9"/></template><template v-else><path d="M12 3v12m-4-4 4 4 4-4M4 16v5h16v-5"/></template></svg></div>
          <div class="transfer-card-content"><div class="transfer-card-heading"><h3>{{title(j)}}</h3><span class="transfer-status" :class="taskGroup(j)"><i class="status-dot" :class="taskGroup(j)"></i>{{taskStatus(j)}}</span></div><div class="transfer-card-meta"><span>{{transferKinds[transferKindOf(j)]}}</span><span>{{route(j)}}</span><time :datetime="j.created_at">{{taskTime(j.created_at)}}</time></div><p class="transfer-description">{{description(j)}}</p></div>
        </div>
        <div v-if="taskGroup(j) === 'active'" class="transfer-progress-area">
          <template v-if="transferPercent(j) !== null"><div class="transfer-progress-caption"><strong>{{byteLabel(transferredBytes(j))}} <span>/ {{byteLabel(j.total_bytes)}}</span></strong><span>{{transferPercent(j)}}%</span></div><progress :value="transferPercent(j)!" max="100" :aria-label="title(j) + '传输进度'"></progress><div class="transfer-progress-caption muted"><span>{{speeds[j.id] > 1024 ? byteLabel(speeds[j.id]) + '/s' : '正在统计传输速度'}}</span><span>{{eta(j)}}</span></div></template>
          <div v-else class="transfer-stage"><span class="transfer-pulse" aria-hidden="true"></span><span>{{taskStatus(j)}}<small>{{j.kind === 'dataset-export' ? '正在处理录制文件，完成后可直接用于训练' : '等待后台更新，暂不提供百分比估计'}}</small></span></div>
        </div>
        <p v-if="j.error" class="transfer-error">{{String(j.error).split('\n').filter(Boolean).slice(-1)[0]?.slice(0, 220)}}</p>
        <div class="transfer-card-footer"><span>{{taskGroup(j) === 'active' ? '已进行' : '耗时'}} {{taskDuration(j, now)}}</span><div class="transfer-actions">
          <button v-if="canRetry(j)" :disabled="busy" @click="emit('retry', j)">{{j.kind === 'dataset-export' ? '重新导出' : '重试传输'}}</button>
          <button v-if="j.state === 'SUCCEEDED' && j.kind === 'dataset-export' && outputId(j)" :disabled="busy" @click="emit('train', outputId(j))">使用此训练集 <span aria-hidden="true">→</span></button>
          <button v-else-if="j.state === 'SUCCEEDED' && transferKindOf(j) !== 'model' && localResults(j).length" class="secondary" @click="emit('data', localResults(j).length === 1 ? localResults(j)[0].episode_id : undefined)">查看数据</button>
          <button class="transfer-text-button" :aria-expanded="expanded === j.id" @click="expanded = expanded === j.id ? '' : j.id">{{expanded === j.id ? '收起详情' : '任务详情'}} <span aria-hidden="true">{{expanded === j.id ? '−' : '＋'}}</span></button>
          <button v-if="taskGroup(j) === 'active'" class="transfer-text-button" :disabled="busy" @click="emit('cancel', j)">请求取消</button>
        </div></div>
        <div v-if="expanded === j.id" class="transfer-details">
          <dl><dt>任务 ID</dt><dd>{{j.id}}</dd><dt>最近更新</dt><dd>{{taskTime(j.updated_at)}}</dd><dt>处理状态</dt><dd>{{taskStatus(j)}} <span class="muted">({{j.state}})</span></dd><template v-if="outputId(j)"><dt>训练集 ID</dt><dd>{{outputId(j)}}</dd></template><template v-if="j.note"><dt>后台备注</dt><dd>{{j.note}}</dd></template></dl>
          <div v-if="receivedItems(j).length" class="transfer-result-list"><h4>逐项入库结果</h4><div v-for="r in receivedItems(j)" :key="r.id"><code>{{r.id.slice(0, 12)}}</code><span>{{r.status === 'ok' ? '已入库' : r.status}}</span></div></div>
          <pre v-if="j.error" class="transfer-full-error">{{j.error}}</pre>
          <div class="transfer-details-actions"><button v-if="j.kind === 'dataset-export'" class="secondary" @click="emit('log', j)">查看处理日志</button><button v-if="canRemove(j)" class="transfer-text-button transfer-remove" :disabled="busy" @click="emit('remove', j)">删除任务记录…</button><small>数据与模型在各自页面管理</small></div>
        </div>
      </article>
      <div v-if="loading" class="transfer-empty" role="status"><h3>正在读取任务…</h3><p>正在获取本机任务与数据记录。</p></div>
      <div v-else-if="!filtered.length" class="transfer-empty"><div class="transfer-empty-symbol" aria-hidden="true">✓</div><h3>{{search || status !== 'all' || kind !== 'all' ? '没有符合条件的任务' : localOnly ? '还没有导出任务' : '还没有传输任务'}}</h3><p>{{search || status !== 'all' || kind !== 'all' ? '可以调整筛选条件，或查看全部任务。' : localOnly ? '在本机生成训练集后，可在这里查看处理进度。' : '从整机取回录制，或用已有录制生成训练集。'}}</p><button v-if="search || status !== 'all' || kind !== 'all'" class="secondary" @click="search = ''; status = 'all'; kind = 'all'">查看全部任务</button></div>
      <div v-if="pages > 1" class="transfer-pagination"><span>第 {{page}} / {{pages}} 页</span><button class="secondary" :disabled="page === 1" @click="page--">上一页</button><button class="secondary" :disabled="page === pages" @click="page++">下一页</button></div>
    </section>
    <Modal v-if="showExport" title="生成训练集" :busy="exportBusy" @close="showExport = false"><DemonstrationExportPanel :records="datasets" :local-only="localOnly" @refresh="emit('refresh')" @busy="value => exportBusy = value" @launched="onCreated" @train="id => { showExport = false; emit('train', id) }" /></Modal>
  </div>
</template>

<style scoped>
.transfer-workspace{--ink:#243d35;--sub:#75827b;color:var(--ink)}
.transfer-intro{display:flex;align-items:center;justify-content:space-between;gap:24px;margin:0 0 22px}.transfer-lead{font-size:18px;font-weight:500;margin:0 0 7px;line-height:1.5}.transfer-subtitle{font-size:13px;color:var(--sub);margin:0}.transfer-create{display:flex;gap:10px;flex:none}.transfer-create button{white-space:nowrap;font-size:13px;display:flex;align-items:center;gap:8px}.transfer-create button span{font-size:19px;line-height:1}
.transfer-overview{display:flex;gap:12px;align-items:center;margin-bottom:22px;flex-wrap:wrap}.transfer-overview button{display:flex;align-items:center;gap:9px;padding:10px 14px;color:#5c6d63;background:#fff;border:1px solid #dce4da;font-size:12px}.transfer-overview button.selected{border-color:#739681;background:#edf4eb;color:#244c3c}.transfer-overview strong{font-size:16px;color:var(--ink);margin-left:12px;font-weight:600}.transfer-overview>span{font-size:11px;color:#8b968e;margin-left:auto}.status-dot{width:6px;height:6px;border-radius:50%;display:inline-block;background:#8c9890;flex:none}.status-dot.active{background:#568cba}.status-dot.attention{background:#bd6a4f}.status-dot.done{background:#5f8d66}
.transfer-list{background:#fff;border:1px solid #dfe6dd;border-radius:12px;overflow:hidden}.transfer-type-tabs{display:flex;border-bottom:1px solid #e7ece5;padding:0 22px;gap:22px;overflow:auto}.transfer-type-tabs button{padding:19px 0 16px;border-radius:0;background:none;color:#7a867e;border-bottom:2px solid transparent;white-space:nowrap;display:flex;gap:9px;align-items:center;font-size:13px}.transfer-type-tabs button.selected{color:#264e3d;border-color:#315d48;font-weight:600}.transfer-type-tabs button span{font-weight:400;background:#f0f3ee;border-radius:5px;padding:2px 6px;font-size:10px;color:#82907f}.transfer-filters{display:flex;gap:12px;align-items:center;padding:18px 22px;background:#fcfdfb;border-bottom:1px solid #edf0ea}.transfer-filters label{margin:0;min-width:0}.transfer-search{flex:1;max-width:380px}.transfer-filters input,.transfer-filters select{font-size:12px;padding:10px 12px;background:#fff;border-radius:7px}.transfer-filters select{width:150px}.transfer-filters>span{font-size:11px;color:#8a968d;margin-left:auto;white-space:nowrap}.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}
.transfer-card{padding:23px 24px 18px;border-bottom:1px solid #e9eee6;transition:background .15s}.transfer-card:last-of-type{border-bottom:0}.transfer-card.focused{box-shadow:inset 3px 0 #6b9378;background:#fbfdf9}.transfer-card.needs-attention{background:#fffdfa}.transfer-card-main{display:flex;gap:14px;align-items:flex-start}.transfer-icon{display:grid;place-items:center;width:40px;height:44px;background:#f0f4ec;border:1px solid #e4ebdd;border-radius:9px;flex:none;color:#59785f}.transfer-icon svg{height:22px;width:22px}.transfer-card-content{flex:1;min-width:0}.transfer-card-heading{display:flex;gap:16px;align-items:center;justify-content:space-between}.transfer-card-heading h3{font-size:15px;font-weight:600;margin:0;line-height:1.5;overflow-wrap:anywhere}.transfer-status{display:inline-flex;gap:7px;align-items:center;color:#7b8781;font-size:11px;white-space:nowrap;padding:5px 9px;background:#f2f4f0;border-radius:5px}.transfer-status.active{color:#427298;background:#edf4f9}.transfer-status.attention{color:#a26548;background:#faf0e7}.transfer-status.done{color:#537a53;background:#edf4e9}.transfer-card-meta{display:flex;gap:12px;flex-wrap:wrap;color:#8a958e;font-size:11px;margin-top:6px;line-height:1.7}.transfer-card-meta>span+span:before,.transfer-card-meta>time:before{content:'·';margin-right:12px;color:#b5bdb4}.transfer-description{font-size:12px;color:#748372;margin:8px 0 0;line-height:1.6}
.transfer-progress-area{margin:17px 0 4px 54px}.transfer-progress-caption{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:11px;color:#657969}.transfer-progress-caption strong{font-weight:500}.transfer-progress-caption strong span{color:#9aa497;font-weight:400}.transfer-progress-area progress{margin:9px 0;height:5px;display:block;accent-color:#668b6d}.transfer-stage{display:flex;align-items:center;gap:11px;font-size:12px;color:#576e5e;background:#f5f8f2;border-radius:7px;padding:12px}.transfer-stage small{display:block;margin-top:4px;color:#97a18f;font-size:11px}.transfer-pulse{width:8px;height:8px;border-radius:50%;background:#7fa184;box-shadow:0 0 0 4px #e6eee1;animation:transfer-pulse 2s ease-in-out infinite;flex:none}.transfer-error{font-size:12px;color:#a75f48;margin:13px 0 0 54px;background:#fcf0e9;padding:10px 12px;border-radius:6px;overflow-wrap:anywhere;line-height:1.7}
.transfer-card-footer{display:flex;align-items:center;justify-content:space-between;gap:14px;margin:15px 0 0 54px}.transfer-card-footer>span{color:#9aa390;font-size:11px;white-space:nowrap}.transfer-actions{display:flex;align-items:center;gap:13px;flex-wrap:wrap}.transfer-actions>button{font-size:12px;padding:8px 12px}.transfer-actions .transfer-text-button,.transfer-text-button{background:none;color:#7c887b;padding:5px 2px;font-size:12px;border:0}.transfer-text-button:hover{color:#244e3a;background:transparent;text-decoration:underline}.transfer-text-button:focus-visible{outline:2px solid #83a589;outline-offset:3px}.transfer-details{margin:18px 0 0 54px;padding:17px 18px;background:#f7f9f4;border:1px solid #e7ece1;border-radius:7px}.transfer-details dl{display:grid;grid-template-columns:78px 1fr;gap:10px 15px;font-size:11px;margin:0;line-height:1.7}.transfer-details dt{color:#8c9788}.transfer-details dd{margin:0;color:#667862;overflow-wrap:anywhere}.transfer-details-actions{display:flex;align-items:center;gap:18px;flex-wrap:wrap;margin-top:17px}.transfer-details-actions button{font-size:11px}.transfer-details-actions small{color:#9aa390;font-size:10px}.transfer-remove{color:#a07561}.transfer-full-error{font-size:11px;max-height:180px;background:#faf0e9}.transfer-result-list{max-height:240px;overflow:auto;margin-top:16px;font-size:11px}.transfer-result-list h4{font-weight:500;margin:0 0 8px}.transfer-result-list>div{display:flex;gap:15px;padding:7px 0;border-top:1px solid #e5eadd}.transfer-result-list code{color:#89917e}
.transfer-empty{text-align:center;padding:45px 20px 50px;color:#94a08d}.transfer-empty-symbol{display:grid;place-items:center;background:#f1f5eb;width:45px;height:45px;border-radius:50%;margin:0 auto 15px;font-size:20px;color:#879c7c}.transfer-empty h3{font-size:15px;margin:0 0 8px;color:#5d735b}.transfer-empty p{font-size:12px;margin:0 0 16px}.transfer-empty button{font-size:12px}.transfer-pagination{display:flex;justify-content:flex-end;align-items:center;gap:10px;padding:16px 22px;border-top:1px solid #e7ece1}.transfer-pagination span{font-size:11px;color:#8a9583;margin-right:auto}.transfer-pagination button{font-size:11px;padding:8px 12px}
@keyframes transfer-pulse{50%{opacity:.4}}@media(prefers-reduced-motion:reduce){.transfer-pulse{animation:none}}@media(max-width:1100px){.transfer-intro{align-items:flex-start;flex-direction:column;gap:15px}.transfer-filters>span{display:none}}@media(max-width:760px){.transfer-lead{font-size:16px}.transfer-subtitle{font-size:12px}.transfer-create{width:100%;flex-wrap:wrap}.transfer-create button{flex:1;justify-content:center;padding:11px}.transfer-overview{gap:7px}.transfer-overview button{padding:9px 10px;font-size:11px;gap:6px}.transfer-overview strong{margin-left:5px}.transfer-overview>span{display:none}.transfer-type-tabs{padding:0 15px;gap:19px}.transfer-type-tabs button{font-size:12px;padding-top:16px}.transfer-filters{padding:14px;gap:8px}.transfer-filters select{width:118px}.transfer-card{padding:19px 15px 15px}.transfer-icon{display:none}.transfer-card-heading{align-items:flex-start;gap:10px}.transfer-card-heading h3{font-size:14px}.transfer-card-meta{gap:8px}.transfer-card-meta>span+span:before,.transfer-card-meta>time:before{margin-right:8px}.transfer-card-meta time{flex-basis:100%}.transfer-card-meta>time:before{display:none}.transfer-progress-area,.transfer-error,.transfer-card-footer,.transfer-details{margin-left:0}.transfer-card-footer{align-items:flex-start;flex-direction:column;gap:12px}.transfer-actions{gap:14px}.transfer-details{padding:13px}.transfer-details dl{grid-template-columns:65px 1fr}.transfer-details-actions small{flex-basis:100%}}
</style>

<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import Modal from './Modal.vue'
import { api } from './platform-api'
import { checkDeletion, checkTrashEntries, deletionEntries, trashDeletion, type DatasetChoice } from './dataset-batch'

const props = defineProps<{ items: DatasetChoice[], device: string, scope: string, filtered: boolean, mode: 'trash' | 'purge' }>()
const emit = defineEmits<{ close: [], deleted: [ids: string[]] }>()
// The confirmation owns this snapshot even if the background device/list refreshes.
const scope = props.scope, device = props.device, filtered = props.filtered, mode = props.mode
const entries = ref(deletionEntries(props.items))
const checking = ref(true), running = ref(false), finished = ref(false), processed = ref(0), planned = ref(0)
let disposed = false
onBeforeUnmount(() => { disposed = true })
const ready = computed(() => entries.value.filter(e => e.status === 'ready'))
const blocked = computed(() => entries.value.filter(e => e.status === 'blocked').length)
const failed = computed(() => entries.value.filter(e => e.status === 'failed').length)
const uncertain = computed(() => entries.value.filter(e => e.status === 'uncertain').length)
const completed = computed(() => entries.value.filter(e => ['trashed','purged'].includes(e.status)).length)
const totalBytes = computed(() => ready.value.reduce((sum, entry) => sum + (entry.bytes || 0), 0))
const size = (n: number) => n >= 1024 ** 3 ? (n / 1024 ** 3).toFixed(1) + ' GB' : n >= 1024 ** 2 ? (n / 1024 ** 2).toFixed(1) + ' MB' : Math.round(n / 1024) + ' KB'
const statusText = { checking: '检查中', ready: '可删除', blocked: '被占用，跳过', failed: '检查失败', uncertain: '结果未确认', trashed: '已移入回收站', purged: '已永久删除' }
onMounted(async () => {
  if (mode === 'purge') {
    entries.value = await checkTrashEntries(entries.value, scope, api)
    processed.value = entries.value.length; checking.value = false; return
  }
  for (let i = 0; i < entries.value.length; i++) {
    if (disposed) return
    entries.value[i] = await checkDeletion(entries.value[i], scope, api)
    processed.value++
  }
  checking.value = false
})
async function remove() {
  if (checking.value || running.value || finished.value || !ready.value.length) return
  running.value = true; processed.value = 0
  const indices = entries.value.map((entry, i) => entry.status === 'ready' ? i : -1).filter(i => i >= 0)
  planned.value = indices.length
  try {
    for (const i of indices) {
      entries.value[i] = await trashDeletion(entries.value[i], scope, api, mode)
      processed.value++
    }
    finished.value = true
    emit('deleted', entries.value.filter(e => ['trashed','purged'].includes(e.status)).map(e => e.episode_id))
  } finally { running.value = false }
}
</script>

<template>
  <Modal :title="mode==='purge'?'清空回收站':'批量删除数据'" :busy="running" @close="emit('close')">
    <p class="modal-context">设备：{{ device }}</p>
    <p>本次共 {{ entries.length }} 条{{ filtered ? '筛选结果中的' : '' }}记录。仅处理这台设备上的数据，其他设备副本保留。</p>
    <p v-if="checking" role="status">正在检查引用与数据版本 {{ processed }} / {{ entries.length }}…</p>
    <p v-else-if="finished" class="note" role="status">{{mode==='purge'?'已永久删除':'已移入回收站'}} {{ completed }} 条 · 被占用跳过 {{ blocked }} 条 · 检查失败 {{ failed }} 条 · 结果未确认 {{uncertain}} 条。<span v-if="uncertain">请刷新列表或回收站核对结果后再重试。</span></p>
    <p v-else class="note">可删除 {{ ready.length }} 条（{{ size(totalBytes) }}） · 被占用跳过 {{ blocked }} 条 · 检查失败 {{ failed }} 条。</p>
    <p v-if="!finished&&mode==='purge'" class="banner error">确认后永久删除这 {{ready.length}} 条回收数据并释放空间，无法恢复。被占用的数据会保留。</p>
    <p v-else-if="!finished" class="muted small">确认后移入回收站，可恢复；回收站仍占用磁盘空间。正在训练、传输或被模型引用的数据会跳过。</p>
    <progress v-if="running" :value="processed" :max="planned" aria-label="批量删除进度"></progress>
    <div class="batch-delete-list">
      <article v-for="entry in entries" :key="entry.episode_id" class="batch-delete-row">
        <div><strong>{{ entry.task || entry.episode_id }}</strong><small>{{ entry.episode_id.slice(0, 12) }}</small><p v-if="entry.error" class="error">{{ entry.error }}</p></div>
        <span :class="{error: entry.status === 'failed'}">{{ statusText[entry.status] }}</span>
      </article>
    </div>
    <template #footer>
      <button class="secondary" :disabled="running" @click="emit('close')">{{ finished ? '关闭' : '取消' }}</button>
      <button v-if="!finished" class="danger" :disabled="checking || running || !ready.length" @click="remove">{{ running ? `正在删除 ${processed} 条…` : mode==='purge'?`确认永久清空 ${ready.length} 条`:`确认删除 ${ready.length} 条` }}</button>
    </template>
  </Modal>
</template>

<style scoped>
.batch-delete-list{max-height:38dvh;overflow:auto;border:1px solid #e1e7dd;border-radius:8px}.batch-delete-row{display:flex;align-items:flex-start;gap:16px;padding:13px 15px;border-bottom:1px solid #e7ece3;font-size:12px}.batch-delete-row:last-child{border:0}.batch-delete-row>div{flex:1;min-width:0}.batch-delete-row strong{font-weight:500}.batch-delete-row small{display:block;margin-top:5px;color:#87917f}.batch-delete-row p{margin:6px 0 0;overflow-wrap:anywhere}.batch-delete-row>span{white-space:nowrap;color:#74836a}
</style>

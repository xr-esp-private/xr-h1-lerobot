import type { Item } from './platform-api'

export type TransferKind = 'data' | 'export' | 'model'
export type TaskGroup = 'active' | 'attention' | 'done' | 'stopped' | 'unknown'
export const transferKinds: Record<TransferKind, string> = { data: '数据取回', export: '训练集导出', model: '模型传输' }
export const isTransferJob = (j: Item) => ['transfer', 'receive', 'dataset-export'].includes(j.kind)
export const transferKindOf = (j: Item): TransferKind => j.kind === 'dataset-export' ? 'export' : j.spec?.kind === 'model' ? 'model' : 'data'
export function taskGroup(j: Item): TaskGroup {
  if (['QUEUED', 'WAITING_RECEIVER', 'TRANSFERRING', 'PULLING', 'VERIFYING', 'RUNNING', 'FINALIZING'].includes(j.state)) return 'active'
  if (['FAILED', 'RETRYABLE'].includes(j.state)) return 'attention'
  if (j.state === 'SUCCEEDED') return 'done'
  if (['CANCELLED', 'INTERRUPTED'].includes(j.state)) return 'stopped'
  return 'unknown'
}
export const canRetry = (j: Item) => isTransferJob(j) && ['FAILED', 'RETRYABLE', 'CANCELLED', 'INTERRUPTED'].includes(j.state)
export const canRemove = (j: Item) => ['done', 'attention', 'stopped'].includes(taskGroup(j))
export function taskStatus(j: Item) {
  if (j.kind === 'dataset-export' && j.state === 'QUEUED') return '校验源数据'
  if (j.kind === 'dataset-export' && j.state === 'RUNNING') return '正在生成训练集'
  if (j.state === 'QUEUED' && j.spec?.mode === 'batch') return '等待整机打包'
  return ({ QUEUED: '等待开始', WAITING_RECEIVER: '等待接收端', TRANSFERRING: '正在传输', PULLING: '正在取回', VERIFYING: '校验并入库', RUNNING: '正在处理', FINALIZING: '正在整理结果', SUCCEEDED: '已完成', FAILED: '失败，需处理', RETRYABLE: '等待重试', CANCELLED: '已取消', INTERRUPTED: '已中断' } as Record<string, string>)[j.state] || '状态待确认'
}
export function transferredBytes(j: Item) {
  const value = j.kind === 'transfer' ? j.bytes_sent : j.bytes_received
  return typeof value === 'number' && Number.isFinite(value) ? Math.max(0, value) : 0
}
export function transferPercent(j: Item): number | null {
  if (j.kind === 'dataset-export' || !['TRANSFERRING', 'PULLING'].includes(j.state)) return null
  if (typeof j.total_bytes !== 'number' || !Number.isFinite(j.total_bytes) || j.total_bytes <= 0) return null
  return Math.min(100, Math.max(0, Math.floor(transferredBytes(j) / j.total_bytes * 100)))
}
export function taskTime(value?: string) {
  return value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '时间未知'
}
export function taskDuration(j: Item, now: number) {
  const start = Date.parse(j.created_at)
  const end = taskGroup(j) === 'active' ? now : Date.parse(j.updated_at)
  if (!Number.isFinite(start) || !Number.isFinite(end)) return '—'
  const seconds = Math.max(0, Math.floor((end - start) / 1000))
  if (seconds < 60) return `${seconds}秒`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}分${seconds % 60}秒`
  return `${Math.floor(seconds / 3600)}小时${Math.floor(seconds % 3600 / 60)}分`
}
export function byteLabel(n?: number) {
  if (typeof n !== 'number' || !Number.isFinite(n)) return '—'
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`
  if (n >= 1024 ** 2) return `${(n / 1024 ** 2).toFixed(1)} MB`
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${Math.max(0, n)} B`
}
export function receivedItems(j: Item): Array<{ id: string, status: string }> {
  if (!Array.isArray(j.result?.datasets)) return []
  return j.result.datasets.filter((r: unknown) => Array.isArray(r) && typeof r[0] === 'string' && typeof r[1] === 'string').map((r: string[]) => ({ id: r[0], status: r[1] }))
}
export function receiveSummary(j: Item) {
  const rows = receivedItems(j)
  if (!rows.length) return ''
  const added = rows.filter(r => r.status === 'ok').length
  const existing = rows.filter(r => r.status === '本机已有跳过').length
  return `新入库 ${added} 条 · 本机已有 ${existing} 条 · 其他跳过 ${rows.length - added - existing} 条`
}
export function sortTasks(jobs: Item[]) {
  return [...jobs].sort((a, b) => Number(taskGroup(b) === 'active') - Number(taskGroup(a) === 'active') || (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0))
}

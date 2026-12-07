import type {Item} from './platform-api'
export type TaskGroup='active'|'attention'|'done'|'stopped'|'unknown'
export const isExportJob=(j:Item)=>j.kind==='dataset-export'
export function taskGroup(j:Item):TaskGroup{
  if(['QUEUED','RUNNING','FINALIZING'].includes(j.state))return 'active'
  if(['FAILED','RETRYABLE'].includes(j.state))return 'attention'
  if(j.state==='SUCCEEDED')return 'done'
  if(['CANCELLED','INTERRUPTED'].includes(j.state))return 'stopped'
  return 'unknown'
}
export function taskStatus(j:Item){return ({QUEUED:'校验源数据',RUNNING:'正在生成训练集',FINALIZING:'正在封存',SUCCEEDED:'已完成',FAILED:'失败，需处理',CANCELLED:'已取消',INTERRUPTED:'已中断'} as Record<string,string>)[j.state]||'状态待确认'}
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
export function sortTasks(jobs: Item[]) {
  return [...jobs].sort((a, b) => Number(taskGroup(b) === 'active') - Number(taskGroup(a) === 'active') || (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0))
}

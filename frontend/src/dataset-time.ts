export type TimedDataset = {episode_id: string, task?: string, created_at?: string, started_at?: string, ended_at?: string, saved_at?: string}
const dayFormat = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit', day:'2-digit'})
const clockFormat = new Intl.DateTimeFormat('en-GB', {timeZone:'Asia/Shanghai', hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false})

export function datasetTime(row: TimedDataset) {
  for (const field of ['created_at','started_at','ended_at','saved_at'] as const) {
    const value = row[field]
    if (!value) continue
    const milliseconds = Date.parse(value)
    if (!Number.isFinite(milliseconds)) continue
    const date = new Date(milliseconds)
    return {milliseconds, day:dayFormat.format(date), clock:clockFormat.format(date), iso:date.toISOString(), field}
  }
  return null
}

export function datasetDateTime(row: TimedDataset) {
  const time = datasetTime(row)
  return time ? `${time.day} ${time.clock}` : '时间未知'
}

export function filterDatasets<T extends TimedDataset & {category?: string}>(rows: T[], query='', category='', day='') {
  const needle = query.trim().toLowerCase()
  return rows.filter(row => (!category || row.category===category)
    && (!day || (datasetTime(row)?.day ?? 'unknown')===day)
    && `${row.task || ''} ${row.episode_id} ${datasetDateTime(row)}`.toLowerCase().includes(needle))
    .sort((a,b) => (datasetTime(b)?.milliseconds ?? -Infinity)-(datasetTime(a)?.milliseconds ?? -Infinity) || a.episode_id.localeCompare(b.episode_id))
}

export function datasetDateGroups<T extends TimedDataset>(rows: T[]) {
  const groups = new Map<string,{day:string,label:string,items:T[]}>()
  const sorted = [...rows].sort((a,b) => (datasetTime(b)?.milliseconds ?? -Infinity)-(datasetTime(a)?.milliseconds ?? -Infinity) || a.episode_id.localeCompare(b.episode_id))
  for (const row of sorted) {
    const day = datasetTime(row)?.day ?? 'unknown'
    if (!groups.has(day)) groups.set(day, {day,label:day==='unknown'?'时间未知':day,items:[]})
    groups.get(day)!.items.push(row)
  }
  return [...groups.values()]
}

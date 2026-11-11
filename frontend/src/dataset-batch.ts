export type DatasetChoice = { episode_id: string, task?: string }

export type DatasetListKind = 'recordings' | 'training'
type DatasetFormat = { episode_id?: string, source_kind?: string, files?: { path: string }[] }

export function hasLeRobotData(dataset: DatasetFormat) {
  return Array.isArray(dataset.files) && dataset.files.some(file => file.path === 'lerobot/meta/info.json')
}

export function datasetListKind(dataset: DatasetFormat): DatasetListKind {
  return dataset.source_kind === 'h1-demonstration-bundle' || hasLeRobotData(dataset) ? 'training' : 'recordings'
}
export type DeletionEntry = DatasetChoice & {
  status: 'checking' | 'ready' | 'blocked' | 'failed' | 'uncertain' | 'trashed' | 'purged'
  manifest_hash?: string
  bytes?: number
  error?: string
}
export type DatasetApi = (path: string, method?: string, body?: unknown) => Promise<any>

export function selectedDatasets<T extends DatasetChoice>(visible: T[], picked: Set<string>): T[] {
  return visible.filter(row => picked.has(row.episode_id))
}

// Toggle only this group's visible IDs, preserving selection in other groups.
export function toggleDatasetGroup(rows: DatasetChoice[], picked: Set<string>): Set<string> {
  const ids = [...new Set(rows.map(row => row.episode_id))]
  const clear = ids.length>0 && ids.every(id => picked.has(id))
  const next = new Set(picked)
  for (const id of ids) clear ? next.delete(id) : next.add(id)
  return next
}

export function deletionEntries(rows: DatasetChoice[]): DeletionEntry[] {
  return [...new Map(rows.map(row => [row.episode_id, row])).values()]
    .map(row => ({ episode_id: row.episode_id, task: row.task, status: 'checking' }))
}

function datasetPath(scope: string, id: string, operation: string) {
  const prefix = scope ? `devices/${encodeURIComponent(scope)}/proxy/` : ''
  return `${prefix}datasets/${encodeURIComponent(id)}/${operation}`
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

export async function checkDeletion(entry: DeletionEntry, scope: string, api: DatasetApi): Promise<DeletionEntry> {
  try {
    const info = await api(datasetPath(scope, entry.episode_id, 'deletion-check'))
    return checkedEntry(entry, info)
  } catch (error) {
    return { ...entry, status: 'failed', error: errorText(error) }
  }
}

export function checkedEntry(entry: DeletionEntry, info: any): DeletionEntry {
  if (info?.episode_id !== entry.episode_id || typeof info.manifest_hash !== 'string' || !info.manifest_hash || !Array.isArray(info.blockers)) {
    return { ...entry, status: 'failed', error: '删除检查结果不完整，请关闭后重新检查' }
  }
  return { ...entry, manifest_hash: info.manifest_hash, bytes: info.bytes,
    status: info.blockers.length ? 'blocked' : 'ready',
    error: info.blockers.map((b: { reason: string, id: string }) => `${b.reason} · ${b.id?.slice(0, 12) || ''}`).join('；') }
}

export async function checkTrashEntries(entries: DeletionEntry[], scope: string, api: DatasetApi): Promise<DeletionEntry[]> {
  try {
    const prefix = scope ? `devices/${encodeURIComponent(scope)}/proxy/` : ''
    const rows = await api(prefix + 'dataset-trash')
    if (!Array.isArray(rows)) throw Error('回收站检查结果不完整')
    const byId = new Map(rows.map(info => [info.episode_id, info]))
    return entries.map(entry => checkedEntry(entry, byId.get(entry.episode_id)))
  } catch (error) {
    return entries.map(entry => ({ ...entry, status: 'failed', error: errorText(error) }))
  }
}

export async function trashDeletion(entry: DeletionEntry, scope: string, api: DatasetApi, operation: 'trash' | 'purge' = 'trash'): Promise<DeletionEntry> {
  if (entry.status !== 'ready' || !entry.manifest_hash) return entry
  try {
    await api(datasetPath(scope, entry.episode_id, operation), 'POST', { confirm: true, manifest_hash: entry.manifest_hash, ...(operation === 'purge' ? { episode_id: entry.episode_id } : {}) })
    return { ...entry, status: operation === 'purge' ? 'purged' : 'trashed', error: undefined }
  } catch (error) {
    // A lost response does not prove that the server did not complete the operation.
    return { ...entry, status: 'uncertain', error: errorText(error) }
  }
}

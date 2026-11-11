type Params = Record<string, any>
const keys = ['async_replan','policy_chunk_points','work_entry','velocity','fps','ttl_ms',
  'open_ended','duration_s','start_mode','velocity_mode','speed_mode','continuous','cameras','backend','transport']

export function policyRunParams(hardware: boolean, previous?: Params): Params {
  const result: Params = {
    async_replan: previous ? false : hardware,
    policy_chunk_points: previous ? null : hardware ? 16 : null,
    work_entry: previous ? 'home' : hardware ? 'nearest' : 'home',
    velocity: .05, fps: 5, ttl_ms: 1000,
    open_ended: previous ? false : true, duration_s: 60,
  }
  if (previous) for (const key of keys) {
    if (Object.prototype.hasOwnProperty.call(previous, key)) result[key] = previous[key]
  }
  return result
}

export function policyRunSummary(spec: Params = {}): string {
  if (spec.observe_only) return '真实相机观测 · 只推理，不发动作'
  return (spec.async_replan ? '运动中持续观测与推理' : '分段取观测与推理') +
    (spec.policy_chunk_points ? ' · 每块 ' + spec.policy_chunk_points + ' 点交接' : ' · 按时长截取动作段') +
    (spec.work_entry === 'nearest' ? ' · 就近进入作业位' : ' · 先回 HOME')
}

export function isTrainingMetric(value: unknown): value is { step: number, loss: number } {
  if (!value || typeof value !== 'object') return false
  const row = value as Record<string, unknown>
  return typeof row.step === 'number' && Number.isFinite(row.step) &&
    typeof row.loss === 'number' && Number.isFinite(row.loss) &&
    (row.phase === undefined || row.phase === 'training')
}

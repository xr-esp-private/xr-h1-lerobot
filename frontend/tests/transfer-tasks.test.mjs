import { test } from 'node:test'
import assert from 'node:assert/strict'
import { transferKindOf, taskGroup, canRetry, canRemove, taskStatus, transferredBytes, transferPercent, taskDuration, taskTime, receiveSummary, sortTasks } from '../src/transfer-tasks.ts'

test('model sends are distinct from recording retrieval and dataset export', () => {
  assert.equal(transferKindOf({ kind: 'transfer', spec: { kind: 'model' } }), 'model')
  assert.equal(transferKindOf({ kind: 'receive' }), 'data')
  assert.equal(transferKindOf({ kind: 'dataset-export' }), 'export')
})

test('export without byte progress never displays a fabricated percentage', () => {
  assert.equal(transferPercent({ kind: 'dataset-export', state: 'RUNNING', progress: 0 }), null)
  assert.equal(transferPercent({ kind: 'receive', state: 'TRANSFERRING', progress: 50 }), null)
  assert.equal(transferPercent({ kind: 'receive', state: 'VERIFYING', total_bytes: 100, bytes_received: 100 }), null)
  assert.equal(taskStatus({ kind: 'dataset-export', state: 'RUNNING', note: 'outdated validation note' }), '正在生成训练集')
})

test('send and receive progress use the corresponding byte counter', () => {
  const sent = { kind: 'transfer', state: 'TRANSFERRING', bytes_sent: 30, bytes_received: 90, total_bytes: 100 }
  assert.equal(transferredBytes(sent), 30)
  assert.equal(transferPercent(sent), 30)
  assert.equal(transferPercent({ ...sent, kind: 'receive' }), 90)
  assert.equal(transferPercent({ ...sent, bytes_sent: 200 }), 100)
})

test('cancelled tasks are separate from failures; pending retry is not active', () => {
  assert.equal(taskGroup({ state: 'CANCELLED' }), 'stopped')
  assert.equal(taskGroup({ state: 'INTERRUPTED' }), 'stopped')
  assert.equal(taskGroup({ state: 'RETRYABLE' }), 'attention')
  assert.equal(taskGroup({ state: 'VERIFYING' }), 'active')
  assert.equal(taskGroup({ state: 'unexpected' }), 'unknown')
})

test('retry and record removal match terminal task states', () => {
  assert.equal(canRetry({ kind: 'dataset-export', state: 'FAILED' }), true)
  assert.equal(canRetry({ kind: 'receive', state: 'RETRYABLE' }), true)
  assert.equal(canRetry({ kind: 'training', state: 'FAILED' }), false)
  assert.equal(canRemove({ kind: 'receive', state: 'VERIFYING' }), false)
  assert.equal(canRemove({ kind: 'receive', state: 'RETRYABLE' }), true)
})

test('retryable duration freezes at the last backend update', () => {
  const job = { state: 'RETRYABLE', created_at: '2026-11-04T01:00:00Z', updated_at: '2026-11-04T01:01:10Z' }
  assert.equal(taskDuration(job, Date.parse('2026-11-05T00:00:00Z')), '1分10秒')
  assert.equal(taskDuration({ state: 'RUNNING' }, Date.now()), '—')
})

test('batch completion preserves partial imports, existing copies and skipped results', () => {
  assert.equal(receiveSummary({ result: { datasets: [['a', 'ok'], ['b', '本机已有跳过'], ['c', '包内无数据跳过'], ['d', '已存在不同版本跳过']] } }), '新入库 1 条 · 本机已有 1 条 · 其他跳过 2 条')
  assert.equal(receiveSummary({ result: {} }), '')
})

test('running tasks stay ahead of newer history without mutating API order', () => {
  const jobs = [{ id: 'done', state: 'SUCCEEDED', created_at: '2026-11-04T01:00:00Z' }, { id: 'active', state: 'RUNNING', created_at: '2026-11-03T01:00:00Z' }]
  assert.deepEqual(sortTasks(jobs).map(j => j.id), ['active', 'done'])
  assert.equal(jobs[0].id, 'done')
})

test('task timestamps consistently show Shanghai time and handle missing dates', () => {
  assert.equal(taskTime('2026-11-04T02:00:00Z'), '2026/11/04 10:00:00')
  assert.equal(taskTime('invalid'), '时间未知')
  assert.equal(taskTime(), '时间未知')
})

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { datasetListKind, hasLeRobotData, selectedDatasets, toggleDatasetGroup, deletionEntries, checkDeletion, checkTrashEntries, trashDeletion } from '../src/dataset-batch.ts'

test('selecting and clearing a date/task group preserves other group selections', () => {
  const group=[{episode_id:'today-a'},{episode_id:'today-b'},{episode_id:'today-a'}]
  const before=new Set(['yesterday','today-a'])
  const all=toggleDatasetGroup(group,before)
  assert.deepEqual([...all],['yesterday','today-a','today-b'])
  assert.deepEqual([...toggleDatasetGroup(group,all)],['yesterday'])
  assert.deepEqual([...before],['yesterday','today-a'])
})

test('group selection uses only supplied search results; an empty result is a no-op', () => {
  const before=new Set(['selected-outside-search'])
  const picked=toggleDatasetGroup([{episode_id:'visible-result'}],before)
  assert.deepEqual([...picked],['selected-outside-search','visible-result'])
  assert.deepEqual([...toggleDatasetGroup([],picked)],[...picked])
})

test('selection and batch snapshot exclude hidden rows, deduplicate, and retain names', () => {
  const rows = [{ episode_id: 'visible', task: 'first' }]
  const picked = new Set(['visible', 'hidden-on-other-device'])
  assert.deepEqual(selectedDatasets(rows, picked), rows)
  const snapshot = deletionEntries([...rows, ...rows])
  rows[0].task = 'changed after confirmation'
  assert.equal(snapshot.length, 1)
  assert.equal(snapshot[0].task, 'first')
})

test('remote preflight and deletion retain the confirmed device, ID and version', async () => {
  const calls = []
  const api = async (...args) => { calls.push(args); return { episode_id: 'record', manifest_hash: 'v1', bytes: 42, blockers: [] } }
  const entry = await checkDeletion(deletionEntries([{episode_id:'record'}])[0], 'collector-one', api)
  const result = await trashDeletion(entry, 'collector-one', api)
  assert.equal(result.status, 'trashed')
  assert.deepEqual(calls, [['devices/collector-one/proxy/datasets/record/deletion-check'], ['devices/collector-one/proxy/datasets/record/trash', 'POST', {confirm:true,manifest_hash:'v1'}]])
})

test('blocked and malformed preflight entries never issue deletion requests', async () => {
  const base = deletionEntries([{episode_id:'record'}])[0]
  const blocked = await checkDeletion(base, '', async () => ({episode_id:'record',manifest_hash:'v1',blockers:[{reason:'模型仍关联此数据',id:'model'}]}))
  assert.equal(blocked.status, 'blocked')
  assert.match(blocked.error, /模型/)
  const malformed = await checkDeletion(base, '', async () => ({episode_id:'different-record',manifest_hash:'v1',blockers:[]}))
  assert.equal(malformed.status, 'failed')
  for (const entry of [blocked, malformed]) {
    assert.equal((await trashDeletion(entry, '', async () => {throw Error('must never call')})).status, entry.status)
  }
})

test('lost responses remain unconfirmed while other records can succeed', async () => {
  const entries = ['first','second'].map(episode_id => ({episode_id,status:'ready',manifest_hash:'confirmed-version'}))
  const api = async path => { if (path.includes('/first/')) throw Error('数据版本已变化'); return {} }
  const results = []
  for (const entry of entries) results.push(await trashDeletion(entry, '', api))
  assert.equal(results[0].status, 'uncertain')
  assert.match(results[0].error, /版本/)
  assert.equal(results[1].status, 'trashed')
})

test('empty-trash only purges the confirmed snapshot with each original ID and version', async () => {
  const calls=[]
  const api=async (...args)=>{calls.push(args);return [{episode_id:'confirmed',manifest_hash:'trash-version',blockers:[]},{episode_id:'later-record',manifest_hash:'newer',blockers:[]}]}
  const entries=await checkTrashEntries(deletionEntries([{episode_id:'confirmed'}]),'collector',api)
  assert.equal(entries.length,1)
  assert.equal((await trashDeletion(entries[0],'collector',api,'purge')).status,'purged')
  assert.deepEqual(calls,[['devices/collector/proxy/dataset-trash'],['devices/collector/proxy/datasets/confirmed/purge','POST',{confirm:true,manifest_hash:'trash-version',episode_id:'confirmed'}]])
})

test('recordings and LeRobot training sets have separate deletion selections', () => {
  const raw = {episode_id:'raw',source_kind:'h1-follow',category:'trainable',files:[{path:'observations.jsonl'}]}
  const exported = {episode_id:'exported',source_kind:'h1-demonstration-bundle',files:[{path:'lerobot/meta/info.json'}]}
  const legacy = {episode_id:'legacy',files:[{path:'lerobot/meta/info.json'}]}
  const rows = [raw, exported, legacy]
  const picked = new Set(rows.map(row => row.episode_id))
  assert.equal(hasLeRobotData(raw), false)
  assert.equal(hasLeRobotData(legacy), true)
  assert.deepEqual(selectedDatasets(rows.filter(row => datasetListKind(row)==='training'), picked), [exported, legacy])
  assert.deepEqual(selectedDatasets(rows.filter(row => datasetListKind(row)==='recordings'), picked), [raw])
  assert.equal(datasetListKind({source_kind:'h1-demonstration-bundle'}), 'training')
})

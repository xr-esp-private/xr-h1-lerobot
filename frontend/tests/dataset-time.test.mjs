import {test} from 'node:test'
import assert from 'node:assert/strict'
import {datasetTime,datasetDateTime,datasetDateGroups,filterDatasets} from '../src/dataset-time.ts'

test('groups by Beijing day across UTC midnight, newest first without mutating rows',()=>{
  const rows=[{episode_id:'old',created_at:'2026-11-04T15:59:59Z'},{episode_id:'new',created_at:'2026-11-04T16:00:01Z'}]
  const groups=datasetDateGroups(rows)
  assert.deepEqual(groups.map(g=>g.day),['2026-11-05','2026-11-04'])
  assert.equal(datasetDateTime(rows[1]),'2026-11-05 00:00:01')
  assert.equal(rows[0].episode_id,'old')
})

test('sorts actual instants, not offset strings, and breaks equal-time ties by ID',()=>{
  const rows=[{episode_id:'earlier',created_at:'2026-11-05T09:00:00+08:00'},{episode_id:'b',created_at:'2026-11-05T02:00:00Z'},{episode_id:'a',created_at:'2026-11-05T10:00:00+08:00'}]
  assert.deepEqual(filterDatasets(rows).map(d=>d.episode_id),['a','b','earlier'])
})

test('fallback times are explicit and missing times remain unknown at the end',()=>{
  const rows=[{episode_id:'missing'},{episode_id:'fallback',created_at:'invalid',ended_at:'2026-11-05T02:00:00Z'}]
  assert.equal(datasetTime(rows[1]).field,'ended_at')
  assert.equal(datasetDateTime(rows[0]),'时间未知')
  assert.deepEqual(datasetDateGroups(rows).map(g=>g.day),['2026-11-05','unknown'])
  assert.equal(filterDatasets(rows,'','','unknown')[0].episode_id,'missing')
})

test('date, category and date/name/ID search compose without selecting other days',()=>{
  const rows=[{episode_id:'one',task:'苹果',category:'trainable',created_at:'2026-11-05T02:00:00Z'},{episode_id:'two',task:'苹果',category:'trainable',created_at:'2026-11-04T02:00:00Z'}]
  assert.deepEqual(filterDatasets(rows,'10:00','trainable','2026-11-05').map(d=>d.episode_id),['one'])
  assert.equal(filterDatasets(rows,'苹果','','2026-11-04')[0].episode_id,'two')
  assert.equal(filterDatasets(rows,'one','','2026-11-04').length,0)
})

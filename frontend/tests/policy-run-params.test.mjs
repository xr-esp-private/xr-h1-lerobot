import {test} from 'node:test'
import assert from 'node:assert/strict'
import {policyRunParams,policyRunSummary} from '../src/policy-run-params.ts'

test('new hardware starts use live parallel observations and a full 16 point handoff',()=>{
 const p=policyRunParams(true)
 assert.equal(p.async_replan,true);assert.equal(p.policy_chunk_points,16)
 assert.equal(p.work_entry,'nearest');assert.equal(p.open_ended,true)
 assert.equal(policyRunParams(false).work_entry,'home')
})
test('retry preserves finite duration, explicit serial settings, cameras and selected speed',()=>{
 const source={async_replan:false,policy_chunk_points:8,work_entry:'nearest',velocity:.07,fps:4,
  transport:'ros2',backend:'torch',ttl_ms:900,open_ended:false,duration_s:45,cameras:['head','left']}
 const p=policyRunParams(true,source)
 for(const [key,value] of Object.entries(source))assert.deepEqual(p[key],value)
 assert.equal(source.duration_s,45)
})
test('retry preserves parallel settings and an explicit null chunk setting',()=>{
 assert.equal(policyRunParams(true,{async_replan:true,policy_chunk_points:16}).policy_chunk_points,16)
 assert.equal(policyRunParams(true,{async_replan:false,policy_chunk_points:null}).policy_chunk_points,null)
 assert.match(policyRunSummary({async_replan:false,policy_chunk_points:null}),/分段取观测/)
 assert.match(policyRunSummary({async_replan:true,policy_chunk_points:16}),/16/)
})

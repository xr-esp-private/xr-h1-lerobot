import {test} from 'node:test'
import assert from 'node:assert/strict'
import {defaultPort,findPort,samePort,connectBlocker,connectionStatus,portConflict} from '../src/leader-connections.ts'
const left={id:'L',path:'/dev/ttyMasterCANL',node:'/dev/ttyACM0',preferred_side:'left',readable:true,writable:true}
const right={id:'R',path:'/dev/ttyMasterCANR',node:'/dev/ttyACM1',preferred_side:'right',readable:true,writable:true}
const inventory={devices:[left,right],config:{left:{device_id:'R',baudrate:921600}}}
const selected={left:'L',right:'R'}
test('official side binding outranks saved port without guessing unbound devices',()=>{
 assert.equal(defaultPort('left',inventory),'L');assert.equal(defaultPort('right',inventory),'R')
 assert.equal(defaultPort('right',{devices:[{id:'unknown'}],config:{}}),'')
})
test('saved aliases normalize to API id and unplugged saved ports remain identifiable',()=>{
 assert.equal(defaultPort('left',{devices:[{id:'stable',path:'/dev/serial/by-id/x',node:'/dev/ttyACM2'}],config:{left:{device_id:'/dev/ttyACM2'}}}),'stable')
 assert.equal(defaultPort('left',{devices:[],config:{left:{device_id:'unplugged'}}}),'unplugged')
})
test('actual node and path identities reject duplicate aliases',()=>{
 const alias={id:'alias',path:'/dev/serial/by-path/a',node:left.node}
 const inv={...inventory,devices:[...inventory.devices,alias]}
 assert(samePort(left,alias));assert(portConflict('left',left,inv,{}, {left:'L',right:'alias'}))
 assert.match(connectBlocker('left',inv,{}, {left:'L',right:'alias'}),/同一个设备/)
 assert(portConflict('right',alias,inv,{arms:{left:{device_id:'L',connected:true}}},{left:'',right:'alias'}))
})
test('no device, no selection, vanished device and permissions have distinct reasons',()=>{
 assert.match(connectBlocker('left',{devices:[],config:{}},{},{left:'',right:''}),/未检测到串口设备/)
 assert.match(connectBlocker('left',inventory,{}, {left:'',right:'R'}),/请选择串口/)
 assert.match(connectBlocker('left',inventory,{}, {left:'gone',right:'R'}),/所选串口未检测到/)
 assert.match(connectBlocker('left',{...inventory,devices:[{...left,writable:false},right]}, {}, selected),/读写权限/)
 assert.equal(connectionStatus('left',{...inventory,devices:[{...left,writable:false},right]}, {}, selected).label,'权限不足')
})
test('serial open is not feedback ready; native input needs six motors plus fresh handheld',()=>{
 const state={source_layout:'vendor-handheld-v1',arms:{left:{connected:true}},joints:[],handheld:{}}
 assert.equal(connectionStatus('left',inventory,state,selected).label,'已连接 · 等待反馈')
 state.joints=Array.from({length:6},(_,i)=>({name:'left_joint_'+(i+1),feedback_fresh:true,raw_valid:false,status:1}))
 assert.equal(connectionStatus('left',inventory,state,selected).label,'已连接 · 等待反馈')
 state.handheld.left={fresh:true}
 assert.equal(connectionStatus('left',inventory,state,selected).label,'反馈就绪')
 state.joints[0].feedback_fresh=false
 assert.equal(connectionStatus('left',inventory,state,selected).label,'已连接 · 等待反馈')
})
test('motor-only layout requires all seven fresh axes, not merely a sample count',()=>{
 const state={arms:{left:{connected:true}},joints:Array.from({length:7},(_,i)=>({name:'left_joint_'+(i+1),feedback_fresh:true}))}
 assert.equal(connectionStatus('left',inventory,state,selected).label,'反馈就绪')
 state.joints[6].name='left_joint_1'
 assert.equal(connectionStatus('left',inventory,state,selected).label,'已连接 · 等待反馈')
})
test('backend errors and pending operations remain explicit',()=>{
 assert.equal(connectionStatus('left',inventory,{},selected,'示教串口已被占用').label,'串口被占用')
 assert.equal(connectionStatus('left',inventory,{},selected,'[Errno 13] Permission denied').label,'权限不足')
 assert.equal(connectionStatus('left',inventory,{},selected,'','connect').label,'正在连接')
 assert.equal(connectionStatus('left',inventory,{},selected,'','disconnect').label,'正在断开')
 assert.equal(connectionStatus('left',inventory,{arms:{left:{connected:true,error:'读取失败'}}},selected).label,'连接异常')
})

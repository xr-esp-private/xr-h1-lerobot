export type Side = 'left' | 'right'
export type Port = {id:string;path?:string;node?:string;preferred_side?:string;readable?:boolean;writable?:boolean}
export type Inventory = {devices:Port[];config:Record<string,{device_id?:string;baudrate?:number}>}
type State = Record<string,any>
export const otherSide=(side:Side):Side=>side==='left'?'right':'left'
export function findPort(devices:Port[],id?:string){
 return id?devices.find(d=>d.id===id||d.path===id||d.node===id):undefined
}
export function samePort(a?:Port,b?:Port){
 return !!(a&&b&&(a.id===b.id||a.node&&b.node&&a.node===b.node||a.path&&b.path&&a.path===b.path))
}
export function defaultPort(side:Side,inventory:Inventory){
 const bound=inventory.devices.find(d=>d.preferred_side===side)
 const saved=inventory.config[side]?.device_id
 return bound?.id||findPort(inventory.devices,saved)?.id||saved||''
}
export function portConflict(side:Side,port:Port,inventory:Inventory,state:State,selected:Record<Side,string>){
 const other=otherSide(side),connected=state.arms?.[other]
 const connectedId=connected?.device_id
 return samePort(port,findPort(inventory.devices,selected[other]))
  ||!!connectedId&&(port.id===connectedId||samePort(port,findPort(inventory.devices,connectedId)))
}
export function connectBlocker(side:Side,inventory:Inventory,state:State,selected:Record<Side,string>){
 const id=selected[side],device=findPort(inventory.devices,id)
 if(!id)return inventory.devices.length?'请选择串口；未绑定时不会自动猜测左右':'未检测到串口设备，请插入 USB 或检查系统挂载'
 if(!device)return '所选串口未检测到，请检查 USB 连接后刷新设备'
 if(portConflict(side,device,inventory,state,selected))return '该串口与另一侧选择或连接的是同一个设备，请分别选择'
 if(device.readable===false||device.writable===false)return '当前用户没有串口读写权限，请检查设备权限'
 return ''
}
export function connectionStatus(side:Side,inventory:Inventory,state:State,selected:Record<Side,string>,error='',pending=''){
 if(pending)return {label:pending==='connect'?'正在连接':'正在断开',tone:'waiting',detail:'请等待当前操作完成'}
 const arm=state.arms?.[side]
 const problem=arm?.error||(!arm?.connected&&error)
 if(problem){
  const text=String(problem)
  const label=/permission|权限|access is denied|errno 13/i.test(text)?'权限不足':/被占用|busy|exclusive|resource temporarily unavailable|arm_record_node/i.test(text)?'串口被占用':'连接异常'
  return {label,tone:'error',detail:text}
 }
 if(arm?.connected){
  const handheld=state.source_layout==='vendor-handheld-v1',count=handheld?6:7
  const joints=state.joints||[]
  const fresh=Array.from({length:count},(_,i)=>`${side}_joint_${i+1}`).filter(name=>joints.some((j:State)=>j.name===name&&j.feedback_fresh===true)).length
  const handReady=!handheld||state.handheld?.[side]?.fresh===true
  const ready=fresh===count&&handReady
  return {label:ready?'反馈就绪':'已连接 · 等待反馈',tone:ready?'ready':'waiting',detail:`电机反馈 ${fresh}/${count}${handheld?' · '+(handReady?'手柄反馈正常':'等待手柄反馈'):''}；仅查询连接`}
 }
 const blocker=connectBlocker(side,inventory,state,selected)
 if(blocker){
  const device=findPort(inventory.devices,selected[side])
  const label=!selected[side]?(inventory.devices.length?'未选择串口':'未检测到设备'):!device?'设备未挂载':portConflict(side,device,inventory,state,selected)?'串口冲突':'权限不足'
  return {label,tone:label==='权限不足'||label==='串口冲突'?'error':'idle',detail:blocker}
 }
 const device=findPort(inventory.devices,selected[side])!
 const bound=device.preferred_side
 return {label:'待手动连接',tone:'idle',detail:bound?(bound===side?'已选择本侧 USB 绑定':'所选设备绑定为另一侧，请核对实体左右臂'):'已选择串口，请核对实体左右臂'}
}

<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {api,type Item} from './platform-api'
import CaptureCameraPreview from './CaptureCameraPreview.vue'
import GripDiagram from './GripDiagram.vue'
const props=defineProps<{state:Item;peers:Item[];wiredOnly?:boolean}>()
const emit=defineEmits<{enabled:[value:boolean],lockState:[kind:''|'session'|'holding'],data:[device:string],calibration:[source:string]}>()
const status=ref<Item>({state:'DISABLED',voice:{},holding:{state:'RELEASED'}})
const task=ref('苹果按颜色分类'),target=ref(''),cameras=ref(['left','right','head']),startSide=ref('left'),startBit=ref(0),stopSide=ref('left'),stopBit=ref(1),saveSide=ref('left'),saveBit=ref(2),activeHigh=ref(true),singleSide=ref(props.wiredOnly===true),toggleBit=ref(3),showMap=ref(false),gravityComp=ref(true)
const activeSide=ref('both'),toggleSide=ref('left')
const MOTIONS=['forward','backward','turn_left','turn_right'] as const
const motionNames:Record<string,string>={forward:'前进',backward:'后退',turn_left:'原地左转',turn_right:'原地右转'}
const motionBindings=ref<Record<string,{side:string;direction:string}>>(Object.fromEntries(MOTIONS.map(name=>[name,{side:'',direction:'上'}])))
const motionBits=ref<Record<string,number>>({})
const linearSpeed=ref(.1),angularSpeed=ref(.4),publishHz=ref(10)
const sideName=(side:string)=>side==='left'?'左手柄':'右手柄'
const busy=ref(false),error=ref(''),confirmed=ref(false),heard=ref(false),supported=ref(false)
const stoppingPark=ref(false),motionButtons=ref(false)
watch(()=>status.value.enabled,(value,previous)=>{if(previous&&!value)motionButtons.value=false})
defineExpose({openMapping:()=>{error.value='';showMap.value=true}})
async function changeMotionButtons(){if(!status.value.enabled)return;await perform(async()=>{status.value=await api(path+'/motion-buttons','POST',{enabled:motionButtons.value})});motionButtons.value=!!status.value.motion_buttons_enabled}
const startDir=ref('上'),testDirection=ref('return'),stopDir=ref('下'),saveDir=ref('左'),toggleDir=ref('右')
const DIRS=['上','下','左','右','中']
const GLYPH2DIR:Record<string,string>={'上':'up','下':'down','左':'left','右':'right','中':'center'}
const DEFAULT_DIR_BITS:Record<string,number>={up:3,down:1,left:4,right:2,center:0}
const scopeLabel=computed(()=>activeSide.value==='left'?'左臂':activeSide.value==='right'?'右臂':'双臂')
const keyName=(side:string,direction:string)=>`${sideName(side)}·${direction}键`
const startKey=computed(()=>keyName(startSide.value,startDir.value))
const stopKey=computed(()=>keyName(stopSide.value,stopDir.value))
const saveKey=computed(()=>keyName(saveSide.value,saveDir.value))
const toggleKey=computed(()=>keyName(toggleSide.value,toggleDir.value))
const switchHint=computed(()=>activeSide.value==='both'
 ?`按【${toggleKey.value}】交替选择左右示教臂，先保持当前侧，再释放另一侧；保存姿态时统一保持`
 :`按【${toggleKey.value}】切换${scopeLabel.value}的卸力/保持，另一侧保持作业姿态`)
const mapDialog=ref<HTMLDialogElement|null>(null)
const mappingRefs={startSide,startDir,stopSide,stopDir,saveSide,saveDir,toggleSide,toggleDir,activeHigh,linearSpeed,angularSpeed,publishHz}
let mapBeforeOpen:{values:Record<string,string|number|boolean>;motions:typeof motionBindings.value}|null=null
watch(showMap,open=>{
 if(open){
  mapBeforeOpen={values:Object.fromEntries(Object.entries(mappingRefs).map(([name,value])=>[name,value.value])),motions:JSON.parse(JSON.stringify(motionBindings.value))}
  mapDialog.value?.showModal()
 }else{
  if(mapBeforeOpen){
   for(const [name,value] of Object.entries(mappingRefs))value.value=mapBeforeOpen.values[name]
   motionBindings.value=mapBeforeOpen.motions
   mapBeforeOpen=null
  }
  mapDialog.value?.close()
 }
})
function closeMapOnBackdrop(event:MouseEvent){
 const dialog=mapDialog.value
 if(busy.value||!dialog||event.target!==dialog)return
 const box=dialog.getBoundingClientRect()
 if(event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom)showMap.value=false
}
watch(activeSide,side=>{if(side!=='both'){singleSide.value=true;cameras.value=['head',side]}else cameras.value=['left','right','head']},{flush:'sync'})
const labels:Record<string,string>={DISABLED:'未启用',PREPARING:'准备跟随会话',ADJUSTING:'跟随调姿中 · 拖臂自动录轨迹',SAVING_POSE:'正在记录作业姿态',RETURNING:'返回固定作业姿态 · 请配合',GOING_SAFE:'沿轨迹前往作业姿态 · 整机跟随',HOLDING:'已受力保持 · 等待录制',STARTING:'准备本段录制',RECORDING:'正在录制',STOPPING:'结束本段并保持',SEALING:'保存片段中',FAULT:'采集已中断'}
const diagramAction=(side:string,bit:number,preview=false):string=>{
 const c=status.value.config
 for(const name of ['start','stop','save','toggle']){
  if(name==='toggle'&&!(preview?singleSide.value:c?.single_side))continue
  const selected=preview?{side:({start:startSide,stop:stopSide,save:saveSide,toggle:toggleSide}[name]!).value,bit:bitOf(side,({start:startDir,stop:stopDir,save:saveDir,toggle:toggleDir}[name]!).value)}:c?.[name]
  if((selected?.side??(name==='toggle'&&selected?'left':undefined))===side&&selected.bit===bit)return name
 }
 for(const name of MOTIONS){
  const binding=preview?motionBindings.value[name]:c?.base_motion?.[name]
  if(binding?.side===side&&(preview?bitOf(side,binding.direction):binding.bit)===bit)return name
 }
 return ''
}
const diagramLabel=(side:string,bit:number,preview=false)=>{
 const action=diagramAction(side,bit,preview)
 if(action==='toggle')return (preview?activeSide.value:status.value.active_side??activeSide.value)==='both'?'左右切换':'卸力/保持'
 return ({start:'开始录制',stop:'结束保存',save:'记录姿态'} as Record<string,string>)[action]||motionNames[action]||''
}
const bitLabel=(side:string,bit:number)=>diagramLabel(side,bit,true)
const appliedBitLabel=(side:string,bit:number)=>diagramLabel(side,bit)
const gripCollapsed=ref(localStorage.getItem('grip-card-collapsed')==='1')
const calib=computed(()=>status.value.button_calibration)
const calibrated=computed(()=>!!(calib.value?.left&&calib.value?.right))
const bitOf=(side:string,glyph:string)=>{const c=calib.value?.[side];const d=GLYPH2DIR[glyph];return typeof c?.[d]==='number'?c[d]:DEFAULT_DIR_BITS[d]}
const glyphOf=(side:string,bit:number)=>{const c=calib.value?.[side];return DIRS.find(g=>(typeof c?.[GLYPH2DIR[g]]==='number'?c[GLYPH2DIR[g]]:DEFAULT_DIR_BITS[GLYPH2DIR[g]])===bit)||''}
const syncDirsFromBits=()=>{startDir.value=glyphOf(startSide.value,startBit.value)||startDir.value;stopDir.value=glyphOf(stopSide.value,stopBit.value)||stopDir.value;saveDir.value=glyphOf(saveSide.value,saveBit.value)||saveDir.value;toggleDir.value=glyphOf(toggleSide.value,toggleBit.value)||toggleDir.value}
let calibSynced=''
watch(calib,v=>{const j=v?JSON.stringify(v):'';if(j===calibSynced)return
 const first=calibSynced==='';calibSynced=j
 if(first)return
 const nb=[bitOf(startSide.value,startDir.value),bitOf(stopSide.value,stopDir.value),bitOf(saveSide.value,saveDir.value)]
 if(nb[0]===startBit.value&&nb[1]===stopBit.value&&nb[2]===saveBit.value&&bitOf(toggleSide.value,toggleDir.value)===toggleBit.value)return
 void(async()=>{try{await configure()}catch{syncDirsFromBits()}})()})
const stateHasButtons=(side:string)=>props.state.arms?.[side]?.connected===true&&props.state.handheld?.[side]?.buttons?.length===5&&props.state.handheld?.[side]?.fresh!==false
const pressedButtons=(side:string,preview=false):boolean[]=>stateHasButtons(side)?props.state.handheld[side].buttons.map((value:boolean,bit:number)=>{
 const action=diagramAction(side,bit),c=status.value.config
 const binding=c?.[action]??c?.base_motion?.[action]
 return value===(preview?activeHigh.value:binding?(binding.active_high??true):(c?.start?.active_high??true))
}):[]
const previewButtons=(side:string)=>pressedButtons(side,true)
const gripConnected=computed(()=>['left','right'].some(stateHasButtons))
const missingHandhelds=computed(()=>['left','right'].filter(side=>!stateHasButtons(side)).map(sideName).join('、'))
const missingCalibration=computed(()=>['left','right'].filter(side=>!calib.value?.[side]).map(sideName).join('、'))
const toggleGripCard=()=>{gripCollapsed.value=!gripCollapsed.value;localStorage.setItem('grip-card-collapsed',gripCollapsed.value?'1':'0')}
const AUTO_STATES=['SAVING_POSE','RETURNING','GOING_SAFE','STARTING','STOPPING','SEALING','PREPARING']
const nextHint=computed(()=>{
 const st=status.value.state
 if(status.value.home_release?.active)return st==='UNPOWERING'?'两端已到 HOME，示教臂正在慢卸力':'示教臂带动整机回 HOME，请继续托住'
 if(status.value.trajectory_test?.active)return '联动轨迹测试中，请继续托住示教臂'
 if(st==='FAULT')return '本轮已中断，请先查看故障提示；重新启用后才能使用手柄功能键'
 if(missingHandhelds.value)return `${missingHandhelds.value}反馈未就绪，请先检查对应示教臂连接；图示不作为当前可操作提示`
 if(!calibrated.value)return `${missingCalibration.value}尚未完成按键标定，方向图仅为默认示意；请${status.value.enabled?'先结束本轮，再':''}到“示教标定与运动测试 → 按键标定”核对`
 if(!status.value.enabled)return poseReady.value?'选择采集范围后，点击“使用已存作业姿态 · 启用本轮”；需要重设时点击“重新跟随调姿 · 设置作业姿态”':'选择采集范围并完成声音与承托确认后，点击“进入跟随调姿 · 设置作业姿态”；启用后再按手柄键'
 if(st==='PREPARING'&&status.value.setting_pose&&wiredTarget.value)return '示教臂先回零，整机再从当前位置限速跟到示教姿态。请托住示教臂并让开整机运动区域。'
 if(st==='PREPARING'&&!status.value.setting_pose&&wiredTarget.value)return '示教臂和整机各自从最近的轨迹点前往作业姿态，互不跟随。请让开运动区域。'
 if(AUTO_STATES.includes(st))return '自动流程进行中，请托住示教臂等待（可随时点“结束会话”）'
 if(st==='ADJUSTING')return `${singleSide.value?switchHint.value+'；':''}摆好姿态后长按【${saveKey.value}】1秒保存作业姿态与轨迹`
 if(st==='HOLDING')return status.value.work_pose_ready?`长按【${startKey.value}】1秒开始本段录制`:'尚未回到固定作业姿态，请点击“回作业姿态”'
 if(st==='RECORDING')return `按【${stopKey.value}】结束本段并保存，随后自动返回固定作业姿态`
 return ''
})
// 提示集中显示在右栏：左栏只留操作控件，避免提示越堆越长把按钮挤走。
const notices=computed(()=>{
 const list:{level:'error'|'warn'|'info';text:string}[]=[]
 const st=status.value,home=st.home_release
 if(st.error||error.value)list.push({level:'error',text:error.value||st.error})
 if(st.holding?.error)list.push({level:'error',text:'示教臂保持：'+st.holding.error})
 if(st.base_motion?.error)list.push({level:'error',text:'底盘：'+st.base_motion.error+'；请松开全部运动键后重试。'})
 if(st.base_motion?.stop_pending)list.push({level:'error',text:'底盘停止消息待补发，请检查有线连接和底盘订阅；恢复连接后只补发零速，不恢复运动。'})
 if(home?.error||st.unpower?.error)list.push({level:'error',text:home?.error||st.unpower?.error})
 if(st.trajectory_test?.error)list.push({level:'error',text:'轨迹测试：'+st.trajectory_test.error})
 if(st.mirror_error)list.push({level:'warn',text:'作业姿态已保存，但对侧镜像轨迹未生成：'+st.mirror_error})
 if(activeSide.value!=='both')list.push({level:'info',text:`本轮仅${scopeLabel.value}参与示教；另一侧关节及夹爪保持作业姿态。${switchHint.value}。功能键按已保存的手柄侧生效，不受采集范围限制。`})
 else if(singleSide.value)list.push({level:'info',text:`${switchHint.value}。开始、结束、记录各用独立按键，键位见上方手柄图。`})
 if(activeSide.value==='both'&&(st.mirrored_from||st.start_pose?.return_trajectory?.mirrored))list.push({level:'info',text:`已按${(st.mirrored_from||st.start_pose?.return_trajectory?.demonstrated_side)==='right'?'右':'左'}侧示教镜像对侧轨迹与作业姿态。双臂到位后可开始采集。`})
 if(!home?.active&&home?.result==='completed')list.push({level:'info',text:'双方已回 HOME，示教臂已卸力。'})
 else if(!home?.active&&home?.result==='stopped')list.push({level:'info',text:'联动已停止，请查看示教臂的保持状态。'})
 else if(!home?.active&&st.start_pose?.return_trajectory)list.push({level:'info',text:'结束采集会话后可联动回 HOME。双方到位后，示教臂左右依次慢卸力。'})
 if(st.trajectory_test?.active)list.push({level:'info',text:'仅示教臂测试到位后双臂受力保持：可切换方向继续测，或结束本轮卸力。'})
 list.push({level:'warn',text:'串口或反馈中断会语音提醒并中止采集。断开侧无法保证保持，请立即托住。'})
 return list
})
const diagramReady=computed(()=>!missingHandhelds.value&&calibrated.value&&status.value.enabled&&!status.value.trajectory_test?.active&&!status.value.home_release?.active&&!status.value.switching&&!status.value.worker_busy)
const availableBits=(side:string)=>{
 if(!diagramReady.value&&!status.value.base_motion?.enabled)return []
 const st=status.value.state
 return [0,1,2,3,4].filter(bit=>{
  const action=diagramAction(side,bit)
  if(MOTIONS.includes(action as typeof MOTIONS[number]))return !!status.value.base_motion?.accepting_buttons&&stateHasButtons(side)&&!!calib.value?.[side]&&!status.value.base_motion?.stop_pending
  if(!diagramReady.value)return false
  if(action==='start')return st==='HOLDING'&&status.value.work_pose_ready
  if(action==='stop')return st==='RECORDING'
  if(action==='save')return st==='ADJUSTING'&&status.value.setting_pose
  if(action==='toggle')return ['ADJUSTING','HOLDING','RECORDING'].includes(st)
  return MOTIONS.includes(action as typeof MOTIONS[number])&&['ADJUSTING','HOLDING','RECORDING'].includes(st)&&!status.value.base_motion?.stop_pending
 })
}
const highlightBits=(side:string)=>availableBits(side).filter(bit=>{
 const action=diagramAction(side,bit)
 return action==='start'||action==='stop'||action==='save'||action==='toggle'&&status.value.state==='ADJUSTING'
})
const activeBits=(side:string)=>availableBits(side).filter(bit=>status.value.base_motion?.active&&diagramAction(side,bit)===status.value.base_motion.direction)
const diagramHint=(side:string,bit:number,preview=false)=>{
 const action=diagramAction(side,bit,preview)
 if(!action)return ''
 const timing=action==='start'||action==='save'?'长按1秒':action==='stop'?'按下保存':action==='toggle'?'按住0.2秒':'长按0.3秒'
 if(preview)return timing
 if(!stateHasButtons(side))return '反馈未就绪'
 if(!calib.value?.[side])return '方向待标定'
 if(activeBits(side).includes(bit))return '持续发送中'
 if(availableBits(side).includes(bit))return timing
 if(MOTIONS.includes(action as typeof MOTIONS[number]))return status.value.base_motion?.enabled?'底盘待就绪':'底盘未启用'
 if(!status.value.enabled)return '本轮未启用'
 if(status.value.switching)return '正在切换'
 if(status.value.worker_busy)return '自动流程中'
 if(action==='start'&&status.value.state==='HOLDING')return '等待作业姿态'
 if(action==='save')return '调姿时可用'
 if(action==='stop')return '录制时可用'
 return '当前不可用'
}
const previewHint=(side:string,bit:number)=>diagramHint(side,bit,true)
const poseBlocker = computed(() => {
 const pose = status.value.start_pose
 if (!pose) return '尚未记录'
 if (pose.target_device_id !== target.value) return '所选整机与已存姿态不一致'
 if (pose.action_contract?.coordinate_space==='vendor_joint' && pose.leader_angle_source!=='vendor-handheld-raw-v1') return '旧方向换算保存的姿态，请重新跟随调姿并记录'
 if (!['left','right'].every(side => props.state.arms?.[side]?.connected)) return '请先连接左右示教臂'
 const nativePose = pose.leader_angle_source === 'vendor-handheld-raw-v1'
 if (pose.mapping_version !== props.state.mapping_version || (!nativePose && pose.leader_profile_version !== props.state.leader_profile_version)) return '标定或映射已变化，需重新记录'
 if (nativePose ? props.state.source_layout !== 'vendor-handheld-v1' : !props.state.calibration_ready) return '当前示教适配未就绪'
 return ''
})
const poseReady = computed(() => !poseBlocker.value)
// 2026-11-04 用户:同一作业姿态跨模式复用——单臂缺夹爪初态不再拦启用(启用时按整机当前夹爪反馈补)。
const poseTime=(v:string)=>new Date(v).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
const poseEnv=computed(()=>{const p=status.value.start_pose;if(!p)return ''
 const parts:string[]=[]
 if(typeof p.lift_position_m==='number')parts.push('升降'+p.lift_position_m.toFixed(2)+'m')
 if(p.head&&typeof p.head.pitch_deg==='number')parts.push('头部'+Math.round(p.head.pitch_deg)+'°/'+Math.round(p.head.yaw_deg??0)+'°')
 return parts.length?' · 已录环境 '+parts.join(' '):''})
const cameraNames:Record<string,string>={left:'左相机',right:'右相机',head:'头部相机'}
let timer:ReturnType<typeof setInterval>|undefined,loading=false,initialized=false
const chooseInitialTarget=ref(false)
watch([()=>props.peers,chooseInitialTarget],([devices,pending])=>{
 if(!pending||(!devices.length&&!target.value))return
 if((!target.value||devices[0]?.direct_wired&&!devices.some(device=>device.device_id===target.value))&&devices.length===1)target.value=devices[0].device_id
 chooseInitialTarget.value=false
})
const wiredTarget=computed(()=>!!props.peers.find(p=>p.device_id===target.value&&p.direct_wired))
const fixedTarget = computed(() => props.peers.find(peer => peer.direct_wired))
watch(fixedTarget, robot => {
 if (props.wiredOnly) target.value = robot?.device_id || ''
 else if (robot && !status.value.enabled) target.value = robot.device_id
}, {immediate:true})
const path='leader/handheld-capture'
async function refresh(){if(loading)return;loading=true;try{
 status.value=await api(path);emit('calibration',status.value.button_calibration_source||'saved');if(status.value.enabled)motionButtons.value=!!status.value.motion_buttons_enabled;if(!showMap.value){const motion=status.value.config?.base_motion||{};linearSpeed.value=motion.linear_speed_m_s??.1;angularSpeed.value=motion.angular_speed_rad_s??.4;publishHz.value=motion.publish_hz??10;for(const name of MOTIONS){const b=motion[name];motionBindings.value[name]={side:b?.side||'',direction:b?glyphOf(b.side,b.bit):'上'};if(b)motionBits.value[name]=b.bit}};const holdingState=status.value.holding?.state||'RELEASED';emit('enabled',!!status.value.enabled||holdingState!=='RELEASED');emit('lockState',status.value.enabled?'session':holdingState!=='RELEASED'?'holding':'')
 if(!initialized){const c=status.value.config
  if(c?.task){activeSide.value=c.active_side||'both';task.value=c.task;if(!props.wiredOnly)target.value=c.target_device_id;cameras.value=c.cameras;startSide.value=c.start.side;startBit.value=c.start.bit;stopSide.value=c.stop.side;stopBit.value=c.stop.bit;activeHigh.value=c.start.active_high;if(c.save){saveSide.value=c.save.side;saveBit.value=c.save.bit};singleSide.value=props.wiredOnly===true||!!c.single_side;if(c.toggle){toggleSide.value=c.toggle.side||'left';toggleBit.value=c.toggle.bit};gravityComp.value=c.gravity_compensation!==undefined?!!c.gravity_compensation:!!status.value.holding?.gravity_available;syncDirsFromBits()}
  else chooseInitialTarget.value=true
  const direct=props.peers.find(p=>p.direct_wired)
  if(direct&&!status.value.enabled)target.value=direct.device_id
  initialized=true
 }
}catch(e:any){error.value=e.message}finally{loading=false}}
async function perform(action:()=>Promise<unknown>){busy.value=true;error.value='';try{await action();await refresh()}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function linkedHomeRelease(){
 if(!window.confirm('请确认已托稳示教臂，并让开示教臂和整机的回程空间。两端到达 HOME 后，示教臂将依次慢卸力。'))return
 await perform(async()=>{await api(path+'/linked-home-release','POST',{target_device_id:target.value,confirm:true,supported:supported.value});supported.value=false})
}
async function returnRobotHome(){
 if(!window.confirm('确认整机沿已录轨迹回 HOME？请确认两臂回程空间内没有桌面、工具或人员干涉。'))return
 await perform(()=>api(path+'/robot-park','POST',{target_device_id:target.value}))
}
async function stopRobotReturn(){stoppingPark.value=true;error.value='';try{await api(path+'/end-session','POST',{});await refresh()}catch(e:any){error.value=e.message}finally{stoppingPark.value=false}}
async function configure(){if(activeSide.value!=='both'&&status.value.active_side==null)throw Error('当前服务尚未加载单臂模式，请使用已更新设备的工作台');const start={side:startSide.value,bit:bitOf(startSide.value,startDir.value),active_high:activeHigh.value}
 const stop={side:stopSide.value,bit:bitOf(stopSide.value,stopDir.value),active_high:activeHigh.value}
 const save={side:saveSide.value,bit:bitOf(saveSide.value,saveDir.value),active_high:activeHigh.value}
 const toggle={side:toggleSide.value,bit:bitOf(toggleSide.value,toggleDir.value),active_high:activeHigh.value}
 const base_motion:Item={linear_speed_m_s:linearSpeed.value,angular_speed_rad_s:angularSpeed.value,publish_hz:publishHz.value}
 for(const name of MOTIONS){const b=motionBindings.value[name];base_motion[name]=b.side?{side:b.side,bit:bitOf(b.side,b.direction),active_high:activeHigh.value}:null}
 const r=await api(path+'/configure','POST',{task:task.value,target_device_id:target.value,cameras:cameras.value,active_side:activeSide.value,start,stop,save,...(showMap.value?{base_motion}:{}),gravity_compensation:gravityComp.value&&!!status.value.holding?.gravity_available,...(singleSide.value?{single_side:true,toggle}:{})})
 startBit.value=start.bit;stopBit.value=stop.bit;saveBit.value=save.bit;toggleBit.value=toggle.bit
 return r}
async function saveMapping(){await perform(async()=>{await configure();mapBeforeOpen=null;showMap.value=false})}
async function savePose(){await perform(async()=>{await api(path+'/start-pose','POST',{})})}
async function enable(setupPose=false){await perform(async()=>{
 await api('leader/base-control/enable','POST',{enabled:false})
 await configure()
 await api(path+'/enable','POST',{confirm:confirmed.value&&heard.value,supported:confirmed.value,setup_pose:setupPose,motion_buttons_enabled:motionButtons.value});confirmed.value=false
})}
async function testLinkedTrajectory(){await perform(async()=>{
 await api(path+'/trajectory-test-linked','POST',{direction:testDirection.value,target_device_id:target.value,
  active_side:activeSide.value,confirm:confirmed.value,supported:confirmed.value})
 confirmed.value=false
})}
onMounted(()=>{void refresh();timer=setInterval(()=>void refresh(),750)});onUnmounted(()=>clearInterval(timer))
</script>
<template>
 <section class="panel handheld-capture">
  <div class="section-title"><h3>示教采集 · {{scopeLabel}}</h3><div><span v-if="status.holding?.state==='GRAVITY_COMPENSATION'" class="pill" style="margin-right:8px">零重力模式</span><span class="pill">{{labels[status.state]||status.state}}</span></div></div>
  <p class="intro">先进入跟随调姿（示教臂自动回HOME）→ {{singleSide?'按已配置的切换键选择卸力侧，':''}}从HOME拖到作业姿态，自动记录回程轨迹 → 长按记录键1秒保存作业姿态 → 长按开始键1秒录制，按结束键保存片段。每段保存后自动返回固定作业姿态，跟随卸力期间持续托住示教臂。</p>
  <p v-if="activeSide!=='both'" class="note" style="margin-bottom:16px">本次仅{{scopeLabel}}动作，另一侧关节与夹爪保持作业姿态。两侧反馈连接保持正常。头部画面需完整看清接触、抬起和放置。</p>
  <div class="capture-layout">
   <div class="capture-controls">
    <fieldset :disabled="busy||status.state==='SAVING_POSE'||status.enabled||!!status.park_request_id||!!status.unpower?.busy||!['RELEASED','HELD','GRAVITY_COMPENSATION'].includes(status.holding?.state||'RELEASED')">
     <div class="fields"><label>采集范围<select v-model="activeSide"><option value="both">双臂示教</option><option value="left">仅左臂抓取 · 右侧保持</option><option value="right">仅右臂抓取 · 左侧保持</option></select></label><label>采集名称<input v-model="task" maxlength="500"></label>
       <label v-if="!wiredOnly">整机<select v-model="target"><option value="">请选择已配对整机</option><option v-for="p in peers" :key="p.device_id" :value="p.device_id">{{p.name}} · {{p.address_state==='last-known'?'上次地址 ':''}}{{p.url}}</option></select></label>
     </div>
     <p v-if="wiredOnly" class="hint" role="status">{{fixedTarget?.name||'等待有线整机'}}<template v-if="fixedTarget"> · {{fixedTarget.feedback_ready?'双臂反馈就绪':'等待双臂反馈'}}</template></p>
     <div class="pose-box"><div class="pose-heading"><strong>固定作业姿态</strong><span :class="{error:!poseReady}">{{poseReady?'已记录 · '+poseTime(status.start_pose.saved_at)+poseEnv:poseBlocker}}</span></div>
        <p class="hint">先进入下方“跟随调姿”（示教臂自动回HOME）。{{singleSide?switchHint+'。':''}}从HOME拖到作业姿态后，长按【{{saveKey}}】1秒或点击保存按钮，同时保存作业姿态与回程轨迹。调姿期间不创建采集片段，J7滚轮仍手动。</p></div>
     <div class="inline-row cameras"><span class="field-caption">录制相机</span><label v-for="c in ['left','right','head']" :key="c" class="check"><input type="checkbox" v-model="cameras" :value="c">{{cameraNames[c]}}</label></div>
     <div class="inline-row map-summary"><span class="hint">按键绑定：开始 {{startSide==='left'?'左':'右'}}手柄·{{startDir}}键 · 结束 {{stopSide==='left'?'左':'右'}}手柄·{{stopDir}}键 · 记录 {{saveSide==='left'?'左':'右'}}手柄·{{saveDir}}键<template v-if="singleSide"> · 单条切换 {{sideName(toggleSide)}}·{{toggleDir}}键</template><template v-if="!calibrated"> · <em class="cal-flag">未标定·默认键位</em></template></span></div>
     <p v-if="status.base_motion?.active" class="hint">底盘：{{motionNames[status.base_motion.direction]}} · 按住持续发送，松开停止</p>
     <div class="inline-row voice-row"><button class="secondary" @click="perform(async()=>{await api(path+'/voice-test','POST',{});heard=true})">试听声音</button><label class="check"><input type="checkbox" v-model="heard">已听到训练端声音</label><span class="hint">提示音已增强 · 不录音</span></div>
     <div class="prepare-box"><label class="check safety-check"><input type="checkbox" v-model="confirmed"><span>我已站到示教臂旁并托住、让开双方运动区域。跟随调姿及录制卸力期间不离开；启用已存作业姿态及片段结束会自动返回固定作业姿态。</span></label><div class="fields"><button class="prepare-button" :disabled="!confirmed||!heard||!target||!cameras.length" @click="enable(true)">{{poseReady?'重新跟随调姿 · 设置作业姿态':'进入跟随调姿 · 设置作业姿态'}}</button><button class="prepare-button secondary" :disabled="!confirmed||!heard||!target||!cameras.length||!poseReady" @click="enable(false)">使用已存作业姿态 · 启用本轮</button></div></div>
     <div class="inline-row"><label class="check"><input type="checkbox" v-model="gravityComp" :disabled="!status.holding?.gravity_available">示教时启用零重力模式（官方动力学重力补偿）</label><span v-if="!status.holding?.gravity_available" class="hint">未检测到示教臂动力学模型</span></div>
     <div v-if="!wiredOnly&&activeSide==='both'" class="inline-row"><label class="check"><input type="checkbox" v-model="singleSide">单条示教（逐侧卸力/零重力，另一侧保持受力，切换键在按键映射中配置）</label><button v-if="singleSide" class="secondary" :disabled="!target" @click="perform(configure)">应用模式</button></div>
     
    </fieldset>
    <label class="check capture-motion-option"><input type="checkbox" v-model="motionButtons" :disabled="busy" @change="changeMotionButtons">采集时启用底盘运动按键</label>
    <div v-if="status.start_pose?.return_trajectory" class="inline-row traj-test-row">
      <select v-model="testDirection" class="traj-dir" :disabled="status.trajectory_test?.active"><option value="return">方向：回HOME</option><option value="forward">方向：去作业姿态</option></select>
      <button class="secondary" :disabled="busy||status.enabled||status.trajectory_test?.active||!!status.park_request_id||!!status.unpower?.busy||(status.holding&&!['RELEASED','HELD','FAULT','GRAVITY_COMPENSATION'].includes(status.holding.state))" @click="perform(()=>api(path+'/trajectory-test','POST',{direction:testDirection}))">测试轨迹（仅示教臂 · 到位后可换向连测）</button>
      <button class="secondary" :disabled="busy||status.enabled||status.trajectory_test?.active||!!status.park_request_id||!!status.unpower?.busy||(status.holding&&!['RELEASED','HELD','GRAVITY_COMPENSATION'].includes(status.holding.state))||!confirmed||!target||!poseReady" @click="testLinkedTrajectory">测试轨迹（联动整机 · 方向随下拉）</button>
      <template v-if="status.trajectory_test?.active">
        <span role="status">{{status.trajectory_test.direction==='return'?'正在测试回 HOME':'正在测试去作业姿态'}}</span>
        <button class="danger" :disabled="busy" @click="perform(()=>api(path+'/end-session','POST',{}))">停止轨迹测试</button>
      </template>
    </div>
    <div v-if="status.enabled&&!status.trajectory_test?.active&&!status.home_release?.active" class="active-controls">
     <p v-if="status.state==='ADJUSTING'" class="adjusting-note">整机跟随中。{{singleSide?switchHint+'。':''}}从HOME拖到作业姿态，<strong>此过程自动记录回程轨迹</strong>（第一帧=HOME、末帧=作业姿态）；<em>长按【{{saveKey}}】1秒</em>，统一保持并保存作业姿态与轨迹（不拖动直接保存=无轨迹，整机安全回HOME不可用）。{{activeSide!=='both'?'另一侧保持。':'只拖一侧时，程序自动按原厂左右臂结构推导另一侧的镜像轨迹与作业姿态，无需零位/方向适配；两侧都拖过时，各自回放实录轨迹。'}}已录 左{{status.trajectory?.points?.left??0}}点 · 右{{status.trajectory?.points?.right??0}}点 · {{status.trajectory?.duration_s??0}}秒</p><p v-else-if="status.state==='SAVING_POSE'" class="adjusting-note">正在定住示教臂并等待整机跟到位，随后记录作业姿态并封存轨迹；请继续托住。</p><p v-else-if="status.state==='RETURNING'" class="adjusting-note">正在返回已保存的作业姿态，此过程不录制。请在示教臂旁托住并配合回位。</p>
     <p v-else-if="status.state==='HOLDING'" class="session-info">{{status.work_pose_ready?(status.config?.gravity_compensation && status.holding?.gravity_available?'已回到固定作业姿态。开始本段时，参与采集的示教臂会自动进入零重力。':'已回到固定作业姿态。'):'当前仅受力保持，尚未确认作业姿态。请点击回作业姿态。'}}</p>
     <div class="inline-row"><button v-if="status.setting_pose" :disabled="busy||status.state!=='ADJUSTING'" @click="savePose">保存作业姿态并保持</button><button :disabled="busy||status.state!=='HOLDING'||!status.work_pose_ready" @click="perform(()=>api(path+'/action','POST',{action:'start'}))">开始本段</button><button :disabled="busy||status.state!=='HOLDING'" @click="perform(()=>api(path+'/action','POST',{action:'return_work'}))">回作业姿态</button><button :disabled="busy||status.state!=='RECORDING'" @click="perform(()=>api(path+'/action','POST',{action:'stop'}))">结束并保存</button><button class="danger" :disabled="busy" @click="perform(()=>api(path+'/abort','POST',{}))">停止全部</button></div>
     <p class="session-info">已保存 <strong>{{status.saved_segments}}</strong> 段<span v-if="status.session_id"> · 会话 {{status.session_id.slice(0,8)}}</span></p>
    </div>
<section v-if="status.segments?.length" class="pose-box"><div class="section-title"><h4>本轮已保存片段</h4><button class="secondary" @click="emit('data',wiredTarget?'':target)">查看数据与选择训练</button></div><p v-for="segment in status.segments" :key="segment.dataset_id" class="hint">第 {{segment.number}} 段 · {{segment.dataset_id.slice(0,12)}} · {{segment.samples??'—'}} 帧 · 已保存</p></section>
    <p v-if="status.segment?.dataset_id" class="session-info">片段 {{status.segment.dataset_id.slice(0,8)}} · {{status.segment.phase==='sealed'?'已保存':'采集中/处理中'}}</p>
    <div v-if="!status.trajectory_test?.active&&(target||status.enabled||status.holding?.state!=='RELEASED'||status.park_request_id)" class="exit-row">
     <div class="exit-actions">
      <button v-if="status.enabled&&!status.home_release?.active" class="danger" :disabled="busy" @click="perform(()=>api(path+'/end-session','POST',{}))">结束会话（臂保持受力）</button>
      <template v-if="status.home_release?.active">
       <span role="status">{{status.home_release.error || (status.home_release.result==='stopped'?'正在确认停止':status.state==='UNPOWERING'?'双方已到 HOME，正在慢卸力':'正在联动回 HOME')}}</span>
       <button class="danger" :disabled="stoppingPark||!!status.home_release.result" @click="stopRobotReturn">{{stoppingPark?'正在请求停止…':'停止联动回位和卸力'}}</button>
      </template>
      <template v-else>
       <label class="check"><input type="checkbox" v-model="supported">已托住示教臂</label>
       <button class="danger" :disabled="busy||!supported||status.enabled||!target||!poseReady||!status.start_pose?.return_trajectory||status.unpower?.busy||!!status.park_request_id||!['HELD','RELEASED','GRAVITY_COMPENSATION'].includes(status.holding?.state)" @click="linkedHomeRelease">联动回 HOME 并卸力</button>
       <button v-if="!status.enabled" class="secondary" :disabled="busy||!supported||!!status.park_request_id||status.unpower?.busy||!status.holding?.state||status.holding.state==='RELEASED'" @click="perform(()=>api(path+'/disable','POST',{supported:true}))">仅示教臂卸力</button>
      </template>
      <button v-if="status.park_request_id" class="danger" :disabled="stoppingPark" @click="stopRobotReturn">{{stoppingPark?'正在请求停止…':'停止整机回位（保持）'}}</button>
     </div>
     <details v-if="!status.enabled&&!status.home_release?.active" class="hint">
      <summary>单独整机回位</summary>
      <div class="exit-actions">
       <button class="secondary" :disabled="busy||!target||!!status.park_request_id||status.unpower?.busy" @click="returnRobotHome">仅整机回 HOME</button>
      </div>
     </details>
    </div>
   </div>
   <div class="capture-visuals">
   <CaptureCameraPreview :target="target" :cameras="cameras" :wired="wiredOnly||wiredTarget"/>
  <div class="grip-op-card">
   <div class="grip-op-head">
    <strong>手柄操作</strong><span v-if="!calibrated" class="grip-state">按键待标定</span>
    <span class="grip-op-hint" :class="{'grip-op-warning':missingHandhelds||!calibrated}">{{nextHint}}</span>
    <button class="secondary grip-op-toggle" @click="toggleGripCard">{{gripCollapsed?'展开':'收起'}}</button>
   </div>
   <div v-if="!gripCollapsed&&notices.length" class="op-notices" role="status" aria-live="polite">
    <p v-for="(item,index) in notices" :key="index" :class="item.level==='error'?'op-notice error':item.level==='warn'?'op-notice warn':'op-notice'">{{item.text}}</p>
   </div>
   <div v-if="!gripCollapsed" class="grip-pair main">
    <GripDiagram v-for="side in (['left','right'] as const)" :key="'main-'+side" :side="side"
      :buttons="pressedButtons(side)" :bit-label="appliedBitLabel" :bit-of="bitOf" :bit-hint="diagramHint" annotated
      :available="availableBits(side)" :active="activeBits(side)" :highlight="highlightBits(side)" :dim="!stateHasButtons(side)"/>
   </div>
   <p v-if="!gripCollapsed" class="hint">绿色填充=实时按下 · 绿色标注=当前可用 · 橙色闪边=下一步按键</p>
  </div>
   </div>
  </div>
 
      <dialog ref="mapDialog" class="map-dialog" aria-labelledby="button-map-title" @close="showMap=false" @cancel.prevent="!busy&&(showMap=false)" @click="closeMapOnBackdrop">
       <div class="map-header"><div><h4 id="button-map-title">按键映射配置</h4><p class="hint">采集功能与整机运动分别配置，每个功能独占所选手柄的一个按键。</p></div><button class="secondary map-close" :disabled="busy" aria-label="关闭按键映射配置" @click="showMap=false">×</button></div>
       <fieldset class="map-content" :disabled="busy" aria-label="映射配置内容">
       <p v-if="!calibrated" class="hint map-warn">手柄按键未标定：以下方向按默认键位换算。建议先到「示教标定与运动测试 → 按键标定」，之后这里直接用真实键位。</p>
       <p v-if="!gripConnected" class="hint map-warn">未收到手柄反馈：请先在示教页连接两侧示教臂；连接后此处会显示按键 1–5 的实时状态灯，按一下就能对上号。</p>
       <div class="signals"><div v-for="side in ['left','right']" :key="side" class="signal-row"><span>{{side==='left'?'左':'右'}}手柄</span><span v-for="(v,i) in (stateHasButtons(side)?state.handheld?.[side]?.buttons:[])||[]" :key="i" class="signal" :class="{pressed:v===activeHigh}">{{Number(i)+1}}<b>{{v?1:0}}</b></span></div><label class="check polarity"><input type="checkbox" v-model="activeHigh">按下为1</label></div>
       <p class="hint">按动按钮核对信号，避开夹爪开合控件。</p>
       <div class="map-layout">
       <section class="mapping-section" aria-labelledby="capture-map-title">
       <h5 id="capture-map-title">采集功能按键</h5>
       <p class="hint">开始、结束、记录分别选键。{{singleSide?(activeSide==='both'?'切换只占一个键，交替选择左右臂。':'切换只控制'+scopeLabel+'的卸力/保持。'):'启用单条示教后可使用切换键。'}}</p>
       <div class="fields">
        <label>开始录制 · 长按1秒<div class="select-pair"><select v-model="startSide" aria-label="开始录制手柄"><option value="left">左手柄</option><option value="right">右手柄</option></select><select v-model="startDir" aria-label="开始录制按键"><option v-for="g in DIRS" :key="g" :value="g">{{g}}</option></select></div></label>
        <label>结束保存 · 按下<div class="select-pair"><select v-model="stopSide" aria-label="结束保存手柄"><option value="left">左手柄</option><option value="right">右手柄</option></select><select v-model="stopDir" aria-label="结束保存按键"><option v-for="g in DIRS" :key="g" :value="g">{{g}}</option></select></div></label>
        <label>记录姿态 · 长按1秒<div class="select-pair"><select v-model="saveSide" aria-label="记录姿态手柄"><option value="left">左手柄</option><option value="right">右手柄</option></select><select v-model="saveDir" aria-label="记录姿态按键"><option v-for="g in DIRS" :key="g" :value="g">{{g}}</option></select></div></label>
        <label>切换 · {{activeSide==='both'?'左右臂交替':'卸力 / 保持'}}<div class="select-pair"><select v-model="toggleSide" :disabled="!singleSide" aria-label="切换手柄"><option value="left">左手柄</option><option value="right">右手柄</option></select><select v-model="toggleDir" :disabled="!singleSide" aria-label="切换按键"><option v-for="g in DIRS" :key="g" :value="g">{{g}}</option></select></div></label>
       </div>
       <div class="grip-pair mapping-grips">
        <GripDiagram v-for="side in (['left','right'] as const)" :key="'map-'+side" :side="side"
          :buttons="previewButtons(side)" :bit-label="bitLabel" :bit-of="bitOf" :bit-hint="previewHint" annotated/>
       </div>
       <p class="hint">J7滚轮控制第七轴。五键方向按左右各自的标定换算；键N为协议编号，绿色表示当前按下。</p>
       </section>
       <section class="mapping-section motion-section" aria-labelledby="motion-map-title">
       <h5 id="motion-map-title">整机运动 · 底盘</h5>
       <p class="hint">在“底盘运动测试”卡片勾选启动后可用，无需进入本轮示教。每个动作选择手柄侧和按键；按住0.3秒后持续发送，松开立即发送零速。多键同时按下停止，须全部松开后重按。</p>
       <div class="fields">
        <label v-for="name in MOTIONS" :key="name">{{motionNames[name]}}<div class="select-pair"><select v-model="motionBindings[name].side" :aria-label="motionNames[name]+'手柄'"><option value="">不绑定</option><option value="left">左手柄</option><option value="right">右手柄</option></select><select v-model="motionBindings[name].direction" :disabled="!motionBindings[name].side" :aria-label="motionNames[name]+'按键'"><option v-for="g in DIRS" :key="g" :value="g">{{g}}</option></select></div></label>
       </div>
       <div class="motion-settings">
        <label>前后速度 · 0.01–0.2 m/s<input type="number" v-model.number="linearSpeed" min="0.01" max="0.2" step="0.01"></label>
        <label>转向速度 · 0.01–0.5 rad/s<input type="number" v-model.number="angularSpeed" min="0.01" max="0.5" step="0.05"></label>
        <label>持续发送频率 · 5–20 Hz<input type="number" v-model.number="publishHz" min="5" max="20" step="1"></label>
       </div>
       </section>

       </div>
       </fieldset>
       <div class="map-footer"><p v-if="error" class="capture-error" role="alert">{{error}}</p>
       <div class="inline-row map-actions"><button :disabled="!target||busy" @click="saveMapping">{{busy?'正在保存…':'保存并绑定'}}</button><button class="secondary" :disabled="busy" @click="showMap=false">取消</button></div>
       </div>
      </dialog>
</section>
</template>
<style scoped>
 .handheld-capture{position:relative}
.map-dialog{color:#203334;background:#fff;border:1px solid #a5bca0;border-radius:12px;padding:0;width:min(1240px,calc(100vw - 48px));max-width:none;max-height:calc(100dvh - 48px);overflow:hidden;box-shadow:0 20px 70px #10272455}
.map-dialog[open]{display:flex;flex-direction:column}
.map-dialog::backdrop{background:#142e256e;backdrop-filter:blur(3px)}
.map-header{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;padding:20px 24px;border-bottom:1px solid #e1e9dc;flex:none}
.map-header h4{margin:0;font-size:20px;font-weight:600}
.map-header .hint{font-size:12px}
.map-close{padding:3px 10px;font-size:24px;line-height:1.2}
.map-content{padding:18px 24px 24px;overflow:auto;min-height:0;overscroll-behavior:contain}
.map-warn{color:#8a5a17;background:#fdf6e3;border:1px solid #ead9ad;border-radius:5px;padding:7px 9px}
.map-layout{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px;margin-top:18px;align-items:start}
.mapping-section{min-width:0}
.mapping-section h5{margin:0;font-size:16px;font-weight:600;color:#2f4a3a}
.mapping-section>.hint{min-height:60px;margin:8px 0 16px;font-size:12px}
.map-dialog .fields{grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.map-dialog .select-pair{grid-template-columns:minmax(0,1.3fr) minmax(0,1fr)}
.map-dialog input,.map-dialog select{height:40px;font-size:13px}
.motion-section{border-left:1px solid #e1e9dc;padding-left:24px}
.motion-settings{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;border-top:1px solid #e1e9dc;margin-top:24px;padding-top:18px}
.grip-pair{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:10px 0}
.mapping-grips{margin-top:20px}
.grip-pair :deep(.grip-title){display:block}
.mapping-grips :deep(.grip-svg){max-height:none}
.map-footer{flex:none;padding:14px 24px;border-top:1px solid #e1e9dc;background:#fafcf8}
.map-dialog .map-actions{padding:0;margin:0;border:0;justify-content:flex-end}
.map-footer>.capture-error{margin:0 0 12px;max-height:80px;overflow:auto}
@media(max-width:880px){.mapping-section>.hint{min-height:0}.map-layout{grid-template-columns:minmax(0,1fr);gap:24px}.motion-section{border-left:0;border-top:1px solid #e1e9dc;padding:20px 0 0}}
@media(max-width:600px){.map-dialog{width:calc(100vw - 20px);max-height:calc(100dvh - 20px)}.map-header,.map-content,.map-footer{padding:16px}.map-header h4{font-size:18px}.map-dialog .fields{grid-template-columns:minmax(0,1fr);gap:12px}.motion-settings{grid-template-columns:minmax(0,1fr)}.grip-pair{grid-template-columns:minmax(0,1fr)}}

.capture-motion-option{margin:12px 0;font-size:12px}.cal-flag{font-style:normal;color:#8a5a17}
.traj-dir{height:32px;font-size:12px;padding:4px 6px}.cal-flag-line{color:#8a5a17}
.traj-test-row{margin:10px 0 0}
.grip-op-card{border:1px solid #cfe0c8;background:#fbfdf9;border-radius:8px;padding:16px;margin:0}
.grip-op-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.grip-state{font-size:10px;color:#8a5a17;background:#fdf6e3;border-radius:4px;padding:2px 6px;white-space:nowrap}
.grip-op-head strong{font-size:13px;color:#2f4a3a;flex:none}
.grip-op-hint{flex:1;min-width:140px;font-size:12px;color:#1f6e3a;font-weight:600;line-height:1.5}
.grip-op-hint.grip-op-warning{color:#8a5a17}
.grip-op-toggle{flex:none;padding:5px 10px;font-size:11px}
.op-notices{display:flex;flex-direction:column;gap:6px;margin:10px 0 0;max-height:34vh;overflow:auto}
.op-notice{font-size:11px;line-height:1.6;color:#3f5a4a;background:#f1f6ee;border-left:3px solid #a8c19b;border-radius:0 4px 4px 0;padding:7px 9px;margin:0;overflow-wrap:anywhere}
.op-notice.warn{color:#6d5518;background:#fdf6e3;border-left-color:#d9b45a}
.op-notice.error{color:#a64237;background:#fdf0eb;border-left-color:#cf7a68}
.grip-pair.main{margin:16px 0 10px;width:100%}
.map-summary{margin:16px 0;align-items:flex-start}.map-summary .hint{flex:1 1 230px;margin:0}.map-summary button{flex:none}.map-actions{margin-top:16px;padding-top:14px;border-top:1px solid #e7ece4;justify-content:flex-end}.handheld-capture{border:1px solid #a5bca0;padding:18px}.section-title{margin-bottom:7px}.intro{font-size:12px;color:#6e8074;line-height:1.6;margin:0 0 16px}.capture-layout{display:grid;grid-template-columns:minmax(320px,1.05fr) minmax(240px,1fr);gap:20px;align-items:start}.capture-controls{min-width:0}.capture-visuals{min-width:0;display:flex;flex-direction:column;gap:18px}fieldset{border:0;padding:0;margin:0;min-width:0}label{margin:0;gap:5px;font-size:12px;min-width:0}input,select{padding:8px 9px;height:35px;font-size:12px;min-width:0}button{font-size:12px;padding:9px 12px}.fields{display:grid;grid-template-columns:minmax(0,1fr);gap:10px}.inline-row{display:flex;align-items:center;flex-wrap:wrap;gap:10px}.check{display:flex;flex-direction:row;align-items:center;gap:6px;margin:0;line-height:1.6;color:#53695e}.check input{width:14px;height:14px;flex:none;margin:0;accent-color:#356a57}.cameras{margin:12px 0 16px;gap:14px}.field-caption{font-size:11px;color:#8a968e}.select-pair{display:grid;grid-template-columns:1fr 1fr;gap:6px}.signals{position:relative;display:flex;gap:8px 16px;flex-wrap:wrap;margin-top:11px;padding:9px;background:#f4f7f2;border-radius:6px}.signal-row{display:flex;align-items:center;gap:4px;font-size:10px;color:#77877d}.signal-row>span:first-child{margin-right:3px}.signal{display:inline-flex;align-items:center;gap:4px;font-family:monospace;background:#e7eee4;color:#82917e;border-radius:3px;padding:3px 5px}.signal b{font-weight:500;color:#4e6656}.signal.pressed{background:#bad9b3;color:#254d32}.polarity{font-size:10px;margin-left:auto}.hint{font-size:11px;color:#829087;line-height:1.6;margin:6px 0 0}.voice-row{border-top:1px solid #e7ece4;padding-top:12px;margin-top:12px;gap:8px 12px}.voice-row .hint{margin:0}.pose-box{padding:10px;border:1px solid #dae5d3;border-radius:7px;margin-top:10px;background:#fafcf8}.pose-heading{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:12px}.pose-heading span{font-size:10px;color:#7d8f78}.pose-key{margin-top:8px;gap:8px}.pose-key label{flex:1;min-width:80px}.pose-key button{padding:8px;font-size:11px;align-self:end}.prepare-box{margin-top:12px;padding:11px;background:#f4f7f1;border:1px solid #e1e9dc;border-radius:7px}.safety-check{align-items:flex-start;font-size:11px}.safety-check input{margin-top:2px}.prepare-button{margin-top:12px;width:100%;white-space:normal;line-height:1.6;min-height:52px}.adjusting-note{font-size:12px;line-height:1.7;color:#365f42;background:#edf5e6;padding:9px;border-radius:5px;margin:0 0 10px}.active-controls{border-top:1px solid #e2e9de;margin-top:12px;padding-top:12px}.session-info{font-size:11px;color:#687e6d;margin:8px 0 0;line-height:1.6}.exit-row{display:flex;flex-direction:column;gap:8px;border-top:1px solid #e2e9de;margin-top:12px;padding-top:12px}.exit-row label{font-size:11px}.exit-actions{display:flex;align-items:center;flex-wrap:wrap;gap:10px}.exit-row button{flex:none}.capture-error{font-size:12px;line-height:1.6;color:#a64237;background:#fdf0eb;border-radius:5px;padding:8px 10px;margin:10px 0 0;overflow-wrap:anywhere}.safety-note{margin-top:10px}@media(max-width:1000px) and (min-width:761px){.capture-layout{grid-template-columns:1fr}.capture-layout :deep(.camera-grid){grid-template-columns:repeat(3,minmax(0,1fr))}}@media(max-width:760px){.capture-layout{grid-template-columns:1fr;gap:16px}.fields{grid-template-columns:1fr}.button-fields{grid-template-columns:1fr 1fr}.select-pair{grid-template-columns:1fr}.handheld-capture{padding:14px}.cameras{gap:10px}.exit-row{flex-wrap:wrap}}
</style>

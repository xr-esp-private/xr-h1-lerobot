<script setup lang="ts">
import {computed,nextTick,onMounted,onUnmounted,ref} from 'vue'
import Modal from './Modal.vue'
import {jointDisplay} from './joint-display'
import HandheldCapturePanel from './HandheldCapturePanel.vue'
import BaseControlPanel from './BaseControlPanel.vue'
import HandheldButtonCalibration from './HandheldButtonCalibration.vue'
import GripperCalibration from './GripperCalibration.vue'
import LeaderUsbBinding from './LeaderUsbBinding.vue'
import {key} from './platform-api'
import {defaultPort,findPort,portConflict,connectBlocker,connectionStatus,type Side,type Inventory,type Port} from './leader-connections'
type Item=Record<string,any>
defineEmits<{data:[device:string]}>()
const props=defineProps<{view:'workspace'|'diagnostics'}>()
const wiredLink = ref<Item|null>(null)
const wiredPeers = computed(() => wiredLink.value?.enabled ? [wiredLink.value] : [])
const wiredCaptureLocked = ref(false), wiredCaptureLockKind = ref<''|'session'|'holding'>(''), showButtonCalibration = ref(false), showGripperCalibration = ref(false)
const usbBindingActive=ref(false),baseMotionLocked=ref(false),buttonCalibrationSource=ref('')
const capturePanel=ref<InstanceType<typeof HandheldCapturePanel>|null>(null)
const state=ref<Item>({joints:[],arms:{}}), inventory=ref<Inventory>({devices:[],config:{}}), calibration=ref<Item>({draft:{joints:{}},history:[],semantics:{}})
const mapping=ref<Item>({joints:[]}), error=ref(''), notice=ref(''), busy=ref(false), streamStatus=ref('连接中')
const selected=ref<Record<string,string>>({left:'',right:''}), baud=ref<Record<string,number>>({left:921600,right:921600})
const sides:Side[]=['left','right'], names=Array.from({length:14},(_,i)=>`${i<7?'left':'right'}_joint_${i%7+1}`)
const title=(s:string)=>s==='left'?'左臂':'右臂'
const deg=(v:any)=>typeof v==='number'?(v*180/Math.PI).toFixed(2)+'°':'—'
const hz=(v:any)=>typeof v==='number'?v.toFixed(1)+' Hz':'—'
const deviceLocked=computed(()=>wiredCaptureLocked.value||usbBindingActive.value||!!state.value.following||!!state.value.recording||state.value.homing&&!['IDLE','SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(state.value.homing.state))
const usbBindingLocked=computed(()=>wiredCaptureLocked.value||!!state.value.following||!!state.value.recording||state.value.homing&&!['IDLE','SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(state.value.homing.state))
const validAxes=computed(()=>state.value.joints.filter((j:Item)=>j.raw_valid).length)
const popup=ref(''),calSide=ref('left'),preview=ref<Item>({})
let events:EventSource|null=null;let timer:ReturnType<typeof setInterval>
async function api(path:string,method='GET',body?:any){const response=await fetch('/api/v1/leader/'+path,{method,headers:{'Content-Type':'application/json',...(method==='POST'?{'X-Idempotency-Key':key()}: {})},body:body===undefined?undefined:JSON.stringify(body)});const value=await response.json();if(!response.ok)throw Error(typeof value.detail==='string'?value.detail:JSON.stringify(value.detail));return value}
const manualBaud=ref<Record<Side,boolean>>({left:false,right:false})
const manualPort=ref<Record<Side,boolean>>({left:false,right:false}),connectionError=ref<Record<Side,string>>({left:'',right:''})
const pendingPort=ref<{side:Side;action:string}|null>(null)
const lockReason=computed(()=>usbBindingActive.value?'左右 USB 绑定进行中，请完成或退出绑定':wiredCaptureLockKind.value==='holding'?'示教臂仍在受力保持/零重力中，请先在下方勾选「已托住示教臂」并点「仅示教臂卸力」或「联动回 HOME 并卸力」后再断开':wiredCaptureLockKind.value==='session'?'示教采集会话进行中，请先在下方点击「结束会话」并完成卸力后再断开':deviceLocked.value?'示教、保持或采集占用设备，请先结束当前流程':'')
const portStatus=(side:Side)=>connectionStatus(side,inventory.value,state.value,selected.value,connectionError.value[side],pendingPort.value?.side===side?pendingPort.value.action:'')
const blocked=(side:Side)=>connectBlocker(side,inventory.value,state.value,selected.value)
const optionConflict=(side:Side,device:Port)=>portConflict(side,device,inventory.value,state.value,selected.value)
const portLabel=(device:Port)=>`${device.path||device.node||device.id}${device.preferred_side?' · 已绑定'+title(device.preferred_side):''}`
function changePort(side:Side){manualPort.value[side]=true;connectionError.value[side]=''}
function syncPorts(){
 for(const side of sides){
  const arm=state.value.arms[side]
  if(arm?.connected){selected.value[side]=arm.device_id;connectionError.value[side]='';if(arm.baudrate)baud.value[side]=arm.baudrate}
  else if(!manualPort.value[side]){
   const id=defaultPort(side,inventory.value)
   if(id!==selected.value[side])connectionError.value[side]=''
   selected.value[side]=id
   if(!manualBaud.value[side]&&inventory.value.config[side]?.baudrate)baud.value[side]=inventory.value.config[side].baudrate
  }
 }
}
async function refresh() {
  const details = true
    ? api('wired-h1').catch((err: Error) => { wiredLink.value = null; throw err })
    : api('calibration')
  const [devices, currentState, configuration] = await Promise.all([api('devices'), api('state'), details])
  inventory.value = devices
  state.value = currentState
  syncPorts()
  if (true) wiredLink.value = configuration
  else calibration.value = configuration
}
async function action(fn:()=>Promise<any>,message='操作已完成'){busy.value=true;error.value='';notice.value='';try{await fn();await refresh();notice.value=message}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function usbBound(){await action(async()=>{manualPort.value={left:false,right:false};manualBaud.value={left:false,right:false};await refresh()},'左右 USB 绑定已更新，请分别手动连接')}
function connectionAction(side:Side,disconnect=false){
 if(busy.value||deviceLocked.value||!disconnect&&blocked(side))return
 const payload={side,device_id:selected.value[side],baudrate:baud.value[side],protocol_confirmed:true,passive_only:false,query_only:true}
 return action(async()=>{
  pendingPort.value={side,action:disconnect?'disconnect':'connect'};connectionError.value[side]=''
  try{
   if(disconnect||state.value.arms[side])await api('disconnect','POST',{side})
   if(!disconnect)state.value=await api('connect','POST',payload)
  }catch(e:any){connectionError.value[side]=e.message;throw e}
  finally{pendingPort.value=null}
 },disconnect?'已断开'+title(side):'串口连接已提交，反馈状态见对应示教臂')
}

const calMethod=ref('zero_direction'),calTesting=ref(false)
const calIndex=ref(1), pendingCapture=ref<{point:string,names:string[]}|null>(null)
const captureResult=ref<{point:string,names:string[],message:string,error:boolean}|null>(null)
const jointRows=(side:string)=>state.value.joints.filter((j:Item)=>j.name.startsWith(side+'_'))
const requiredNames=computed<string[]>(()=>state.value.controlled_joint_names||names)
const armCompleted=(side:string)=>requiredNames.value.filter(n=>n.startsWith(side+'_')).reduce((total,n)=>total+(calibration.value.candidates?.[n]?.completed||0),0)
const selectedName=computed(()=>`${calSide.value}_joint_${calIndex.value}`)
const selectedCheck=computed(()=>state.value.alignment_readiness?.[selectedName.value]||{ready:false,reason:'等待状态更新',missing_names:[]})
const selectedJoint=computed(()=>state.value.joints.find((j:Item)=>j.name===selectedName.value)||{})
const selectedStored=computed(()=>calibration.value.draft.joints[selectedName.value]||{})
const selectedCandidate=computed(()=>calibration.value.candidates?.[selectedName.value]||{})
const selectedSemantic=computed(()=>{const semantic=jointDisplay(calIndex.value,calibration.value.joint_semantics?.[calIndex.value]||{});return state.value.source_layout==='vendor-handheld-v1'&&calIndex.value===7?{...semantic,name:'手持滚轮 → 整机 J7',note:'通过手持模块滚轮输入第7轴；按整机腕部内外旋定义核对方向，不存在需要拖动的第7个达妙电机。'}:semantic})
const allCandidatesReady=computed(()=>requiredNames.value.every(n=>calibration.value.candidates?.[n]?.ready))
const simpleReady=computed(()=>requiredNames.value.every(n=>{const j=calibration.value.draft.joints[n];return typeof j?.zero==='number'&&[-1,1].includes(j?.verified_direction)}))
const armZeroCount=(side:string)=>requiredNames.value.filter(n=>n.startsWith(side+'_')&&typeof calibration.value.draft.joints[n]?.zero==='number').length
const armDirectionCount=(side:string)=>requiredNames.value.filter(n=>n.startsWith(side+'_')&&[-1,1].includes(calibration.value.draft.joints[n]?.verified_direction)).length
const zeroCount=computed(()=>requiredNames.value.filter(n=>typeof calibration.value.draft.joints[n]?.zero==='number').length)
const directionCount=computed(()=>requiredNames.value.filter(n=>[-1,1].includes(calibration.value.draft.joints[n]?.verified_direction)).length)
const pendingPoint=(point:string)=>pendingCapture.value?.names.length===1&&pendingCapture.value.names[0]===selectedName.value&&pendingCapture.value.point===point
const pendingArm=computed(()=>pendingCapture.value?.names.length===(requiredNames.value.length/2))
const resultPoint=(point:string)=>captureResult.value?.names.length===1&&captureResult.value.names[0]===selectedName.value&&captureResult.value.point===point
const resultArm=computed(()=>captureResult.value?.names.length===(requiredNames.value.length/2)&&captureResult.value.names[0]?.startsWith(calSide.value+'_'))

const pointLabel=(point:string)=>point==='zero'?(selectedSemantic.value.zero_label||'零位'):selectedSemantic.value[point==='a'?'endpoint_a':'endpoint_b']?.label||point
onMounted(async()=>{await action(async()=>{await refresh()},'');events=new EventSource('/api/v1/leader/events');events.addEventListener('state',(e:any)=>{state.value=JSON.parse(e.data);syncPorts();streamStatus.value='实时连接'});events.onerror=()=>streamStatus.value='连接中断，正在重连';timer=setInterval(()=>{refresh().catch(e=>error.value=e.message)},3000)})
onUnmounted(()=>{events?.close();clearInterval(timer)})
</script>
<template>
    <div class="leader-status-strip"><span v-for="side in sides" :key="side"><i class="dot" :class="{offline:!state.arms[side]?.connected}"></i>{{title(side)}} {{state.arms[side]?.connected?'已连接':'未连接'}}</span><span>示教适配 {{state.source_layout==='vendor-handheld-v1'?'原厂原始角':state.calibration_ready?'已应用':'待核对'}}</span><span>输入反馈 {{state.control_raw_ready?'就绪':'未就绪'}}</span><span>J7 {{state.held_joint_names?.length?'保持起始角度':'滚轮映射'}}</span></div>
    <div v-show="view==='workspace'">
      <LeaderUsbBinding :locked="!!usbBindingLocked" @active="usbBindingActive=$event" @bound="usbBound"/>
      <div v-if="error" class="banner error" role="alert">{{error}}</div><div v-if="notice" class="banner success" role="status">{{notice}}</div>
      <section class="panel leader-connections" aria-label="示教臂连接">
       <div class="section-title"><h3>示教臂连接</h3><button type="button" class="secondary" :disabled="busy||usbBindingActive" @click="action(refresh,'设备列表已刷新')">刷新设备</button></div>
       <div v-for="s in sides" :key="s" class="connection-row" :data-side="s">
        <strong class="connection-arm">{{title(s)}}示教臂</strong>
        <div class="connection-port"><select v-model="selected[s]" :aria-label="title(s)+' USB串口'" :disabled="busy||deviceLocked||!!state.arms[s]?.connected" @change="changePort(s)"><option value="">{{inventory.devices.length?'请选择串口':'未检测到串口设备'}}</option><option v-for="d in inventory.devices" :key="d.id" :value="d.id" :disabled="optionConflict(s,d)">{{portLabel(d)}}{{optionConflict(s,d)?' · 另一侧已选用':''}}</option><option v-if="selected[s]&&!findPort(inventory.devices,selected[s])" :value="selected[s]">{{selected[s]}}{{state.arms[s]?.connected?'（当前连接）':'（未检测到）'}}</option></select></div>
        <div class="connection-state" role="status"><span class="connection-badge" :class="portStatus(s).tone">{{portStatus(s).label}}</span><small>{{portStatus(s).detail}}</small><small v-if="lockReason" class="lock-reason">{{lockReason}}</small></div>
        <button type="button" class="connection-button" :class="{secondary:state.arms[s]?.connected}" :disabled="busy||deviceLocked||!state.arms[s]?.connected&&!!blocked(s)" :title="lockReason||(!state.arms[s]?.connected?blocked(s):'')" @click="connectionAction(s,!!state.arms[s]?.connected)">{{pendingPort?.side===s?(pendingPort.action==='connect'?'连接中…':'断开中…'):state.arms[s]?.connected?'断开'+title(s):'连接'+title(s)}}</button>
       </div>
       <div class="connection-tools">
        <details><summary>串口高级参数</summary><div class="connection-advanced"><label v-for="s in sides" :key="s">{{title(s)}}波特率<select v-model.number="baud[s]" :aria-label="title(s)+'波特率'" @change="manualBaud[s]=true" :disabled="!!state.arms[s]?.connected||busy||deviceLocked"><option :value="921600">921600</option><option :value="460800">460800</option><option :value="115200">115200</option></select></label></div></details>
        <details><summary>示教臂卸力</summary><p class="muted small">请先托稳示教臂，再手动卸力。状态以各轴反馈为准。</p><div class="release-actions"><button v-for="s in sides" :key="s" type="button" class="secondary" :disabled="busy||deviceLocked||state.arms[s]?.passive_only||!state.arms[s]?.confirmed||!state.arms[s]?.connected" @click="action(()=>api('release','POST',{side:s,confirm:true}),'失能请求已发送，以每轴状态反馈为准')">{{title(s)}}卸力</button></div></details>
       </div>
      </section>
      <section v-if="!usbBindingActive" class="panel calibration-board" aria-labelledby="teaching-tools-title">
        <div class="section-title"><h3 id="teaching-tools-title">示教标定与运动测试</h3></div>
        <div class="calibration-row">
          <div><strong>按键标定 <small class="calibration-source">{{buttonCalibrationSource==='default'?'默认键位 · 可直接使用':buttonCalibrationSource==='saved'?'已保存标定':'待核对'}}</small></strong><p>开始、结束保存、记录姿态等功能键，按示意图逐个核对。</p></div>
          <button type="button" class="secondary" :disabled="wiredCaptureLocked||baseMotionLocked||busy" @click="showButtonCalibration=true">按键标定</button>
        </div>
        <div class="calibration-row">
          <div><strong>按键映射配置</strong><p>按已标定方向分配采集与底盘功能键。</p></div>
          <button type="button" class="secondary" :disabled="wiredCaptureLocked||baseMotionLocked||busy" @click="capturePanel?.openMapping()">按键映射配置…</button>
        </div>
        <div class="calibration-row">
          <div><strong>夹爪张合</strong><p>松开和按到底各采一次。只记录读数，不带动爪子。</p></div>
          <button type="button" class="secondary" :disabled="wiredCaptureLocked||baseMotionLocked||busy" @click="showGripperCalibration=true">张合标定</button>
        </div>
        <BaseControlPanel embedded :state="state" @enabled="baseMotionLocked=$event"/>
        <HandheldButtonCalibration v-if="showButtonCalibration&&view==='workspace'" :state="state" @saved="showButtonCalibration=false" @close="showButtonCalibration=false"/>
        <Modal v-if="showGripperCalibration&&view==='workspace'" title="夹爪张合标定" @close="showGripperCalibration=false"><GripperCalibration :state="state"/></Modal>
      </section>

    </div>
    <HandheldCapturePanel ref="capturePanel" v-show="view==='workspace'&&!usbBindingActive" :state="state" :peers="wiredPeers" wired-only @enabled="wiredCaptureLocked=$event" @lock-state="wiredCaptureLockKind=$event" @calibration="buttonCalibrationSource=$event" @data="$emit('data',$event)"/>


    <div v-show="view==='diagnostics'"><section class="panel"><div class="section-title"><h3>示教输入诊断</h3><span>{{streamStatus}} · {{validAxes}} / 14 维有效采集输入</span></div>
      <p class="muted small">当前显示官方采集输入（vendor_input），不是 H1 实测位置，也不是已对齐的 H1 逻辑目标。参与映射的输入齐全即可录制；关闭J7后保留有反馈的ADC/JOY，缺失输入记录为空，整帧跨度 {{state.frame_span_s==null?'—':(state.frame_span_s*1000).toFixed(1)+' ms'}}。</p>
      <details class="coordinate-note"><summary>J7 角度是怎么来的？</summary><p>原厂 vendor_joint 直通下对齐实装 arm_record_node：J7（弧度）= (clamp(ADC1, 0, 4095) − 2047.5) / 2047.5 × 2.87（量程 ±2.87 rad，中点 2047.5 为 0°）。</p><p>手持模块滚轮角用于控制整机 J7，整机的实测角由腕部编码器提供。</p></details>
      <div class="arm-readout-grid">
        <article v-for="s in sides" :key="s" class="arm-readout"><div class="section-title"><h3>{{title(s)}}实时读数</h3><span>{{jointRows(s).filter((j:Item)=>j.feedback_fresh).length}} / 7 轴反馈</span></div>
          <div class="leader-table"><table><thead><tr><th>关节</th><th>官方输入角度 / 来源</th><th>速度 rad/s</th><th>频率 / 年龄</th><th>状态</th></tr></thead><tbody>
            <tr v-for="j in jointRows(s)" :key="j.name"><td>J{{j.name.at(-1)}}</td><td>{{deg(j.raw_rad)}}<small class="metric-age">{{j.source_kind==='handheld_adc'?'手持 ADC':'电机反馈'}}</small></td><td>{{j.velocity_rad_s?.toFixed(3)??'—'}}</td><td>{{hz(j.feedback_hz)}}<small class="metric-age">{{j.feedback_age_s==null?'—':(j.feedback_age_s*1000).toFixed(0)+' ms'}}</small></td><td>{{j.feedback_age_s==null||j.feedback_age_s>.2?'未知 / 陈旧':j.source_kind==='handheld_adc'?'手持输入有效':j.status===0?'已卸力':j.status===1?'仍使能':'状态码 '+j.status}}</td></tr>
          </tbody></table></div>
          <div v-if="state.source_layout==='vendor-handheld-v1'" class="handheld-input"><strong>官方手持末端输入</strong><p v-if="!state.handheld?.[s]?.fresh" class="muted">等待手持模块反馈；J7不从达妙电机读取。</p><template v-else><p>J7 ADC1 输入：{{state.handheld[s].adc1_raw}} → J7 {{deg(state.handheld[s].j7_input_rad)}}</p><p>JOY 原始输入：<strong>{{state.handheld[s].joy_raw}}</strong>（已收到） · 按键 {{state.handheld[s].buttons.map((v:boolean,i:number)=>v?i+1:null).filter(Boolean).join('、')||'无'}}</p><p v-if="state.handheld[s].window_samples>=10" class="muted small">最近 {{state.handheld[s].window_duration_s?.toFixed(1)}} 秒 JOY 范围 {{state.handheld[s].joy_min}}–{{state.handheld[s].joy_max}}：{{state.handheld[s].joy_changed?'检测到变化':'暂未观察到变化'}}。</p><p v-if="state.handheld[s].joy_changed===false" class="muted small">未操作时不变正常；若捏合扳机仍不变，再检查手持设备校准或传感通道，不能把 0 当作断线。</p><p class="muted small">输入年龄 {{(state.handheld[s].feedback_age_s*1000).toFixed(0)}} ms · 此处显示手柄原始输入。</p></template></div>

        </article>
      </div>
    </section>
    </div>
</template>
<style scoped>
.advanced-tools summary,.coordinate-note summary{cursor:pointer;font-weight:600}.advanced-tools>summary{padding:8px 0}.coordinate-note{margin:12px 0}.handheld-input{background:#f5f7f1;border-radius:8px;padding:12px;margin:12px 0}.handheld-input p{margin:8px 0}.handheld-guide{padding:12px;border:1px solid #dfe5db;border-radius:8px;margin:12px 0}.arm-readout-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.arm-readout{min-width:0;border:1px solid #dfe5db;border-radius:12px;padding:16px}.metric-age{display:block;color:#788578}.cal-workbench{display:grid;grid-template-columns:minmax(160px,1fr) minmax(260px,1.6fr) minmax(160px,1fr);gap:16px}.cal-left{grid-column:1;grid-row:1}.cal-right{grid-column:3;grid-row:1}.cal-editor{grid-column:2;grid-row:1;background:#f5f7f1;padding:18px;border-radius:12px}.cal-joint{display:flex;flex-direction:column;align-items:flex-start;width:100%;margin:8px 0;text-align:left;padding:10px}.cal-joint span{font-size:12px;margin-top:6px}.cal-joint.selected{outline:2px solid #357252;background:#e3eddf}.cal-current{display:flex;flex-direction:column;gap:8px;padding:14px;background:white;border-radius:8px}.cal-current strong{font-size:24px}.cal-point{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:14px 0;border-bottom:1px solid #dfe5db}.cal-point span,.cal-point small{display:block;margin-top:4px}.cal-point small{font-size:11px;color:#788578}.capture-inline{display:flex;flex-direction:column;gap:8px;min-width:0;max-width:65%}.capture-buttons{display:flex;gap:8px;flex-wrap:wrap}.capture-inline small{color:#788578}.capture-inline p{margin:0;overflow-wrap:anywhere}.capture-saved{color:#357252}.capture-arm{margin-top:14px;max-width:100%}@media(max-width:1100px){.arm-readout-grid{grid-template-columns:1fr}.cal-workbench{grid-template-columns:1fr 1fr}.cal-right{grid-column:2}.cal-editor{grid-column:1 / -1;grid-row:2}}.leader-devices{margin-top:20px}.leader-devices label{display:block;margin:12px 0}.leader-devices select{width:100%;max-width:100%}.leader-actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:14px 0}.leader-table{overflow:auto}.leader-table td{white-space:nowrap}.leader-chart{width:100%;height:210px;background:#f5f5ee;margin:16px 0;color:#357252;border-radius:8px}.leader-slider{width:100%}.leader-history{display:flex;justify-content:space-between;gap:15px;padding:16px 0;border-bottom:1px solid #ddd}.leader-history small{display:block}.leader-devices .inline-check{display:flex}.leader-devices .inline-check input{width:auto}td input{max-width:120px}
</style>

<style scoped>
.connection-card{margin-bottom:0}.connection-card .leader-actions{margin:10px 0}.connection-card label{margin:8px 0}.connection-card details summary{margin-top:8px}.leader-devices{margin-top:0}
.calibration-board{margin-top:20px}.calibration-board>h3{margin-bottom:4px}
.calibration-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:28px;align-items:center;padding:16px 0;border-top:1px solid #e6ece1}
.calibration-row:first-of-type{border-top:0;padding-top:10px}
.calibration-source{font-size:11px;font-weight:400;color:#7b8780;margin-left:10px}.calibration-row strong{display:block;font-size:15px;font-weight:500}
.calibration-row p{margin:4px 0 0;max-width:46ch;color:#62716a;font-size:13px;line-height:1.55}
.calibration-row button{justify-self:end;white-space:nowrap}
@media(max-width:640px){.calibration-row{grid-template-columns:1fr;gap:10px;align-items:start}.calibration-row button{justify-self:start}}
</style>

<style scoped>
.leader-connections{padding:16px 20px}.leader-connections>.section-title{margin-bottom:8px}.leader-connections>.section-title button{font-size:12px;padding:7px 12px}
.connection-row{display:grid;grid-template-columns:90px minmax(180px,1fr) minmax(200px,1fr) 108px;gap:16px;align-items:center;padding:14px 0;border-top:1px solid #e6ece1}
.connection-arm{font-size:14px;font-weight:500}.connection-port{min-width:0}.connection-port select{font-size:12px;padding:9px;width:100%;min-width:0}.connection-state{min-width:0;line-height:1.5}.connection-state small{display:block;color:#7b8780;font-size:11px;margin-top:4px;overflow-wrap:anywhere}
.connection-badge{display:inline-block;font-size:12px;color:#6b7970}.connection-badge.ready{color:#287145}.connection-badge.waiting{color:#91631e}.connection-badge.error{color:#a64237}.connection-button{padding:9px 10px;font-size:12px;white-space:nowrap}.connection-tools{display:flex;align-items:start;gap:28px;border-top:1px solid #e6ece1;padding-top:8px}.connection-tools details{flex:1;min-width:0}.connection-tools summary{margin:0;font-size:12px}.connection-advanced{display:grid;grid-template-columns:1fr 1fr;gap:14px}.connection-advanced label{margin:12px 0 0}.connection-advanced select{font-size:12px;padding:8px}.release-actions{display:flex;gap:10px;flex-wrap:wrap}.release-actions button{font-size:12px;padding:8px 12px}.leader-status-strip .dot.offline{background:#a2aaa5}
@media(max-width:1100px){.connection-row{grid-template-columns:80px minmax(140px,1fr) 100px;gap:8px 12px}.connection-state{grid-column:2/-1;grid-row:auto}.connection-button{grid-column:3;grid-row:1}.connection-row>.connection-arm,.connection-row>.connection-port{grid-row:1}}
@media(max-width:600px){.leader-connections{padding:14px}.connection-row{grid-template-columns:minmax(0,1fr) auto}.connection-row>.connection-arm{grid-column:1/-1;grid-row:1}.connection-row>.connection-port{grid-column:1;grid-row:2}.connection-button{grid-column:2;grid-row:2}.connection-state{grid-column:1/-1;grid-row:3}.connection-tools{flex-direction:column;gap:12px}.connection-tools details{width:100%}}
</style>

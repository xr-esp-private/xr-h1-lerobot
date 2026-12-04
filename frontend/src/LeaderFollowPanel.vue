<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {api,type Item} from './platform-api'
import TaskDialog from './TaskDialog.vue'
import HandheldCapturePanel from './HandheldCapturePanel.vue'
const captureEnabled=ref(false),wired=ref<Item|null>(null)
const emit=defineEmits<{data:[device:string]}>()
const props=defineProps<{state:Item}>()
const peers=ref<Item[]>([]),target=ref(''),connected=ref(''),diagnostic=ref<Item|null>(null),job=ref<Item|null>(null),confirm=ref(false),busy=ref(false),error=ref(''),popup=ref(false),stopping=ref(false)
const task=ref('双臂示教片段'),cameras=ref<string[]>(['left','right','head']),mode=ref<'debug'|'record'>('debug')
const segment=ref<{phase:'recording'|'sealing'|'sealed'|'failed',dataset_id:string,task:string,started_at:number,category?:string,samples?:number,error?:string}|null>(null)
const terminal=(j:Item)=>['SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(j.state)
const active=computed(()=>job.value&&!terminal(job.value))
const nativeContract=computed(()=>diagnostic.value?.contract?.coordinate_space==='vendor_joint'&&props.state.source_layout==='vendor-handheld-v1')
const sourceReady=computed(()=>nativeContract.value?!!props.state.control_raw_ready:!!props.state.valid)
const ready=computed(()=>connected.value===target.value&&diagnostic.value?.network_verified&&diagnostic.value?.feedback_ready&&diagnostic.value?.target_ready&&diagnostic.value?.stream_ready&&diagnostic.value?.loaded_calibration_matches&&diagnostic.value?.hardware_enabled&&diagnostic.value?.stream_dynamic_ready&&diagnostic.value?.stream_velocity_ready&&diagnostic.value?.ros_ready&&sourceReady.value)
const recordingActive=computed(()=>active.value&&job.value?.session_id&&segment.value?.phase==='recording')
const now=ref(Date.now()),syncedAt=ref(0)
const elapsed=computed(()=>segment.value?.phase==='recording'?Math.max(0,Math.round(now.value/1000-segment.value.started_at)):0)
const sessionPath=(suffix:string)=>`devices/${target.value}/proxy/follow-sessions/${job.value?.session_id}/${suffix}`
watch(target,()=>{connected.value='';diagnostic.value=null;confirm.value=false;},{flush:'sync'})
watch([()=>props.state.valid,()=>props.state.control_raw_ready,()=>props.state.leader_profile_version,()=>props.state.mapping_version],()=>{confirm.value=false;if((props.state.valid||props.state.control_raw_ready)&&connected.value===target.value&&!active.value&&!busy.value)void connect()})
let timer:ReturnType<typeof setInterval>|undefined,loading=false
async function refresh(){
 if(loading||busy.value)return;loading=true
 try{
  const [d,j,link]=await Promise.all([api('devices'),api('jobs'),api('leader/wired-h1')])
  wired.value=link.enabled?link:null
  peers.value=wired.value?[wired.value]:d.filter((v:Item)=>v.paired&&v.role==='collector')
  const previous=job.value?.id
  job.value=j.filter((v:Item)=>(!wired.value||v.spec.target_device_id===wired.value.device_id)&&v.kind==='follow-control'&&v.spec.source==='leader'&&v.spec.mode==='hardware').sort((a:Item,b:Item)=>b.created_at.localeCompare(a.created_at))[0]||null
  if(job.value?.session_id&&(active.value||previous!==job.value.id||segment.value?.phase==='recording'||segment.value?.phase==='sealing')){
   target.value=job.value!.spec.target_device_id;mode.value=job.value!.spec.purpose==='debug'?'debug':'record'
   if(previous!==job.value!.id){segment.value=null;task.value=job.value!.spec.task;cameras.value=job.value!.spec.cameras||['left']}
   if(job.value!.session_id){
    const session=await api(wired.value?`leader/wired-h1/sessions/${job.value!.session_id}`:`devices/${target.value}/proxy/follow-sessions/${job.value!.session_id}`)
    syncedAt.value=Date.now()
    const r=session.recording
    if(r){segment.value={phase:active.value?'recording':'sealing',dataset_id:r.dataset_id,task:r.task,started_at:Date.parse(r.started_at)/1000};task.value=r.task;cameras.value=r.cameras}
    else if(session.sealing){const r=session.sealing;if(segment.value?.dataset_id!==r.dataset_id)segment.value={phase:'sealing',dataset_id:r.dataset_id,task:r.task,started_at:0};if(segment.value?.phase==='recording')segment.value.phase='sealing'}
   }
  }
  if(!active.value){stopping.value=false;if(segment.value?.phase==='recording')segment.value.phase='sealing'}
  if(segment.value&&segment.value.phase==='sealing')await pollSegment()
  if(!target.value&&peers.value.length===1)target.value=peers.value[0].device_id
 }catch(e:any){error.value='状态同步失败：'+e.message}finally{loading=false}
}
async function pollSegment(){
 if(!target.value||!segment.value)return
 const id=segment.value.dataset_id
 try{
  const list=await api(`devices/${target.value}/proxy/jobs`),j=(list as Item[]).find(v=>v.id===id)
  if(!j||segment.value?.dataset_id!==id)return
  if(['FAILED','CANCELLED','INTERRUPTED'].includes(j.state)){segment.value.phase='failed';segment.value.error=j.error||'片段封存未完成';return}
  if(j.state==='SUCCEEDED'){segment.value.samples=j.samples;const m=await api(`devices/${target.value}/proxy/datasets/${id}`);if(segment.value?.dataset_id===id){segment.value.category=m.category;segment.value.phase='sealed'}}
 }catch(e:any){error.value='片段状态暂未确认：'+e.message}
}
async function connect(){busy.value=true;error.value='';confirm.value=false;try{const id=target.value;const d=await api('leader/robot-link?target_device_id='+encodeURIComponent(id));if(id===target.value){diagnostic.value=d;connected.value=id}}catch(e:any){connected.value='';diagnostic.value=null;error.value=e.message}finally{busy.value=false}}
async function start(){if(!ready.value||!confirm.value||active.value)return;busy.value=true;error.value='';segment.value=null;try{job.value=await api('follow-jobs','POST',{target_device_id:target.value,mode:'hardware',source:'leader',task:task.value||'双臂示教片段',continuous:true,purpose:mode.value,speed_mode:'source',transport:'ros2',velocity_mode:'adaptive',ttl_ms:1000,fps:3,cameras:cameras.value.length?cameras.value:['left'],record:false,confirm:true,start_mode:'absolute'});confirm.value=false}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function stop(){if(!job.value||stopping.value)return;stopping.value=true;error.value='';try{await api('jobs/'+job.value.id+'/cancel','POST',{})}catch(e:any){stopping.value=false;error.value=e.message}}
async function recordStart(){if(!recordingReady.value)return;busy.value=true;error.value='';try{const s=await api(sessionPath('recording'),'POST',{action:'start',task:task.value||'双臂示教片段',cameras:cameras.value.length?cameras.value:['left'],fps:5});segment.value={phase:'recording',dataset_id:s.recording.dataset_id,task:s.recording.task,started_at:Math.floor(Date.now()/1000)}}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function recordStop(){if(!recordingActive.value||!job.value?.session_id)return;busy.value=true;error.value='';try{await api(sessionPath('recording'),'POST',{action:'stop'});if(segment.value)segment.value.phase='sealing';await pollSegment()}catch(e:any){error.value=e.message}finally{busy.value=false}}
const recordingReady=computed(()=>active.value&&now.value-syncedAt.value<3000&&job.value?.session_id&&job.value?.phase!=='aligning'&&mode.value==='record'&&(!segment.value||['sealed','failed'].includes(segment.value.phase)))
const parking=ref(false),parkConfirm=ref(false),bothConfirm=ref(false),parkStatus=ref<{robot:string,leader:string}|null>(null)
async function park(){if(!target.value||active.value)return;busy.value=true;error.value='';parkStatus.value={robot:'回零中…',leader:'—'};try{await api(`devices/${target.value}/proxy/robot-park`,'POST',{confirm:true});parkConfirm.value=false;if(parkStatus.value)parkStatus.value.robot='✓ 整机已回0°并保持'}catch(e:any){error.value=e.message;if(parkStatus.value)parkStatus.value.robot='✗ '+e.message.slice(0,80)}finally{busy.value=false;parking.value=false}}
async function homeLeader():Promise<string>{const q=nativeContract.value?'&native_zero=true':'';const v=await api('leader/home/preview?side=both&speed_deg_s=10'+q);if(!v.available)throw Error(v.blockers?.join('；')||'示教臂回零条件不满足');await api('leader/home','POST',{side:'both',speed_deg_s:10,profile_version:v.profile_version,device_ids:v.device_ids,confirm:true,supported:true});const deadline=Date.now()+90000;while(Date.now()<deadline){await new Promise(r=>setTimeout(r,1500));const h=await api('leader/home');if(['SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(h.state))return h.state==='SUCCEEDED'?'✓ 已回零并卸力':'✗ '+(h.message||h.state);}throw Error('等待回零超时，完成状态未确认，请检查示教回零状态')}
async function parkAll(){if(busy.value||active.value||!target.value)return;busy.value=true;error.value='';parking.value=true;parkStatus.value={robot:'回零中…',leader:'回零中…'};const robot=api(`devices/${target.value}/proxy/robot-park`,'POST',{confirm:true}).then(()=>{if(parkStatus.value)parkStatus.value.robot='✓ 整机已回0°并保持'}).catch((e:any)=>{if(parkStatus.value)parkStatus.value.robot='✗ '+String(e.message||e).slice(0,80);return null});const leader=homeLeader().then(s=>{if(parkStatus.value)parkStatus.value.leader=s}).catch((e:any)=>{if(parkStatus.value)parkStatus.value.leader='✗ '+String(e.message||e).slice(0,80)});await Promise.allSettled([robot,leader]);bothConfirm.value=false;parking.value=false;busy.value=false}
onMounted(()=>{void refresh();timer=setInterval(()=>{now.value=Date.now();void refresh()},1000)});onUnmounted(()=>clearInterval(timer))
</script>
<template><HandheldCapturePanel :state="state" :peers="peers" @enabled="captureEnabled=$event" @data="emit('data',$event)"/><details v-if="!captureEnabled&&!wired" class="panel"><summary>高级：普通跟随调试</summary><section class="panel live-follow"><div class="section-title"><h3>跟随与片段采集</h3><span class="pill">{{mode==='debug'?'调试模式 · 整机不录制':'录制模式 · 片段采集'}}</span></div><p>连接仅检查。启动后先将整机对齐到示教臂当前逻辑角，再持续按示教角度和速度跟随。跟随时可随时开始/结束录制片段，每段一个数据集；对齐帧不作为示教标签。</p><p v-if="state.held_joint_names?.length" class="muted">J7滚轮未参与映射，整机J7保持本次跟随开始时的位置。</p><div class="form-row"><label>整机设备<select v-model="target" :disabled="!!active||busy"><option value="">请选择已配对整机</option><option v-for="p in peers" :key="p.device_id" :value="p.device_id">{{p.name}} · {{p.url}}</option></select></label><button class="secondary" :disabled="busy||!!active||!target" @click="connect">{{connected?'重新检查连接':'连接真机'}}</button></div><p v-if="connected" role="status">{{ready?'连接已就绪，可以确认启动':'已连接，尚不满足启动条件'}}</p><ul v-if="diagnostic&&!ready" class="muted"><li v-for="reason in (state.readiness_errors?.length?state.readiness_errors:diagnostic.blockers)" :key="reason">{{reason}}</li><li v-if="state.valid&&!diagnostic.ros_ready">{{diagnostic.ros_error||'ROS2通信尚未就绪'}}</li><li v-if="state.valid&&(!diagnostic.stream_velocity_ready||!diagnostic.stream_dynamic_ready)">整机动态跟速接口待部署。</li></ul><p v-if="ready&&!active"><label class="follow-confirm"><input v-model="confirm" type="checkbox">已核对左右臂和方向，人员已让开，确认先对齐示教当前角度，再持续跟随。</label></p>
<div v-if="mode==='record'&&(ready||active)" class="record-block"><div class="form-row"><label>片段任务文本（训练语言标签）<input v-model="task" maxlength="500" :disabled="recordingActive"></label><span class="checks"><label v-for="c in ['left','right','head']" :key="c"><input type="checkbox" :value="c" v-model="cameras" :disabled="recordingActive">{{c==='left'?'左相机':c==='right'?'右相机':'头部相机'}}</label></span></div>
<div class="form-row"><button v-if="active&&(!segment||['sealed','failed'].includes(segment.phase))" :disabled="busy||!recordingReady" @click="recordStart">{{segment?'● 开始下一段':'● 开始本段'}}</button><button v-if="recordingActive" class="danger" :disabled="busy" @click="recordStop">■ 结束本段并保存（{{elapsed}}s）</button><span v-if="segment?.phase==='recording'" class="recording-live" role="status">录制中 {{elapsed}}s · 片段 {{segment.dataset_id.slice(0,8)}}</span><span v-else-if="segment?.phase==='sealing'" role="status">封存中…（质检与视频预览，稍候自动刷新）</span><span v-else-if="segment?.phase==='sealed'" class="recording-done" role="status">已保存 {{segment.dataset_id.slice(0,8)}} · {{segment.category==='trainable'?'动作片段合格，可导出':'仅观测'}}{{segment.samples?` · ${segment.samples}帧`:''}}</span><span v-else-if="segment?.phase==='failed'" class="error" role="alert">保存失败：{{segment.error}}</span><button v-if="segment&&['sealed','failed'].includes(segment.phase)" class="secondary" @click="emit('data',target)">查看整机片段 / 取回PC</button></div></div>
<div v-if="!active&&ready" class="form-row mode-row"><span>会话模式：</span><button :class="{secondary:mode!=='debug'}" :disabled="busy" @click="mode='debug'">调试模式（不录制，快速验证）</button><button :class="{secondary:mode!=='record'}" :disabled="busy" @click="mode='record'">录制模式（采集训练素材）</button><span v-if="mode==='debug'" class="muted small">整机端将拒绝任何录制请求</span></div>
<div v-if="!active&&ready" class="record-block"><div class="section-title"><h3>标准位准备（可选，推荐录制前执行）</h3></div><p class="muted small">整机返回0°并保持受力；示教臂返回已记录参考后卸力。J7滚轮需手动放回中位。</p><div class="form-row"><template v-if="bothConfirm"><strong>确认人员已让开双方运动范围？整机双臂回0°保持受力，示教臂回记录零位（结束后自动卸力，J7滚轮不动）。</strong><button :disabled="busy||parking" @click="parkAll">确认双方回零</button><button class="secondary" @click="bothConfirm=false">取消</button></template><button v-else :disabled="busy||parking||!target" @click="bothConfirm=true">双方准备标准位</button><template v-if="parkConfirm"><strong>确认整机回0°并保持受力？</strong><button :disabled="busy||parking" @click="park">确认整机回零</button><button class="secondary" @click="parkConfirm=false">取消</button></template><button v-else class="secondary" :disabled="busy||parking||!target" @click="parkConfirm=true">仅整机回0°</button></div>
<p v-if="parkStatus" role="status" class="park-status">整机：{{parkStatus.robot}} · 示教臂：{{parkStatus.leader}}<span v-if="parking">（限速运动中，请稍候）</span></p></div>
<div class="form-row follow-action-bar"><button v-if="!active" :disabled="busy||!!active||!ready||!confirm" @click="start">启动真机跟随</button><button v-if="active" class="danger" :disabled="stopping" @click="stop">{{stopping?'正在停止，等待整机确认…':'停止跟随'}}</button><button v-if="job" class="secondary" @click="popup=true">查看跟随日志</button></div><details v-if="job"><summary>通信详情 · {{job.state}}</summary><p role="status">{{job.state}} · ROS2发布序号 {{job.published_seq||job.sent||0}} / 整机确认 {{job.ack_seq||0}} · 下发 {{job.send_hz?.toFixed(0)||0}} Hz / 接收 {{job.receive_hz?.toFixed(0)||0}} Hz<span v-if="job.ack_rtt_ms!=null"> · 确认延迟 {{job.ack_rtt_ms.toFixed(0)}} ms</span><span v-if="job.error" class="error"> · {{job.error}}</span></p></details><p v-if="!active&&!ready" class="muted" role="status">请在本工作台连接左右示教臂，并检查整机连接。</p><p v-if="!active&&ready&&!confirm" class="muted">勾选现场确认后可启动跟随。</p><p v-if="active&&mode==='debug'" class="muted" role="status">调试模式：本次会话不录制任何动作/图像数据。</p><p v-if="active&&job?.phase==='aligning'" role="status">正在对齐示教角度，当前最大角度差 {{job.alignment_error_deg?.toFixed(1)}}°。</p><p v-if="job?.joint_limit_names?.length" class="muted">{{job.joint_limit_names.join('、')}} 已到整机标定限位，回拖到范围内即可继续。</p><p v-if="error" class="error" role="alert">{{error}}</p><p class="muted small">断线、电机故障或反馈失效仍会停止，恢复后需手动重新启动。录制片段保存在整机端；训练前在数据中心取回PC并导出。关闭网页不会停止后台任务，请使用“停止跟随”。</p><TaskDialog v-if="popup&&job" :job="job" title="真机跟随日志" @close="popup=false;refresh()"/></section></details></template>
<style scoped>.live-follow{border:2px solid #8ea88a;margin:20px 0}.follow-confirm{display:flex;flex-direction:row;gap:10px;align-items:center}.follow-confirm input{width:auto}.danger{background:#973c2c;color:white}.record-block{border:1px dashed #8ea88a;border-radius:10px;padding:12px;margin:12px 0;background:#f7faf4}.record-block .checks{display:flex;gap:12px;align-items:center}.record-block .checks label{display:flex;gap:6px;align-items:center;margin:0}.record-block .checks input{width:auto}.recording-live{color:#973c2c;font-weight:600}.mode-row{align-items:center;gap:10px}.mode-row button.secondary{opacity:.75}.park-status{margin:6px 0;color:#357252}.recording-done{color:#357252}</style>

<style scoped>.follow-action-bar{position:sticky;bottom:12px;background:#fff;padding:14px;border:1px solid #d9e3d4;border-radius:10px;z-index:3;box-shadow:0 5px 20px #14272815}</style>

<style scoped>.record-block .checks{flex-shrink:0;flex-wrap:wrap}.record-block .checks label{flex:none;white-space:nowrap}</style>

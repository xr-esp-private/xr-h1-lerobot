<script setup lang="ts">
import {ref,computed,onMounted,onUnmounted} from 'vue'
import PolicyRunMonitor from './PolicyRunMonitor.vue'
import {policyRunParams} from './policy-run-params'
import {api,type Item} from './platform-api'
// 2026-11-03 用户定稿:运行面板统一——训练端=本机GPU推理+整机执行;整机端=本机执行。
// 两端同一套UI/语义(开放时长、停止按钮、监控页、环境恢复提示)。
const props=defineProps<{wiredOnly?:boolean}>()
const identity=ref<Item>({}),peers=ref<Item[]>([]),models=ref<Item[]>([]),target=ref('')
const model=ref(''),mode=ref('rehearsal'),task=ref(''),confirmed=ref(false)
const busy=ref(false),stopping=ref(false),error=ref(''),job=ref<Item|null>(null),monitor=ref(false)
let hydrated=false
let revision=0
let timer:ReturnType<typeof setInterval>|null=null
const isTrainer=computed(()=>identity.value.role==='trainer')
const onJetson=computed(()=>!isTrainer.value && identity.value.inference_backend==='jetson')
const chosen=computed(()=>models.value.find(m=>m.episode_id===model.value)||null)
const active=computed(()=>!!job.value&&!['SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(job.value!.state))
const sampleModel=(m:Item)=>String(m.robot_model||'').startsWith('synthetic')||String(m.policy||'').endsWith('smoke')
const envText=(m:Item|null)=>{
  if(!m?.environment)return ''
  const e=m.environment;const parts:string[]=[]
  if(typeof e.lift_position_m==='number')parts.push(`升降 ${e.lift_position_m.toFixed(3)} m`)
  if(e.head&&typeof e.head.pitch_deg==='number')parts.push(`头部 ${e.head.pitch_deg.toFixed(0)}°/${e.head.yaw_deg.toFixed(0)}°`)
  if(e.return_trajectory)parts.push('手臂作业轨迹')
  return parts.join(' · ')
}
const modelTime=(m:Item)=>m.created_at?new Date(m.created_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'—'
const modelLabel=(m:Item)=>sampleModel(m)?`环境验收样例（${m.policy==='smolvla'?'SmolVLA':'ACT'}） / ${m.episode_id.slice(0,12)} · ${modelTime(m)}`:`${m.dataset_task||m.episode_id.slice(0,12)} / ${m.episode_id.slice(0,12)} · ${m.policy==='smolvla'?'SmolVLA':'ACT 基线'} · ${modelTime(m)}`
const homeArmed=ref(false),homing=ref(false),homeNote=ref(''),homeRequest=ref(''),stoppingHome=ref(false)
let homeTimer:ReturnType<typeof setTimeout>|null=null
function armHome(){
  if(homing.value||active.value)return
  if(!homeArmed.value){homeArmed.value=true;homeNote.value='';homeTimer=setTimeout(()=>{homeArmed.value=false},6000);return}
  if(homeTimer)clearTimeout(homeTimer);homeArmed.value=false;homing.value=true;homeNote.value='正在回HOME…'
  homeRequest.value='ret-'+Array.from(crypto.getRandomValues(new Uint8Array(8)),v=>v.toString(16).padStart(2,'0')).join('')
  api('robot-home','POST',{confirm:true,request_id:homeRequest.value})
    .then((r:any)=>{homeNote.value=r.already_parked?'当前已在 HOME':'已沿作业轨迹回到 HOME'})
    .catch((e:any)=>{homeNote.value='回HOME失败：'+e.message})
    .finally(()=>{homing.value=false})
}
async function stopHome(){
  if(!homeRequest.value||stoppingHome.value)return
  stoppingHome.value=true
  try{await api('robot-park-stop','POST',{request_id:homeRequest.value});homeNote.value='已确认停止'}
  catch(e:any){homeNote.value='停止未确认：'+e.message}
  finally{stoppingHome.value=false}
}
async function refresh(){
  if(busy.value||monitor.value)return
  const current=revision
  try{
    const [id,source,m,j]=await Promise.all([api('identity'),props.wiredOnly?api('leader/wired-h1'):api('devices'),api('models'),api('jobs')])
    if(current!==revision||busy.value||monitor.value)return
    identity.value=id
    if(props.wiredOnly){
      peers.value=source?.enabled?[{device_id:source.device_id,name:source.name,url:source.url}]:[]
      if(!target.value&&source?.device_id)target.value=source.device_id
    }else peers.value=source.filter((v:Item)=>v.paired&&v.role==='collector')
    models.value=m.filter((v:Item)=>v.engine!=='onero-official-0.6.1')
    job.value=j.filter((v:Item)=>v.kind==='follow-control'&&v.spec?.source==='policy').sort((a:Item,b:Item)=>b.created_at.localeCompare(a.created_at))[0]||null
    if(!hydrated){
      if(job.value)restoreRun(job.value.spec)
      hydrated=true
    }
    if(isTrainer.value&&!target.value&&peers.value.length)target.value=peers.value[0].device_id
  }catch(e:any){error.value=e.message}
}
function restoreRun(spec:Item){
  model.value=spec.model_id||'';target.value=spec.target_device_id||''
  mode.value=spec.observe_only?'observe':spec.mode||'rehearsal'
  task.value=spec.task||'';confirmed.value=spec.confirm===true
}
async function retry(){
  if(busy.value||active.value||!job.value)return
  restoreRun(job.value.spec)
  await start(job.value.spec)
}
async function freshRound(){
  if(busy.value||active.value||!job.value)return
  restoreRun(job.value.spec)
  await start()
}
async function start(previous?:Item){
  revision++
  busy.value=true;error.value=''
  try{
    const runtime=policyRunParams(mode.value!=='rehearsal',previous)
    if(isTrainer.value){
      const rehearsal=mode.value==='rehearsal'
      if(!rehearsal&&!target.value)throw Error('请选择目标整机')
      const obsKeys=Object.keys(chosen.value?.observation_schema||{})
      const cameras=obsKeys.filter(k=>k.startsWith('observation.images.')).map(k=>k.slice('observation.images.'.length))
      job.value=await api('follow-jobs','POST',{target_device_id:rehearsal&&props.wiredOnly?undefined:target.value,mode:mode.value==='observe'?'hardware':mode.value,observe_only:mode.value==='observe',source:'policy',
        model_id:model.value,task:task.value||chosen.value?.dataset_task||undefined,cameras:cameras.length?cameras:['left'],
        fps:5,ttl_ms:1000,record:false,confirm:confirmed.value,...runtime,
        transport:props.wiredOnly&&!rehearsal?'wired':runtime.transport||'http'})
    }else{
      job.value=await api('local-policy-jobs','POST',{model_id:model.value,mode:mode.value==='observe'?'hardware':mode.value,observe_only:mode.value==='observe',task:task.value||undefined,confirm:confirmed.value,...runtime})
    }
    monitor.value=true
  }catch(e:any){error.value=e.message}finally{revision++;busy.value=false}
}
async function stopRun(){
  if(!job.value)return
  stopping.value=true;error.value=''
  try{await api(`jobs/${job.value.id}/cancel`,'POST',{})}
  catch(e:any){error.value=e.message}finally{stopping.value=false}
}
onMounted(()=>{void refresh();timer=setInterval(()=>{if(!monitor.value&&!busy.value)void refresh()},2000)})
onUnmounted(()=>{if(timer)clearInterval(timer)})
</script>

<template><section class="panel">
  <div class="section-title"><h3>运行模型</h3><span class="pill">{{isTrainer?'本机推理 · 整机执行':onJetson?'整机执行 · 计算板推理':'整机执行 · 本机推理'}}</span></div>
  <p class="muted">{{isTrainer?'相机观测与执行在整机，推理在本机，页面显示实际观测与推理耗时。':onJetson?'相机、执行和这个窗口仍在整机，推理在计算板。日志和耗时显示在原监控窗。':'整机加载模型在本机完成观测与推理，不依赖训练端在线。'}}启动后持续运行，直到按下"停止运行"。新的真机任务使用运动中持续观测与推理、每块16点交接；先恢复升降与头部，再从当前位置就近接入已录作业轨迹。持续运行不代表自动识别每轮完成；需要下一轮时，停止后重新启动回到示教起点。</p>
  <div class="form-row">
    <label v-if="isTrainer">目标整机<select v-model="target" :disabled="active">
      <option value="" disabled>选择已配对整机</option>
      <option v-for="d in peers" :key="d.device_id" :value="d.device_id">{{d.name}} · {{d.url}}</option>
    </select></label>
    <label>模型<select v-model="model" :disabled="active">
      <option value="">选择模型</option>
      <option v-for="m in models" :key="m.episode_id" :value="m.episode_id" :disabled="sampleModel(m)">{{modelLabel(m)}}</option>
    </select></label>
    <label>运行方式<select v-model="mode" :disabled="active">
      <option value="rehearsal">软件演练（不驱动电机）</option>
      <option value="observe">真实观测只推理（不驱动电机）</option>
      <option value="hardware">真机执行</option>
    </select></label>
  </div>
  <label v-if="chosen&&!sampleModel(chosen)&&chosen.policy==='smolvla'">任务文字（SmolVLA 用）<input v-model="task" maxlength="500" :placeholder="chosen.dataset_task||'默认为训练任务'"></label>
  <div v-if="chosen&&mode==='hardware'" class="note" :class="{warn:!envText(chosen)}">
    <template v-if="envText(chosen)"><strong>将自动恢复采集环境：{{envText(chosen)}}</strong><span>（恢复升降和头部后就近接入{{chosen.environment?.return_trajectory?'，手臂沿已录作业轨迹回位':''}}；无需先手动回HOME）</span></template>
    <template v-else><strong>此模型未记录采集环境</strong><span> —— 无法自动恢复升降/头部。请人工把升降和头部调回采集时的位置后再真机运行。</span></template>
  </div>
  <p v-if="mode==='hardware'&&!active"><label class="inline-check"><input v-model="confirmed" type="checkbox"> 已确认接入路径及作业轨迹空间清空，本次运行将驱动真实机械臂</label></p>
  <div class="form-row">
    <template v-if="active">
      <button class="danger" :disabled="stopping" @click="stopRun">{{stopping?'正在停止…':'■ 停止运行'}}</button>
      <button class="secondary" @click="monitor=true">实时监控 · {{job!.state}}</button>
    </template>
    <template v-else>
      <button :disabled="busy||!model||(mode==='hardware'&&!confirmed)||(isTrainer&&!target)" @click="start()">{{busy?'正在启动…':mode==='hardware'?'真机运行':mode==='observe'?'开始真实观测推理':'开始演练'}}</button>
      <button v-if="job" class="secondary" @click="monitor=true">查看上次任务 · {{job.state}}</button>
      <button class="secondary" @click="refresh">刷新状态</button>
    </template>
  </div>
  <div v-if="!active&&!isTrainer" class="form-row" style="margin-top:4px">
    <button class="secondary" :class="{danger:homeArmed}" :disabled="homing" @click="armHome">{{homing?'回HOME中…':homeArmed?'再次点击确认回程空间无干涉':'整机安全回 HOME'}}</button>
    <button v-if="homing" type="button" class="danger" :disabled="stoppingHome" @click="stopHome">{{stoppingHome?'正在停止…':'停止回 HOME'}}</button>
    <span v-if="homeNote" class="muted small" style="align-self:center">{{homeNote}}</span>
  </div>
  <p v-if="error" class="error" role="alert">{{error}}</p>
  <PolicyRunMonitor v-if="monitor&&job" :key="job.id" :job="job" :busy="busy" :error="error" :wired="wiredOnly" @retry="retry" @fresh="freshRound" @updated="value=>job=value" :target="isTrainer&&!wiredOnly?target||undefined:undefined" @close="monitor=false;refresh()"/>
</section></template>

<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import CaptureCameraPreview from './CaptureCameraPreview.vue'
import {api,type Item} from './platform-api'
const props=defineProps<{name?:string,role?:string,collectors?:Item[]}>()
const emit=defineEmits<{saved:[]}>()
const status=ref<Item>({}),session=ref<Item|null>(null),episodes=ref<Item[]>([])
const task=ref('双臂示教'),fps=ref(30),duration=ref(60),cameras=ref(['head','left','right'])
const previewDevice=ref('')
const confirmed=ref(false),busy=ref(false),error=ref(''),notice=ref(''),attached=ref('')
const previewCameras=computed(()=>cameras.value.filter(c=>c==='head'||c==='left'||c==='right'))
const previewTarget=computed(()=>props.role==='collector'?'':previewDevice.value)
watch(()=>props.collectors,list=>{
 if(props.role==='collector')return
 const ids=(list||[]).map(d=>d.device_id)
 if(previewDevice.value&&ids.includes(previewDevice.value))return
 previewDevice.value=ids[0]||''
},{immediate:true})
const labels:Record<string,string>={QUEUED:'等待启动',CONNECTING:'连接官方遥操',TELEOP:'遥操中',STOPPING:'正在停止',SUCCEEDED:'会话已结束',FAILED:'会话异常',INTERRUPTED:'会话已中断',CANCELLED:'已取消',RECORDING:'录制中',FINALIZING:'正在保存',RECORDED:'等待入库'}
const active=computed(()=>session.value&&['QUEUED','CONNECTING','TELEOP','RUNNING','STOPPING'].includes(session.value.state))
const recording=computed(()=>episodes.value.some(e=>['QUEUED','RECORDING','FINALIZING'].includes(e.state)))
const environmentOk=computed(()=>status.value.last_probe?.ok===true)
let timer:ReturnType<typeof setInterval>|undefined,polling=false,disposed=false,lastSealed=''
async function refresh(){
 if(polling)return
 polling=true
 try{
  const state=await api('official/status');if(disposed)return
  status.value=state
  const sid=attached.value||state.session?.id||session.value?.id
  if(sid){
   const detail=await api(`official/sessions/${sid}`);if(disposed)return
   session.value=detail.job;episodes.value=detail.episodes
   if(attached.value&&active.value)await api(`official/sessions/${sid}/heartbeat`,'POST',{})
   const sealed=episodes.value.filter(e=>e.sealed).map(e=>e.id).join(',')
   if(sealed&&sealed!==lastSealed){lastSealed=sealed;emit('saved')}
  }
 }catch(e:any){if(!disposed)error.value=e.message}finally{polling=false}
}
async function action(fn:()=>Promise<void>){busy.value=true;error.value='';notice.value='';try{await fn();await refresh()}catch(e:any){error.value=e.message}finally{busy.value=false}}
function checkEnvironment(){return action(async()=>{await api('official/environment-check','POST',{});notice.value='环境检查已提交，等待检查结果'})}
function start(){return action(async()=>{
 const job=await api('official/sessions','POST',{task:task.value,fps:fps.value,duration_s:duration.value,cameras:cameras.value,teleop_type:'homogeneous',confirm_motion:confirmed.value})
 session.value=job;attached.value=job.id;episodes.value=[];confirmed.value=false
 notice.value='正在进入官方遥操，请观察设备状态'
})}
function attach(){return action(async()=>{attached.value=session.value!.id;await api(`official/sessions/${attached.value}/heartbeat`,'POST',{});notice.value='当前页面已接管会话管理'})}
function record(){return action(async()=>{await api(`official/sessions/${session.value!.id}/episodes`,'POST',{});notice.value='已提交开始录制'})}
function finish(){return action(async()=>{const episode=episodes.value.find(e=>['QUEUED','RECORDING','FINALIZING'].includes(e.state));await api(`official/sessions/${session.value!.id}/episodes/finish`,'POST',{episode_id:episode?.id});notice.value='正在结束片段并保存，遥操继续'})}
function retrySeal(e:Item){return action(async()=>{await api(`official/sessions/${session.value!.id}/episodes/${e.id}/retry-seal`,'POST',{});notice.value='已请求重新校验和封存已有数据'})}
async function stop(){
 error.value=''
 try{await api(`official/sessions/${session.value!.id}/stop`,'POST',{});notice.value='已请求停止遥操，等待清理与保存';await refresh()}
 catch(e:any){error.value=e.message}
}
function pagehide(){if(attached.value&&active.value)navigator.sendBeacon(`/api/v1/official/sessions/${attached.value}/stop`,new Blob(['{}'],{type:'application/json'}))}
onMounted(()=>{void refresh();timer=setInterval(()=>void refresh(),2000);window.addEventListener('pagehide',pagehide)})
onUnmounted(()=>{pagehide();disposed=true;if(timer)clearInterval(timer);window.removeEventListener('pagehide',pagehide)})
</script>

<template>
 <section class="panel official-workflow">
  <div class="section-title"><h3>官方遥操与采集</h3><span class="pill">{{session?labels[session.state]||session.state:'未启动'}}</span></div>
  <p class="muted">运行与录制主机：<strong>{{props.name||status.owner_device_id||'正在读取'}}</strong>。数据保存在这台主机，可在本机数据中心查看。</p>
  <small class="muted">{{status.data_root}}</small>
  <p v-if="error" class="error" role="alert">{{error}}</p><p v-if="notice" class="note" role="status">{{notice}}</p>
  <div class="form-row"><span>{{environmentOk?'官方环境检查通过':'官方环境待检查'}}</span><button class="secondary" :disabled="busy||!status.configured||!!active" @click="checkEnvironment">检查官方环境</button><button class="secondary" @click="refresh">刷新状态</button></div>
  <p v-if="status.blockers?.length" class="muted">{{status.blockers.join(' · ')}}</p>
  <p v-if="status.environment_check_job?.error" class="error">{{status.environment_check_job.error}}</p>
  <p v-if="status.environment_check_job?.state==='RUNNING'||status.environment_check_job?.state==='QUEUED'" class="muted">正在检查环境…</p>
  <template v-if="!active">
   <div class="form-row"><label>任务说明<input v-model="task" maxlength="500"></label><label>录制帧率<input v-model.number="fps" type="number" min="1" max="60"></label><label>每段最长秒数<input v-model.number="duration" type="number" min="1" max="3600"></label></div>
   <div class="form-row"><label v-for="(title,camera) in {head:'头部相机',left:'左腕相机',right:'右腕相机'}" :key="camera"><input v-model="cameras" type="checkbox" :value="camera">{{title}}</label></div>
   <p class="note">进入官方遥操会执行官方默认准备动作。请确认机械臂周围无障碍，并准备好托住示教臂。</p>
   <label><input v-model="confirmed" type="checkbox">我已确认现场可以进入官方遥操</label>
   <p v-if="status.policy_job" class="note">官方策略任务正在占用设备，请先在模型页停止该任务。</p>
   <div><button :disabled="busy||!status.configured||!environmentOk||!confirmed||!task.trim()||!!status.policy_job" @click="start">进入官方遥操</button></div>
  </template>
  <template v-else>
   <p>任务：{{session?.spec.capture.task}} · {{session?.spec.capture.fps}} fps</p>
   <div class="form-row"><button v-if="!attached" class="secondary" @click="attach">继续管理此会话</button><button :disabled="busy||!attached||session?.state!=='TELEOP'||recording" @click="record">开始录制片段</button><button class="secondary" :disabled="busy||!attached||!recording||session?.state!=='TELEOP'" @click="finish">结束并保存片段</button><button class="danger" @click="stop">停止全部</button></div>
   <p class="muted">结束片段后遥操继续；关闭此页面或连接超时会停止会话。停止提交不代表实物已经停稳，请观察设备。</p>
  </template>
  <p v-if="session?.error" class="error">{{session.error}}</p>
  <div v-for="episode in episodes" :key="episode.id" class="job"><strong>{{episode.id.slice(0,8)}}</strong> · {{episode.sealed?'已入库':labels[episode.state]||episode.state}} · {{episode.frames||0}} 帧<p v-if="episode.error||episode.seal_job?.error" class="error">{{episode.error||episode.seal_job.error}}</p><button v-if="!episode.sealed&&['INTERRUPTED','FAILED','CANCELLED'].includes(episode.seal_job?.state)" class="secondary" :disabled="busy" @click="retrySeal(episode)">重试数据入库</button></div>
  <div v-if="previewCameras.length" class="official-preview">
   <div v-if="props.role!=='collector'" class="form-row"><label>预览整机相机<select v-model="previewDevice"><option value="">不预览</option><option v-for="d in props.collectors||[]" :key="d.device_id" :value="d.device_id">{{d.name}} · {{d.url}}</option></select></label></div>
   <CaptureCameraPreview v-if="props.role==='collector'||previewTarget" :target="previewTarget" :cameras="previewCameras"/>
   <p v-else class="muted">未连接已配对整机，暂无法显示 HTTP 相机预览。</p>
  </div>
  <p class="muted">当前使用网页按钮管理片段。手持按钮尚无已核验的官方输入接口。</p>
 </section>
</template>

<style scoped>
.official-workflow label{display:flex;gap:.45rem;align-items:center}.official-workflow input[type=checkbox]{width:auto}.official-workflow small{overflow-wrap:anywhere}.official-workflow .form-row{margin:1rem 0}.official-workflow .job{padding:.7rem 0}.official-preview{margin-top:1rem}
</style>

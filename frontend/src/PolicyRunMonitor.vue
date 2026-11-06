<script setup lang="ts">
import {ref,onMounted,onUnmounted,computed,nextTick} from 'vue'
import Modal from './Modal.vue'
import {api,type Item} from './platform-api'
// 2026-11-03 用户定稿:监控页双栏——左侧实时日志(SSE),右侧相机画面。
const props=defineProps<{job:Item,target?:string,busy?:boolean,error?:string}>()
const emit=defineEmits<{(e:'close'):void;(e:'retry'):void;(e:'updated',job:Item):void}>()
const feeds=(props.job.spec?.cameras||['left','right','head']).map((name:string)=>({name,label:({left:'左相机',right:'右相机',head:'头部相机'})[name as 'left'|'right'|'head']!}))
const frames=ref<Record<string,{url:string,time:string}>>({}),frameErrors=ref<Record<string,string>>({})
const live=ref<Item>({...props.job}),stopping=ref(false),nowTick=ref(Date.now())
const logText=ref(''),streamStatus=ref('正在连接实时日志…'),followLog=ref(true)
const logOutput=ref<HTMLElement|null>(null)
const stopError=ref('')
const requests=new Map<string,AbortController>()
const phases:Record<string,string>={loading:'加载模型',preflight:'验证观测与模型',homing:'先回HOME并确认到位',restoring:'恢复采集姿态',observing:'真实观测只推理',waiting_observation:'等待新观测',waiting_inference:'保持目标并计算下一块',aligning:'对齐中',following:'执行中',holding:'保持中'}
function updateJob(value:Item){live.value=value;emit('updated',value)}
let cameraTimer:ReturnType<typeof setInterval>|null=null,jobTimer:ReturnType<typeof setInterval>|null=null,tickTimer:ReturnType<typeof setInterval>|null=null
let logSource:EventSource|null=null,epoch=0
const active=computed(()=>!!live.value&&!['SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(live.value!.state))
const elapsedText=computed(()=>{
  const j=live.value
  if(!j?.created_at)return '—'
  const end=['SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(j.state)&&j.updated_at?new Date(j.updated_at).getTime():nowTick.value
  const s=Math.max(0,(end-new Date(j.created_at).getTime())/1000)
  return s<60?`${Math.floor(s)} 秒`:s<3600?`${Math.floor(s/60)} 分 ${Math.floor(s%60)} 秒`:`${Math.floor(s/3600)} 时 ${Math.floor(s%3600/60)} 分`
})
async function pollCamera(f:{name:string}){
  if(requests.has(f.name)||document.hidden||!active.value)return
  const current=epoch
  const controller=new AbortController()
  requests.set(f.name,controller)
  const timeout=setTimeout(()=>controller.abort(),4500)
  try{
    const cameraUrl=(props.target?`/api/v1/devices/${encodeURIComponent(props.target)}/proxy/cameras/${f.name}`:`/api/v1/cameras/${f.name}`)+'?size=480x360'
    const response=await fetch(cameraUrl,{signal:controller.signal,cache:'no-store'})
    if(!response.ok)throw Error(`画面暂不可用 · ${response.status}`)
    if(!response.headers.get('content-type')?.startsWith('image/jpeg'))throw Error('未收到相机画面')
    const blob=await response.blob()
    if(current!==epoch)return
    const url=URL.createObjectURL(blob),previous=frames.value[f.name]?.url
    frames.value={...frames.value,[f.name]:{url,time:new Date().toLocaleTimeString('zh-CN',{hour12:false})}}
    if(previous)URL.revokeObjectURL(previous)
    frameErrors.value={...frameErrors.value,[f.name]:''}
  }catch(e:any){
    if(current===epoch)frameErrors.value={...frameErrors.value,[f.name]:e.name==='AbortError'?'画面请求超时':e.message}
  }finally{clearTimeout(timeout);requests.delete(f.name)}
}
function startCameras(){
  epoch++
  const current=epoch
  const loop=async()=>{
    if(current!==epoch||!active.value||document.hidden)return
    for(const f of feeds)void pollCamera(f)
  }
  const period=props.target?1000:600
  void loop();cameraTimer=setInterval(loop,period)
}
function appendLog(text:string,reset:boolean){
  logText.value=(reset?text:logText.value+text).slice(-50000)
  if(followLog.value)void nextTick(()=>{if(logOutput.value)logOutput.value.scrollTop=logOutput.value.scrollHeight})
}
function connectLog(){
  logSource?.close()
  streamStatus.value='正在连接实时日志…'
  logSource=new EventSource(`/api/v1/jobs/${props.job.id}/log-stream`)
  logSource.onopen=()=>{streamStatus.value='实时日志已连接'}
  for(const kind of ['snapshot','log'])logSource.addEventListener(kind,(e)=>{
    appendLog(JSON.parse((e as MessageEvent).data).text,kind==='snapshot')
    streamStatus.value='实时日志已连接'
  })
  logSource.addEventListener('state',(e)=>{updateJob({...live.value,...JSON.parse((e as MessageEvent).data)})})
  logSource.addEventListener('end',()=>{streamStatus.value='任务已结束，日志接收完毕';logSource?.close()})
  logSource.onerror=()=>{streamStatus.value='日志连接中断，自动重连中…'}
}
async function refreshJob(){
  const current=epoch
  try{const value=await api(`jobs/${props.job.id}`);if(current===epoch)updateJob(value)}catch{/*任务记录可能刚被清理*/}
}
async function stopRun(){
  stopping.value=true
  try{await api(`jobs/${live.value!.id}/cancel`,'POST',{})}catch(e:any){stopError.value=e.message}finally{stopping.value=false}
}
onMounted(()=>{
  void refreshJob()
  jobTimer=setInterval(()=>{void refreshJob()},1500)
  tickTimer=setInterval(()=>{nowTick.value=Date.now()},1000)
  startCameras();connectLog()
})
onUnmounted(()=>{
  epoch++
  if(cameraTimer)clearInterval(cameraTimer)
  if(jobTimer)clearInterval(jobTimer)
  if(tickTimer)clearInterval(tickTimer)
  logSource?.close()
  for(const controller of requests.values())controller.abort()
  for(const f of feeds){const u=frames.value[f.name]?.url;if(u)URL.revokeObjectURL(u)}
})
</script>

<template>
  <Modal title="模型运行监控" @close="emit('close')">
  <div class="run-monitor">
    <div class="run-actions">
      <div><strong>整机策略运行监控</strong><small class="muted"> · {{props.job.spec?.model_id?.slice(0,12) || '本机模型'}}</small></div>
      <span class="pill">{{live?.state || props.job.state}}{{live?.phase?` · ${phases[live.phase]||live.phase}`:''}}</span>
      <button class="danger big" v-if="active" :disabled="stopping" @click="stopRun">{{stopping?'正在停止…':'■ 停止运行'}}</button>
      <button v-if="!active" :disabled="busy" @click="emit('retry')">{{busy?'正在重新启动…':'按本次参数重新运行'}}</button>
    </div>
    <p v-if="live?.error||error||stopError" class="banner error" role="alert">{{error||stopError||live?.error}}</p>
    <div class="monitor-body">
      <section class="log-pane">
        <div class="pane-title"><span>实时日志</span><span class="muted" role="status">{{streamStatus}}</span>
          <label class="inline-check"><input v-model="followLog" type="checkbox">自动滚动</label></div>
        <pre ref="logOutput" class="log-output">{{logText || '等待任务输出…'}}</pre>
        <div class="pane-stats">
          <span>已运行 <strong>{{elapsedText}}</strong></span>
          <span>已发动作 <strong>{{live?.sent ?? '—'}}</strong></span>
          <span>实际发送 <strong>{{typeof live?.send_hz==='number'?live.send_hz.toFixed(1):'—'}} Hz</strong></span>
          <span>观测 <strong>{{live?.observation_ms ?? '—'}} ms</strong></span>
          <span>推理 <strong>{{live?.inference_ms ?? '—'}} ms</strong></span>
        </div>
      </section>
      <section class="cam-pane">
        <figure v-for="f in feeds" :key="f.name">
          <img v-if="frames[f.name]?.url" :src="frames[f.name]!.url" :alt="f.label">
          <div v-else class="placeholder">{{frameErrors[f.name]||'正在连接相机…'}}</div>
          <figcaption>{{f.label}}<small class="muted"> · {{frames[f.name]?.time || '—'}}</small><small v-if="frameErrors[f.name]" class="error"> · {{frameErrors[f.name]}}</small></figcaption>
        </figure>
      </section>
    </div>
  </div>
  <template #footer><button class="secondary" @click="emit('close')">{{active?'后台运行并关闭':'返回运行设置'}}</button></template>
  </Modal>
</template>

<style scoped>
.run-monitor{display:flex;flex-direction:column;gap:14px}
.run-actions{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.run-actions>div:first-child{margin-right:auto}
.monitor-body{display:grid;grid-template-columns:1.15fr 1fr;gap:14px;height:58dvh;min-height:320px}
.log-pane{display:flex;flex-direction:column;background:#f3f5ee;border:1px solid #d9e2d3;border-radius:10px;min-width:0;overflow:hidden}
.pane-title{display:flex;align-items:center;gap:12px;padding:10px 14px;font-size:12px;border-bottom:1px solid #d9e2d3;flex-wrap:wrap}
.pane-title .inline-check{margin:0 0 0 auto}
.log-output{flex:1;max-height:none;margin:0;overflow:auto;white-space:pre-wrap;word-break:break-word}
.pane-stats{display:flex;flex-wrap:wrap;gap:10px;padding:10px 14px;font-size:12px;border-top:1px solid #d9e2d3}
.cam-pane{display:flex;flex-direction:column;gap:10px;min-width:0;min-height:0}
.cam-pane figure{flex:1;position:relative;margin:0;display:flex;flex-direction:column;background:#142728;border:1px solid #d9e2d3;border-radius:10px;overflow:hidden;min-height:0}
.cam-pane img{width:100%;flex:1;min-height:0;object-fit:contain}
.cam-pane .placeholder{flex:1;display:flex;align-items:center;justify-content:center;color:#c7d2cc;font-size:13px}
.cam-pane figcaption{padding:6px 12px;font-size:12px;background:#f3f5ee}
@media(max-width:760px){.monitor-body{grid-template-columns:1fr;height:auto}.log-pane{height:40dvh}.cam-pane{flex-direction:row;height:150px}}
</style>

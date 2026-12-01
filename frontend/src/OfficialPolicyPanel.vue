<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from 'vue'
import {api,type Item} from './platform-api'
const models=ref<Item[]>([]),status=ref<Item>({}),job=ref<Item|null>(null),prediction=ref<Item|null>(null)
const model=ref(''),mode=ref('observe'),task=ref(''),duration=ref(60),confirmed=ref(false),attached=ref('')
const busy=ref(false),error=ref(''),notice=ref('')
const active=computed(()=>job.value&&['QUEUED','CONNECTING','RUNNING','STOPPING'].includes(job.value.state))
const chosen=computed(()=>models.value.find(m=>m.episode_id===model.value))
const labels:Record<string,string>={QUEUED:'等待启动',CONNECTING:'连接官方ROS',RUNNING:'运行中',STOPPING:'正在停止',SUCCEEDED:'已结束',FAILED:'失败',INTERRUPTED:'已中断',CANCELLED:'已取消'}
let timer:ReturnType<typeof setInterval>|undefined,polling=false,disposed=false
async function refresh(){
 if(polling)return
 polling=true
 try{
  const [m,s]=await Promise.all([api('models'),api('official/status')]);if(disposed)return
  models.value=m.filter((v:Item)=>v.engine==='onero-official-0.6.1');status.value=s
  const sid=attached.value||s.policy_job?.id||job.value?.id
  if(sid){const detail=await api(`official/sessions/${sid}`);if(disposed)return;job.value=detail.job;prediction.value=detail.policy_state
   if(attached.value&&active.value)await api(`official/sessions/${sid}/heartbeat`,'POST',{})
  }
 }catch(e:any){if(!disposed)error.value=e.message}finally{polling=false}
}
async function start(){
 busy.value=true;error.value='';notice.value=''
 try{const value=await api('official/policy-jobs','POST',{model_id:model.value,mode:mode.value,task:task.value||chosen.value?.dataset_task,duration_s:duration.value,confirm_motion:confirmed.value});job.value=value;attached.value=value.id;confirmed.value=false;prediction.value=null;notice.value='官方策略任务已提交'}catch(e:any){error.value=e.message}finally{busy.value=false}
}
async function attach(){if(job.value){attached.value=job.value.id;await refresh()}}
async function stop(){
 if(!job.value)return
 try{await api(`official/sessions/${job.value.id}/stop`,'POST',{});notice.value='已请求停止，请观察设备状态';await refresh()}catch(e:any){error.value=e.message}
}
function pagehide(){if(attached.value&&active.value)navigator.sendBeacon(`/api/v1/official/sessions/${attached.value}/stop`,new Blob(['{}'],{type:'application/json'}))}
onMounted(()=>{void refresh();timer=setInterval(()=>void refresh(),2000);window.addEventListener('pagehide',pagehide)})
onUnmounted(()=>{pagehide();disposed=true;if(timer)clearInterval(timer);window.removeEventListener('pagehide',pagehide)})
</script>
<template>
 <section v-if="models.length||job" class="panel">
  <div class="section-title"><h3>官方模型运行</h3><span class="pill">{{job?labels[job.state]||job.state:'未启动'}}</span></div>
  <p class="muted">由当前后台主机连接官方 ROS，使用模型保存的预处理器与动作格式。ROS 域：{{status.ros_domain_id??'待配置'}}。</p>
  <p v-if="error||job?.error" class="error" role="alert">{{error||job?.error}}</p><p v-if="notice" class="note" role="status">{{notice}}</p>
  <template v-if="!active">
   <label>官方模型<select v-model="model"><option value="">选择官方模型</option><option v-for="m in models" :key="m.episode_id" :value="m.episode_id">{{m.dataset_task||m.episode_id.slice(0,8)}} · {{m.policy}}</option></select></label>
   <div class="form-row"><label>运行方式<select v-model="mode"><option value="observe">只读观测与推理</option><option value="execute">执行官方策略</option></select></label><label>最长运行秒数<input v-model.number="duration" type="number" min="1" max="3600"></label><label>任务说明<input v-model="task" maxlength="500" :placeholder="chosen?.dataset_task||'使用录制任务说明'"></label></div>
   <p v-if="mode==='observe'" class="note">只读模式订阅实际观测并计算预测动作，可先检查模型输出。</p>
   <template v-else><p class="note">执行模式使用已安装模型，会进入官方准备和运动流程。请确认工作区域可以运动。</p><label><input v-model="confirmed" type="checkbox">我已确认可以执行所选官方模型</label></template>
   <button :disabled="busy||!model||!status.configured||!!status.session||(mode==='execute'&&!confirmed)" @click="start">{{mode==='observe'?'开始只读推理':'开始官方策略执行'}}</button>
  </template>
  <template v-else><p>{{job?.spec.policy.execute?'官方策略执行':'只读观测与推理'}} · {{job?.spec.policy.task}}</p><div class="form-row"><button v-if="!attached" class="secondary" @click="attach">继续管理此任务</button><button class="danger" @click="stop">停止任务</button></div><p class="muted">关闭页面或连接超时会停止任务。停止提交状态与实物停稳需要分别确认。</p></template>
  <p v-if="prediction" class="muted">已处理 {{prediction.frames}} 帧 · {{prediction.execution?'执行模式':'只读模式'}}</p>
  <details v-if="prediction?.action"><summary>最近一次动作输出</summary><pre>{{JSON.stringify(prediction.action,null,2)}}</pre></details>
 </section>
</template>

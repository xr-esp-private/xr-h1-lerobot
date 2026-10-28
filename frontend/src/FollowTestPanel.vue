<script setup lang="ts">
import {ref,onMounted,onUnmounted} from 'vue'
import Modal from './Modal.vue'
import {key} from './platform-api'
type Item=Record<string,any>
const target=ref(''),peers=ref<Item[]>([]),job=ref<Item|null>(null),log=ref(''),error=ref(''),busy=ref(false),popup=ref(false)
const terminal=()=>job.value&&['SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(job.value.state)
let timer:ReturnType<typeof setInterval>
async function api(path:string,method='GET',body?:any){const r=await fetch('/api/v1/'+path,{method,headers:{'Content-Type':'application/json','X-Idempotency-Key':key()},body:body===undefined?undefined:JSON.stringify(body)});const v=await r.json();if(!r.ok)throw Error(typeof v.detail==='string'?v.detail:JSON.stringify(v.detail));return v}
async function refresh(){if(!job.value)return;const id=job.value.id;const current=await api('jobs/'+id);if(job.value?.id!==id)return;job.value=current;const r=await fetch('/api/v1/jobs/'+id+'/log');if(r.ok){const text=(await r.json()).text;if(job.value?.id===id)log.value=text.slice(-20000)}}
async function start(){busy.value=true;error.value='';try{job.value=await api('follow-tests','POST',{target_device_id:target.value||null});log.value='';popup.value=true}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function cancel(){if(!job.value)return;try{await api('jobs/'+job.value.id+'/cancel','POST',{})}catch(e:any){error.value=e.message}}
onMounted(()=>{api('jobs').then(v=>{if(!job.value)job.value=v.find((j:Item)=>j.kind==='follow-test')||null}).catch(()=>{});api('devices').then(v=>peers.value=v.filter((d:Item)=>d.paired&&d.role==='collector')).catch(()=>{});timer=setInterval(()=>refresh().catch(e=>error.value=e.message),1000)})
onUnmounted(()=>clearInterval(timer))
</script>
<template><section class="panel"><div class="section-title"><h3>无示教臂联调</h3><span class="pill">模拟目标 · 不驱动电机</span></div><p>用合成的双臂 14 维角度测试会话、接收确认、重复请求去重、停止和断流超时。不会生成可训练数据，不连接 USB-CAN 或 Driver1。</p><div class="form-row"><label>接收端<select v-model="target" :disabled="!!job&&!terminal()"><option value="">本机模拟接收端（无需 H1 在线）</option><option v-for="p in peers" :key="p.device_id" :value="p.device_id">{{p.name}} · 配对通道联调</option></select></label><button :disabled="busy||!!job&&!terminal()" @click="start">开始模拟联调</button><button v-if="job" class="secondary" @click="popup=true">查看联调日志 · {{job.state}}</button></div><p v-if="error" class="error" role="alert">{{error}}</p><Modal v-if="popup" title="模拟跟随联调" @close="popup=false"><p>合成输入，不驱动 H1；关闭此窗口不停止后台任务。</p><p v-if="job">{{job.state}} · {{job.progress||0}}%</p><p v-if="job?.error" class="error">{{job.error}}</p><pre style="max-height:45vh;overflow:auto">{{log||'等待后台日志…'}}</pre><pre v-if="job?.result">{{JSON.stringify(job.result,null,2)}}</pre><template #footer><button v-if="job&&!terminal()" class="secondary" @click="cancel">停止联调</button><button class="secondary" @click="popup=false">关闭</button></template></Modal></section></template>

<script setup lang="ts">
import {ref,watch,onUnmounted,nextTick,computed} from 'vue'
import Modal from './Modal.vue'
import {api,type Item} from './platform-api'
const props=defineProps<{job:Item,title:string}>(),emit=defineEmits(['close'])
const current=ref<Item>(props.job),text=ref(''),status=ref('正在连接实时日志…'),error=ref(''),output=ref<HTMLElement|null>(null),follow=ref(true)
const terminal=computed(()=>['SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(current.value.state))
let source:EventSource|null=null
function connect(){
 source?.close();current.value=props.job;text.value='';status.value='正在连接实时日志…'
 const id=props.job.id;source=new EventSource('/api/v1/jobs/'+id+'/log-stream')
 source.onopen=()=>status.value='实时日志已连接'
 for(const kind of ['snapshot','log'])source.addEventListener(kind,(event)=>{if(props.job.id!==id)return;const data=JSON.parse((event as MessageEvent).data);text.value=((kind==='snapshot'?'':text.value)+data.text).slice(-50000);if(follow.value)void nextTick(()=>{if(output.value)output.value.scrollTop=output.value.scrollHeight})})
 source.addEventListener('state',event=>{if(props.job.id===id)current.value={...current.value,...JSON.parse((event as MessageEvent).data)}})
 source.addEventListener('end',()=>{status.value='任务已结束';source?.close();api('jobs/'+id).then(j=>{if(props.job.id===id)current.value=j}).catch(e=>error.value=e.message)})
 source.onerror=()=>status.value='连接中断，正在重连…'
}
async function cancel(){try{await api('jobs/'+props.job.id+'/cancel','POST',{})}catch(e:any){error.value=e.message}}
watch(()=>props.job.id,connect,{immediate:true});onUnmounted(()=>source?.close())
</script>
<template><Modal :title="title" @close="emit('close')"><p>{{current.state}} · {{current.progress||0}}% · {{status}}</p><p v-if="current.error||error" class="error" role="alert">{{current.error||error}}</p><label><input v-model="follow" type="checkbox"> 自动滚动</label><pre ref="output" style="max-height:45vh;overflow:auto">{{text||'后台正在准备…'}}</pre><pre v-if="current.result">{{JSON.stringify(current.result,null,2)}}</pre><template #footer><button v-if="!terminal" class="secondary" @click="cancel">停止任务</button><button class="secondary" @click="emit('close')">关闭</button></template></Modal></template>

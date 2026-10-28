<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {api} from './platform-api'
import {directionMessage} from './joint-display'
const props=defineProps<{jointName:string,semantic:Record<string,any>,candidate:Record<string,any>,ready:boolean,reason:string,missingNames:string[],sourceKind:string,disabled:boolean,disabledReason:string}>()
const emit=defineEmits<{saved:[],active:[value:boolean]}>()
const result=ref<Record<string,any>>({state:'IDLE'}),error=ref(''),busy=ref(false)
let timer:ReturnType<typeof setInterval>|undefined;let checking=false
const observing=computed(()=>result.value.state==='OBSERVING')
watch(observing,value=>emit('active',value))
const sameJoint=computed(()=>result.value.name===props.jointName)
async function command(path:string,body:Record<string,any>={}){busy.value=true;error.value='';try{result.value=await api('leader/alignment/'+path,'POST',body);if(path==='save')emit('saved')}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function check(){if(checking||busy.value||!observing.value)return;checking=true;try{result.value=await api('leader/alignment/check','POST',{});error.value=''}catch(e:any){error.value=e.message}finally{checking=false}}
watch(()=>props.jointName,()=>{error.value=''})
onMounted(async()=>{try{result.value=await api('leader/alignment')}catch(e:any){error.value=e.message}timer=setInterval(check,700)})
onUnmounted(()=>{clearInterval(timer);emit('active',false)})
</script>
<template><section class="direction-check">
<h4>自动方向核对</h4><p>目标：{{jointName.startsWith('left')?'左臂':'右臂'}} {{jointName.split('_').at(-1)}} · {{semantic.name}}</p>
<p>{{sourceKind==='handheld_adc'?'拨动滚轮，按整机腕部约定朝':'手动轻拖目标关节，朝'}}“<strong>{{semantic.endpoint_b?.label}}</strong>”方向{{sourceKind==='handheld_adc'?'使输入角变化':'轻拖'}} 5–20°，在拖动后的位置停住约0.6秒，不要放回等待成功。程序只检查目标轴，其他轴可以变化，不控制机械臂。</p>
<p v-if="candidate.verified_direction">已保存方向：{{candidate.verified_direction===1?'RAW 增加对应正向':'RAW 减少对应正向'}}</p>
<p v-if="error" class="error" role="alert">{{error}}</p>
<template v-if="observing"><p role="status">正在检测 {{result.name}}：{{directionMessage(result.message,Number(jointName.at(-1)))}}</p><p>检测轴 {{result.detected_axis||'等待拖动'}} · 变化 {{result.delta_deg?.toFixed(1)??'—'}}°</p><button class="secondary" :disabled="busy" @click="command('cancel')">取消检测</button></template>
<template v-else-if="sameJoint&&result.state==='PASSED'"><p role="status">{{directionMessage(result.message,Number(jointName.at(-1)))}}</p><button :disabled="busy||disabled" @click="command('save',{confirm:true})">确认拖动方向符合提示，保存结果</button><button class="secondary" :disabled="busy" @click="command('cancel')">重新检测</button></template>
<template v-else><p v-if="sameJoint&&result.state!=='IDLE'" role="status">{{directionMessage(result.message,Number(jointName.at(-1)))}}</p><button class="secondary" :disabled="busy||disabled||!ready" @click="command('start',{joint_name:jointName,confirm:true})">{{candidate.verified_direction?'重新检测方向':'开始方向检测'}}</button><small v-if="disabled||!ready" role="status">{{disabledReason||reason}}</small></template>
<p v-if="missingNames.includes(jointName)" class="error" role="status">目标轴尚无新鲜反馈，请检查该轴连接。</p>
<p class="muted small">点击开始后再拖动；成功提示出现后可以放回。物理关节对应与正向动作由你按提示核对。比例和零姿态需确认，H1 实物对应尚待验收。</p>
</section></template>
<style scoped>.direction-check{margin-top:16px;border:1px solid #c5d3bd;padding:14px;border-radius:10px}.direction-check h4{margin-top:0}.direction-check button{margin:4px 6px 4px 0}.direction-check small{display:block}</style>

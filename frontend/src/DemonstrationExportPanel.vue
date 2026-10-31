<script setup lang="ts">
import {ref,computed,onMounted,onUnmounted} from 'vue'
import TaskDialog from './TaskDialog.vue'
import {api,type Item} from './platform-api'
const emit=defineEmits<{train:[id:string]}>()
let timer:ReturnType<typeof setInterval>
const datasets=ref<Item[]>([]),selected=ref<string[]>([]),error=ref(''),busy=ref(false),job=ref<Item|null>(null),popup=ref(false)
const eligible=computed(()=>datasets.value.filter((d:Item)=>d.category==='trainable'))
const allSelected=computed(()=>eligible.value.length>0&&eligible.value.every((d:Item)=>selected.value.includes(d.episode_id)))
function toggleAll(){selected.value=allSelected.value?[]:eligible.value.map((d:Item)=>d.episode_id)}
// 按任务名分组(同任务片段归堆,组内时间倒序);不同任务录制后自然分开
const groups=computed(()=>{const map=new Map<string,Item[]>();for(const d of [...datasets.value].sort((a,b)=>(b.created_at||'').localeCompare(a.created_at||''))){const k=d.task||'未命名任务';if(!map.has(k))map.set(k,[]);map.get(k)!.push(d)}return [...map.entries()].map(([task,items])=>({task,items}))})
function toggleGroup(g:{task:string,items:Item[]}){
  const ids=g.items.filter((d:Item)=>d.category==='trainable').map((d:Item)=>d.episode_id)
  selected.value=ids.every(id=>selected.value.includes(id))?selected.value.filter(id=>!ids.includes(id)):[...new Set([...selected.value,...ids])]
}
async function refresh(){try{datasets.value=(await api('datasets')).filter((d:Item)=>d.source_kind==='h1-follow');selected.value=selected.value.filter(id=>datasets.value.some(d=>d.episode_id===id))}catch(e:any){error.value=e.message}}
async function convert(){busy.value=true;error.value='';try{job.value=await api('dataset-exports','POST',{dataset_ids:selected.value});popup.value=true}catch(e:any){error.value=e.message}finally{busy.value=false}}
onMounted(()=>{void refresh();timer=setInterval(async()=>{if(job.value&&!['SUCCEEDED','FAILED','CANCELLED'].includes(job.value.state))try{job.value=await api('jobs/'+job.value.id)}catch(e:any){error.value=e.message}},2000)});onUnmounted(()=>clearInterval(timer))
</script>
<template><section class="panel"><div class="section-title"><h3>示教数据导出训练集</h3><span><button class="secondary" @click="toggleAll" :disabled="!eligible.length">{{allSelected?'全不选':'全选'}}({{eligible.length}})</button><button class="secondary" @click="refresh">刷新片段</button></span></div><p>先将 H1 片段传至 PC，再选择至少两集真实专家示教数据。导出校验文件完整性与动作合同；时间对齐按录制同口径（2×采样周期），个别超限帧自动跳过，不拦整段。原始片段保留。</p><p v-if="!datasets.length" class="muted">尚无 H1 跟随片段。软件演练不会产生真实可训练数据。</p><div v-for="g in groups" :key="g.task" style="margin:10px 0 2px"><div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:2px"><strong>{{g.task}}</strong><small class="muted">{{g.items.length}} 段 · 已选 {{g.items.filter((d:Item)=>selected.includes(d.episode_id)).length}}</small><button class="secondary" @click="toggleGroup(g)">{{g.items.filter((d:Item)=>d.category==='trainable').every((d:Item)=>selected.includes(d.episode_id))&&g.items.some((d:Item)=>d.category==='trainable')?'组内全不选':'组内全选'}}</button></div><label v-for="d in g.items" :key="d.episode_id" class="inline-check"><input v-model="selected" type="checkbox" :value="d.episode_id" :disabled="d.category!=='trainable'"> {{d.episode_id.slice(0,8)}} · {{d.samples}} 帧 · {{(d.created_at||'').slice(5,16).replace('T',' ')}}<template v-if="d.category!=='trainable'"> · {{d.category}}</template></label></div><button :disabled="busy||selected.length<2" @click="convert">合并并导出 LeRobot 训练集（{{selected.length}} 集）</button><p v-if="selected.length<2" class="muted small">至少选择两段合格的本机动作片段；整机片段请先取回PC。</p><p v-if="job&&!['SUCCEEDED','FAILED','CANCELLED'].includes(job.state)" class="muted small">导出进行中 {{job.progress||0}}% —— 无需在此等待，可到顶部「传输任务」页查看进度，完成后这里会提示。</p><p v-if="job?.state==='SUCCEEDED'" class="success banner">训练集已导出 <button class="secondary" @click="emit('train',job!.dataset_id)">使用此数据训练</button></p><p v-if="job?.state==='FAILED'" class="error" role="alert">导出失败：{{job.error}}</p><p v-if="error" class="error" role="alert">{{error}}</p><TaskDialog v-if="popup&&job" :job="job" title="示教数据导出" @close="popup=false;refresh()"/></section></template>

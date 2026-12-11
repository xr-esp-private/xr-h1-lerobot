<script setup lang="ts">
import {ref,computed,watch} from 'vue'
import {api,type Item} from './platform-api'
import RecordGroup from './RecordGroup.vue'
import {datasetDateTime,filterDatasets,type TimedDataset} from './dataset-time'
import {toggleDatasetGroup} from './dataset-batch'
const props=defineProps<{records:Item[];localOnly?:boolean}>()
const emit=defineEmits<{train:[id:string],launched:[job:Item],busy:[value:boolean],refresh:[]}>()
const datasets=computed(()=>props.records.filter(d=>d.source_kind==='h1-follow'))
const selected=ref<string[]>([]),error=ref(''),busy=ref(false),downsample=ref('640x480')
const search=ref('')
const eligible=computed(()=>datasets.value.filter((d:Item)=>d.category==='trainable'))
const visible=computed(()=>filterDatasets(eligible.value as Array<Item & TimedDataset>,search.value))
const selectedIds=computed(()=>new Set(selected.value))
const allSelected=computed(()=>visible.value.length>0&&visible.value.every(d=>selectedIds.value.has(d.episode_id)))
function toggleAll(){selected.value=[...toggleDatasetGroup(visible.value,selectedIds.value)]}
const expandedTasks=ref<Set<string>>(new Set())
function expandTask(task:string,open:boolean){const next=new Set(expandedTasks.value);open?next.add(task):next.delete(task);expandedTasks.value=next}
// 按任务名分组(同任务片段归堆,组内时间倒序);不同任务录制后自然分开
const groups=computed(()=>{const map=new Map<string,Array<Item & TimedDataset>>();for(const d of visible.value){const k=d.task||'未命名任务';if(!map.has(k))map.set(k,[]);map.get(k)!.push(d)}return [...map.entries()].map(([task,items])=>({task,items}))})
function toggleGroup(g:{task:string,items:Item[]}){
  selected.value=[...toggleDatasetGroup(g.items as Array<Item & TimedDataset>,selectedIds.value)]
}
watch(search,()=>{expandedTasks.value=search.value.trim()?new Set(groups.value.map(g=>g.task)):new Set()})
watch(eligible,rows=>{selected.value=selected.value.filter(id=>rows.some(d=>d.episode_id===id))})
async function convert(){busy.value=true;emit('busy',true);error.value='';try{const j=await api('dataset-exports','POST',{dataset_ids:selected.value,downsample:downsample.value});emit('launched',j)}catch(e:any){error.value=e.message}finally{busy.value=false;emit('busy',false)}}
</script>
<template>
  <section class="panel export-builder">
    <div class="section-title"><h3>选择示教录制</h3><span class="export-available">{{eligible.length}} 条可用录制</span></div>
    <p class="export-intro">选择同一任务的至少两条录制，整理成训练集。原始录制会保留。</p>
    <div class="export-selection-tools"><label><span class="sr-only">搜索示教录制</span><input v-model="search" type="search" placeholder="搜索任务、日期或录制 ID" /></label><button class="secondary" @click="toggleAll" :disabled="busy||!visible.length">{{allSelected?'取消选择当前结果':'全选当前结果'}}（{{visible.length}}）</button><button class="secondary" :disabled="busy" @click="emit('refresh')">刷新</button></div>
    <div v-if="groups.length" class="record-display-tools"><span>{{groups.length}} 个任务分类 · 当前结果已选 {{visible.filter(d=>selectedIds.has(d.episode_id)).length}} 条</span><div><button class="secondary" type="button" @click="expandedTasks=new Set(groups.map(g=>g.task))">展开全部分类</button><button class="secondary" type="button" @click="expandedTasks=new Set()">收起全部分类</button></div></div>
    <div class="export-groups">
      <RecordGroup v-for="g in groups" :key="g.task" :title="g.task" :count="g.items.length" :selected="g.items.filter(d=>selectedIds.has(d.episode_id)).length" :expanded="expandedTasks.has(g.task)" :disabled="busy" select-label="全选本类" clear-label="取消选择本类" @expand="open=>expandTask(g.task,open)" @select="toggleGroup(g)">
        <div class="export-records"><label v-for="d in g.items" :key="d.episode_id" class="export-record"><input v-model="selected" type="checkbox" :value="d.episode_id" :disabled="busy" /><span><strong>{{datasetDateTime(d)}}</strong><small>{{(d.samples||0).toLocaleString()}} 帧<span aria-hidden="true"> · </span>{{d.episode_id.slice(0,12)}}</small></span></label></div>
      </RecordGroup>
      <p v-if="!groups.length" class="export-empty">{{search?'没有符合搜索条件的录制。':localOnly?'还没有可用的本机示教录制。':'还没有可用的本机示教录制，请先从整机取回。'}}</p>
    </div>
    <div class="export-options"><label>图像尺寸<select v-model="downsample" :disabled="busy"><option value="640x480">640 × 480（推荐）</option><option value="480x360">480 × 360（较快）</option><option value="320x240">320 × 240（快速试训）</option><option value="224x168">224 × 168（原厂策略）</option><option value="none">保留原始 1600 × 1200</option></select></label><p>原厂录制是 1600×1200。224×168 与原厂策略输入相同，命令里按高×宽写成 168×224。只缩小这次训练集，原始片段不变。</p></div>
    <p v-if="error" class="banner error" role="alert">{{error}}</p>
    <div class="export-submit"><div><strong>已选 {{selected.length}} 条录制</strong><small>{{selected.length<2?'至少选择2条录制':localOnly?'可在导出任务中查看进度':'生成后可在传输任务中跟踪，无需留在此页'}}</small><small v-if="selected.length>visible.filter(d=>selectedIds.has(d.episode_id)).length">含其他搜索结果中已选择的录制</small></div><div class="export-submit-actions"><button class="secondary" :disabled="busy||!selected.length" @click="selected=[]">清空选择</button><button :disabled="busy||selected.length<2" @click="convert">{{busy?'正在提交…':'生成训练集 →'}}</button></div></div>

  </section>
</template>
<style scoped>
.export-intro{font-size:13px;color:#7c8975;margin:8px 0 20px;line-height:1.8}.export-available{font-size:12px;color:#95a08a}
.export-selection-tools{display:flex;align-items:center;gap:12px;margin:0 0 16px;flex-wrap:wrap}.export-selection-tools label{flex:1;min-width:220px;margin:0}.export-selection-tools input{font-size:13px;padding:11px}.export-selection-tools button{font-size:12px;white-space:nowrap}
.export-groups{border:0;overflow:visible;max-height:none}.export-records{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;padding:16px 0 8px}
.export-record{display:flex;flex-direction:row;align-items:center;gap:12px;margin:0;padding:14px;border:1px solid #e5ebde;border-radius:8px;background:#fff;cursor:pointer;min-width:0;line-height:1.6}.export-record:has(input:checked){border-color:#9bb596;background:#f1f6eb}.export-record input{width:16px;height:16px;margin:0;accent-color:#507956;flex:none}.export-record>span{min-width:0}.export-record strong{font-size:12px;font-weight:500;color:#5a7153;display:block}.export-record small{display:block;color:#86947d;font-size:11px;margin-top:5px;overflow-wrap:anywhere}
.export-options{display:flex;align-items:center;gap:20px;margin:22px 0}.export-options label{margin:0;width:320px;font-size:13px}.export-options select{font-size:13px;padding:11px}.export-options p{margin:20px 0 0;font-size:12px;color:#7d8d73;line-height:1.7}
.export-submit{border-top:1px solid #e3eadc;padding-top:20px;display:flex;align-items:center;gap:18px;justify-content:space-between;flex-wrap:wrap}.export-submit strong{font-size:14px;font-weight:500}.export-submit small{display:block;color:#849477;font-size:12px;margin-top:7px;line-height:1.6}.export-submit-actions{display:flex;gap:12px;flex-wrap:wrap}.export-submit button{white-space:nowrap;font-size:13px}
.export-empty{text-align:center;padding:30px 15px;color:#93a282;font-size:13px;margin:0}.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0)}.modal .export-builder{padding:0;margin:0;border:0}
@media(max-width:760px){.export-selection-tools label{flex-basis:100%;min-width:0}.export-records{grid-template-columns:1fr}.export-options{align-items:flex-start;flex-direction:column;gap:8px}.export-options label{width:100%}.export-options p{margin:0}.export-submit{align-items:flex-start;flex-direction:column}.export-submit-actions{width:100%}.export-submit-actions button{flex:1}}
</style>

<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {api,type Item} from './platform-api'
const props=defineProps<{state:Item}>()
const emit=defineEmits<{pending:[value:boolean],ready:[value:boolean]}>()
type Row={enabled:boolean,open_raw:number|null,closed_raw:number|null}
const rows=ref<Record<string,Row>>({left:{enabled:false,open_raw:null,closed_raw:null},right:{enabled:false,open_raw:null,closed_raw:null}})
const saved=ref<Record<string,Row>>({}),busy=ref(false),loaded=ref(false),errors=ref<Record<string,string>>({}),notices=ref<Record<string,string>>({})
const lockReason=computed(()=>props.state.following?'请先停止跟随再标定':props.state.recording?'请先结束输入录制':props.state.homing&&!['IDLE','SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(props.state.homing.state)?'请等待示教臂回零结束':'')
const title=(s:string)=>s==='left'?'左夹爪':'右夹爪'
const fresh=(s:string)=>props.state.handheld?.[s]?.fresh===true&&Number.isFinite(props.state.handheld[s].joy_raw)&&props.state.handheld[s].joy_raw>=0&&props.state.handheld[s].joy_raw<=4095
const valid=(s:string)=>rows.value[s].open_raw!=null&&rows.value[s].closed_raw!=null&&Math.abs(rows.value[s].open_raw!-rows.value[s].closed_raw!)>=64
const dirty=(s:string)=>JSON.stringify(rows.value[s])!==JSON.stringify(saved.value[s])
watch(()=>busy.value||(loaded.value&&['left','right'].some(s=>dirty(s))),value=>emit('pending',value),{immediate:true})
watch(loaded,value=>emit('ready',value),{immediate:true})
onUnmounted(()=>{emit('pending',false);emit('ready',false)})
function discard(s:string){if(busy.value)return;rows.value[s]={...saved.value[s]};notices.value[s]='未保存修改已放弃';errors.value[s]=''}
function opening(s:string){if(!fresh(s)||!valid(s))return null;const r=rows.value[s],v=(props.state.handheld[s].joy_raw-r.closed_raw!)/(r.open_raw!-r.closed_raw!);return Math.round((v<=.02?0:v>=.98?1:Math.max(0,Math.min(1,v)))*100)}
async function load(){loaded.value=false;busy.value=true;try{const m=await api('leader/mapping');for(const s of ['left','right']){const g=m.grippers?.[s];rows.value[s]={enabled:g?.enabled===true,open_raw:g?.open_raw??null,closed_raw:g?.closed_raw??null};saved.value[s]={...rows.value[s]}}loaded.value=true;errors.value={}}catch(e:any){errors.value.left='读取配置失败：'+e.message}finally{busy.value=false}}
function capture(s:string,point:'open_raw'|'closed_raw'){if(!fresh(s)||lockReason.value||busy.value)return;rows.value[s][point]=props.state.handheld[s].joy_raw;notices.value[s]=(point==='open_raw'?'张开':'闭合')+'位置已采集';errors.value[s]=''}
async function save(s:string){if(busy.value||!loaded.value||lockReason.value)return;if(!valid(s)&&(rows.value[s].enabled||rows.value[s].open_raw!=null||rows.value[s].closed_raw!=null)){errors.value[s]='请重新采集两个位置，行程差至少为64';return}busy.value=true;errors.value[s]='';notices.value[s]='';try{const m=await api('leader/gripper-mapping','POST',{[s]:rows.value[s]});const g=m.grippers[s];rows.value[s]={enabled:g.enabled===true,open_raw:g.open_raw??null,closed_raw:g.closed_raw??null};saved.value[s]={...rows.value[s]};notices.value[s]=g.enabled?'已保存并启用，下次启动跟随生效':'已停用该侧夹爪控制'}catch(e:any){errors.value[s]=e.message}finally{busy.value=false}}
onMounted(load)
</script>
<template>
<section class="gripper-calibration" v-if="state.source_layout==='vendor-handheld-v1'">
  <div class="gripper-head"><div><h3>夹爪标定</h3><p>采集扳机两端位置，预览开合比例。此处操作不会驱动夹爪。</p></div><button class="secondary" :disabled="busy||['left','right'].some(s=>loaded&&dirty(s))" @click="load">重新读取</button></div>
  <p v-if="lockReason" class="note" role="status">{{lockReason}}</p>
  <div class="gripper-grid"><article v-for="s in ['left','right']" :key="s" class="gripper-side">
    <div class="gripper-side-head"><h3>{{title(s)}}</h3><span class="pill">{{saved[s]?.enabled?'已启用':'未启用'}}{{dirty(s)&&loaded?' · 未保存':''}}</span></div>
    <p :class="fresh(s)?'live':'error'" role="status">{{fresh(s)?'手持输入在线':'等待新鲜手持反馈，暂不能采集'}}<template v-if="fresh(s)&&state.handheld[s].joy_changed===false">。尚未观察到扳机变化，请松开再按压确认</template></p>
    <div class="capture-step">
      <div class="capture-copy"><span class="step-number">1</span><div><strong>松开扳机</strong><small>对应夹爪完全闭合</small></div></div>
      <div class="capture-action"><span class="capture-value">{{rows[s].closed_raw??'待采集'}}</span><button class="secondary" :disabled="busy||!loaded||!!lockReason||!fresh(s)" @click="capture(s,'closed_raw')">{{rows[s].closed_raw==null?'采集闭合位置':'重新采集闭合'}}</button></div>
    </div>
    <div class="capture-step">
      <div class="capture-copy"><span class="step-number">2</span><div><strong>按住扳机到底</strong><small>对应夹爪完全张开</small></div></div>
      <div class="capture-action"><span class="capture-value">{{rows[s].open_raw??'待采集'}}</span><button class="secondary" :disabled="busy||!loaded||!!lockReason||!fresh(s)||rows[s].closed_raw==null" @click="capture(s,'open_raw')">{{rows[s].open_raw==null?'采集张开位置':'重新采集张开'}}</button></div>
    </div>
    <div class="opening-preview"><strong>开度预览 {{opening(s)==null?'—':opening(s)+'%'}}</strong><progress :value="opening(s)??0" max="100" :aria-label="title(s)+'开度预览'"></progress><small>闭合 0%，张开 100%。仅预览。</small></div>
    <p v-if="rows[s].open_raw!=null&&rows[s].closed_raw!=null&&!valid(s)" class="error" role="alert">两次读数太接近，请确认扳机确实变化后重新采集。输入 0 本身是合法读数。</p>
    <label class="inline-check"><input v-model="rows[s].enabled" type="checkbox" :disabled="busy||!loaded||!!lockReason||(!valid(s)&&!rows[s].enabled)">跟随时使用此扳机控制{{title(s)}}</label>
    <div class="gripper-actions">
      <button :disabled="busy||!loaded||!!lockReason||!dirty(s)||(!valid(s)&&(rows[s].enabled||rows[s].open_raw!=null||rows[s].closed_raw!=null))" @click="save(s)">{{busy?'保存中…':rows[s].enabled?'保存并启用':'保存为停用'}}</button>
      <button v-if="loaded&&dirty(s)" class="secondary" :disabled="busy" @click="discard(s)">放弃未保存修改</button>
    </div>
    <p v-if="errors[s]" class="error" role="alert">{{errors[s]}}</p><p v-if="notices[s]" class="saved-message" role="status">{{notices[s]}}</p>
    <details><summary>输入诊断</summary><p>JOY {{state.handheld?.[s]?.joy_raw??'—'}}，最近范围 {{state.handheld?.[s]?.joy_min??'—'}}–{{state.handheld?.[s]?.joy_max??'—'}}，行程差 {{valid(s)?Math.abs(rows[s].open_raw!-rows[s].closed_raw!):'不足 64 或未采齐'}}</p></details>
  </article></div>
</section>
</template>
<style scoped>
.gripper-head{display:flex;justify-content:space-between;align-items:flex-start;gap:24px;margin-bottom:8px}
.gripper-head h3,.gripper-side-head h3{margin:0}
.gripper-head p,.live,details p{margin:6px 0 0;color:#62716a;font-size:13px;line-height:1.55}
.gripper-head button{flex:none}
.gripper-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:28px;margin-top:12px}
.gripper-side{min-width:0;padding:4px 4px 4px 18px;border-left:3px solid #d7e2cf}
.gripper-side-head{display:flex;align-items:center;justify-content:space-between;gap:12px}
.capture-step{display:grid;gap:10px;padding:16px 0;border-top:1px solid #e6ece1}
.capture-copy{display:flex;align-items:flex-start;gap:12px}
.capture-copy small{display:block;margin-top:4px;color:#72826a;line-height:1.45}
.capture-action{display:flex;align-items:center;justify-content:space-between;gap:16px}
.capture-action button{flex:none;padding:9px 14px;font-size:13px}
.step-number{flex:none;width:28px;height:28px;display:grid;place-items:center;border-radius:50%;background:#e5ecdf;font-size:13px}
.capture-value{font-variant-numeric:tabular-nums;font-size:15px;color:#203334}
.opening-preview{background:#f4f7f0;padding:14px 16px;border-radius:8px}
.opening-preview strong{font-size:14px}
.opening-preview small{display:block;color:#72826a}
.gripper-actions{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}
.saved-message{color:#357252;margin:12px 0 0}
details p{margin-top:8px}
@media(max-width:1100px){.gripper-grid{grid-template-columns:1fr}.gripper-head{flex-direction:column;align-items:flex-start}}
</style>

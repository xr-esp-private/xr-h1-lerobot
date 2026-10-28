<script setup lang="ts">
import {computed,ref} from 'vue'
import Modal from './Modal.vue'
import {api,type Item} from './platform-api'
const props=defineProps<{state:Item}>();const emit=defineEmits<{changed:[]}>()
const submitted=ref(false)
const opened=ref(false),side=ref('both'),speed=ref(10),preview=ref<Item|null>(null),supported=ref(false),busy=ref(false),error=ref(''),local=ref<Item|null>(null)
const result=computed<Item>(()=>{const remote=props.state.homing;return remote?.id&&(!local.value||remote.id===local.value.id)?remote:(local.value||remote||{state:'IDLE'})})
const active=computed(()=>!['IDLE','SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(result.value.state))
const manualHands=computed(()=> (preview.value?.manual_inputs||[]).map((hand:Item)=>{const input=props.state.handheld?.[hand.side];const joint=props.state.joints?.find((j:Item)=>j.name===hand.name);return {...hand,current_adc1:input?.fresh?input.adc1_raw:null,logical_rad:input?.fresh?joint?.position_rad:null}}))
const deg=(v:any)=>typeof v==='number'?(v*180/Math.PI).toFixed(1)+'°':'—'
const sideLabel=(s:string)=>s==='left'?'左臂':s==='right'?'右臂':'双臂'
async function load(){busy.value=true;error.value='';try{preview.value=await api('leader/home/preview?side='+side.value+'&speed_deg_s='+speed.value)}catch(e:any){preview.value=null;error.value=e.message}finally{busy.value=false}}
async function open(){opened.value=true;supported.value=false;submitted.value=false;await load()}
async function start(){if(submitted.value||!supported.value||!preview.value?.available)return;busy.value=true;error.value='';try{local.value=await api('leader/home','POST',{side:side.value,speed_deg_s:speed.value,profile_version:preview.value.profile_version,device_ids:preview.value.device_ids,confirm:true,supported:true});submitted.value=true;emit('changed')}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function stop(){if(!result.value.id)return;error.value='';try{local.value=await api('leader/home/'+result.value.id+'/stop','POST',{});emit('changed')}catch(e:any){error.value=e.message}}
</script>
<template>
<section class="panel leader-home"><div class="section-title"><h3>示教臂回到已记录零位</h3><span class="pill">仅示教 J1–J6 · 会运动</span></div>
<p>将示教电机返回已保存的参考姿态，到位后卸力。整机H1保持不动；{{state.held_joint_names?.length?'J7滚轮未参与映射，无需回中。':'J7手持滚轮需要手动回中。'}}</p>
<p class="muted small">返回记录姿态不代表这个姿态已经与整机标准零位一致。结束卸力时请托住示教臂。</p>
<div class="home-actions"><label>范围<select v-model="side" :disabled="active||busy"><option value="both">双臂</option><option value="left">左臂</option><option value="right">右臂</option></select></label><label>回零速度<select v-model.number="speed" :disabled="active||busy"><option :value="1">1°/s</option><option :value="3">3°/s</option><option :value="5">5°/s</option><option :value="10">10°/s（默认）</option></select></label><button :disabled="busy||active||!!state.recording" @click="open">预览并确认返回零位</button><button v-if="active" class="danger" @click="stop">停止并卸力（请托住）</button></div>
<p v-if="error" class="error" role="alert">{{error}}</p>
<div v-if="result.state!=='IDLE'" class="home-state"><strong>{{result.state}} · {{result.progress||0}}%</strong><p role="status">{{result.message}}</p><progress v-if="active" :value="result.progress||0" max="100"></progress></div>
<Modal v-if="opened" title="确认示教臂返回记录零位" :busy="busy" @close="opened=false">
<p><strong>本操作会使能并移动{{sideLabel(side)}}示教臂的J1–J6，到位后自动卸力。</strong>不会给H1发送动作；不会写电机固件零点。</p>
<p>请托住示教臂，并让人员及物品离开运动范围。返回目标是当前已应用版本保存的姿态。</p>
<p v-if="error" class="banner error">{{error}}</p>
<template v-if="preview"><p>零位版本 {{preview.profile_version?.slice(0,12)||'未应用'}} · 速度 {{speed}}°/s · 预计 {{preview.estimated_s}} 秒</p><p>{{preview.j7_note}}</p><p v-for="hand in manualHands" :key="hand.side" class="muted small">{{sideLabel(hand.side)}} J7：当前 ADC {{hand.current_adc1??'—'}} → {{state.held_joint_names?.includes(hand.name)?'未参与映射，无需回中':'保存的参考中位 ADC '+(hand.reference_adc1??'—')}} · 当前逻辑角 {{deg(hand.logical_rad)}}</p>
<ul v-if="preview.blockers.length&&!active" class="error"><li v-for="reason in preview.blockers" :key="reason">{{reason}}</li></ul>
<div class="home-table"><table><thead><tr><th>关节</th><th>预览时编码器角</th><th>已记录零位编码器角</th><th>预计变化</th></tr></thead><tbody><tr v-for="row in preview.rows" :key="row.name"><td>{{sideLabel(row.name.split('_')[0])}} J{{row.name.at(-1)}}</td><td>{{deg(row.current_raw_rad)}}</td><td>{{deg(row.target_raw_rad)}}</td><td>{{deg(row.difference_rad)}}</td></tr></tbody></table></div>
<p class="muted small">目标列是电机原始角度，可以不等于数值0°；移动到这些保存值时，逻辑角度才接近0°。</p>

</template>
<div v-if="result.state!=='IDLE'" class="home-state"><p role="status">{{result.state}} · {{result.progress||0}}% · {{result.message}}</p><progress v-if="active" :value="result.progress||0" max="100"></progress></div>
<p v-if="active" class="muted">关闭弹窗不会停止后台回零；需要中止时点击“停止并卸力”。</p>
<template #footer><div class="home-footer"><label v-if="preview&&!active&&!submitted" class="home-confirm"><input v-model="supported" type="checkbox">我已托住示教臂并让开运动范围，确认到位后会自动卸力。</label><div class="home-footer-actions"><button v-if="preview&&!active&&!submitted" :disabled="busy||!supported||!preview.available" @click="start">确认{{sideLabel(side)}}回到记录零位并卸力</button><button v-if="active" class="danger" @click="stop">停止并卸力（请托住）</button><button class="secondary" :disabled="busy" @click="opened=false">关闭</button></div></div></template>
</Modal>
</section>
</template>
<style scoped>.leader-home{margin:20px 0;border:1px solid #b4ba9d}.home-actions{display:flex;align-items:end;gap:12px;flex-wrap:wrap}.home-actions label{display:flex;flex-direction:column;gap:6px}.home-state{margin-top:16px;padding:12px;background:#f1f4eb;border-radius:8px}.home-state progress{width:100%}.home-footer{width:100%}.home-footer-actions{display:flex;gap:12px;justify-content:space-between;flex-wrap:wrap}.home-confirm{display:flex;flex-direction:row;text-align:left;justify-content:flex-start;gap:10px;align-items:center;margin:18px 0}.home-confirm input{width:auto}.home-table{max-height:340px;overflow:auto}.danger{background:#973c2c;color:white}</style>

<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import Modal from './Modal.vue'
import GripDiagram from './GripDiagram.vue'
import {api,type Item} from './platform-api'
const props=defineProps<{state:Item}>()
const emit=defineEmits<{saved:[],close:[]}>()
const SIDES=['left','right'] as const
const DIRS:[string,string][]=[['up','上'],['down','下'],['left','左'],['right','右'],['center','中']]
const GLYPH2DIR:Record<string,string>={'上':'up','下':'down','左':'left','右':'right','中':'center'}
const DEFAULT_BITS:Record<string,number>={up:3,down:1,left:4,right:2,center:0}
const phase=ref<'blocked'|'run'|'done'|'saved'>('blocked')
const captured=ref<Record<string,Record<string,number>>>({})
const error=ref(''),busy=ref(false)
const existing=ref<Item|null>(null),existingSource=ref('saved')
let waitRelease=false
const sideIdx=ref(0),dirIdx=ref(0)
const side=computed(()=>SIDES[sideIdx.value])
const dir=computed(()=>DIRS[dirIdx.value])
const buttons=computed<boolean[]>(()=>props.state.handheld?.[side.value]?.buttons||[])
const connected=computed(()=>!!(props.state.handheld?.left?.buttons||[]).length&&!!(props.state.handheld?.right?.buttons||[]).length)
const wizardBitOf=(s:string,glyph:string)=>captured.value[s]?.[GLYPH2DIR[glyph]]??DEFAULT_BITS[GLYPH2DIR[glyph]]
watch(buttons,arr=>{
 if(phase.value!=='run'||!arr.length)return
 const pressed=arr.map((v,i)=>v?i:-1).filter(i=>i>=0)
 if(!pressed.length){waitRelease=false;return}
 if(waitRelease)return
 waitRelease=true
 const bit=pressed[0]
 const used=Object.entries(captured.value[side.value]||{}).find(([,b])=>b===bit)
 if(used){error.value=`这个键已绑定【${DIRS.find(d=>d[0]===used[0])?.[1]}】。请按提示改按【${dir.value[1]}】键，或点“重新标定本侧”。`;return}
 error.value=''
 captured.value={...captured.value,[side.value]:{...captured.value[side.value],[dir.value[0]]:bit}}
 if(dirIdx.value<4)dirIdx.value++
 else if(sideIdx.value===0){sideIdx.value=1;dirIdx.value=0}
 else phase.value='done'
})
function start(){phase.value='run';captured.value={};sideIdx.value=0;dirIdx.value=0;error.value='';waitRelease=false}
if(connected.value)start()
function restartSide(){captured.value={...captured.value,[side.value]:{}};dirIdx.value=0;error.value='';waitRelease=false}
async function save(){busy.value=true;error.value='';try{
 await api('leader/handheld-capture/button-calibration','POST',{left:captured.value.left,right:captured.value.right})
 phase.value='saved';emit('saved')
}catch(e:any){error.value=e.message}finally{busy.value=false}}
void api('leader/handheld-capture/button-calibration').then((v:Item)=>{existing.value=v.calibration||null;existingSource.value=v.source||'saved'}).catch(()=>{})
const dirName=(d:string)=>DIRS.find(x=>x[0]===d)?.[1]||d
</script>
<template>
 <Modal title="手柄按键标定" :busy="busy" @close="emit('close')">
  <p class="hint">按示意图逐个按下实体方向键，系统自动记录每个方向对应的按键。左右两侧各5键，一次只按一个键，松开后再按下一个。标定后，示教页和按键映射都用“上/下/左/右/中”称呼按键。</p>
  <p v-if="!connected&&phase==='blocked'" class="cal-warn">两侧手柄未连接或没有反馈：请先在示教页连接左右示教臂。</p>
  <template v-if="phase==='run'">
   <p v-if="existing" class="hint cal-existing">{{existingSource==='default'?'默认键位':'已保存标定'}}：{{DIRS.map(d=>d[1]+'=键'+((existing?.left?.[d[0]]??0)+1)).join(' · ')}}；本次保存将覆盖。</p>
   <div class="cal-prompt">📍 {{side==='left'?'左手柄':'右手柄'}} · 第{{dirIdx+1}}/5步：请按下【{{dir[1]}}】键</div>
   <div class="cal-grip"><GripDiagram :side="side" :buttons="buttons" :bit-of="wizardBitOf" :bit-label="()=>''" :highlight-glyphs="[dir[1]]" :dim="!buttons.length"/></div>
   <p v-if="error" class="cal-error" role="alert">{{error}}</p>
   <div class="cal-actions"><button class="secondary" @click="restartSide">重新标定本侧</button><button class="secondary" @click="emit('close')">取消</button></div>
  </template>
  <template v-else-if="phase==='done'">
   <p>标定完成，请确认无误后保存（键N=协议按键编号）：</p>
   <table class="cal-table"><thead><tr><th>方向</th><th>左手柄</th><th>右手柄</th></tr></thead>
    <tbody><tr v-for="d in DIRS" :key="d[0]"><td>{{d[1]}}</td><td>键{{(captured.left?.[d[0]]??0)+1}}</td><td>键{{(captured.right?.[d[0]]??0)+1}}</td></tr></tbody></table>
   <p v-if="error" class="cal-error" role="alert">{{error}}</p>
   <div class="cal-actions"><button :disabled="busy" @click="save">保存标定</button><button class="secondary" @click="start">重新标定</button><button class="secondary" @click="emit('close')">取消</button></div>
  </template>
  <template v-else-if="phase==='saved'">
   <p class="cal-ok">✅ 手柄按键标定已保存。示教页手柄图和按键映射现在按真实键位显示。</p>
   <div class="cal-actions"><button @click="emit('close')">关闭</button></div>
  </template>
  <template v-else>
   <p class="cal-ok">⚠️ 两侧手柄未连接或没有反馈：请先在示教页连接左右示教臂，然后重新打开「手柄按键标定」。</p>
   <div class="cal-actions"><button class="secondary" @click="emit('close')">关闭</button></div>
  </template>
 </Modal>
</template>
<style scoped>
.hint{font-size:12px;color:#6e8074;line-height:1.7}
.cal-warn{color:#8a5a17;background:#fdf6e3;border:1px solid #ead9ad;border-radius:5px;padding:7px 9px;font-size:12px}
.cal-prompt{font-size:14px;font-weight:700;color:#1f6e3a;background:#edf5e6;border-radius:6px;padding:10px 12px;margin:10px 0}
.cal-grip{display:flex;justify-content:center;margin:8px 0}
.cal-grip>div{width:min(200px,60vw)}
.cal-error{font-size:12px;color:#a64237;background:#fdf0eb;border-radius:5px;padding:8px 10px}
.cal-ok{font-size:13px;color:#1f6e3a;font-weight:600}
.cal-existing{margin-top:2px}
.cal-actions{display:flex;gap:10px;margin-top:14px;justify-content:flex-end}
.cal-table{width:100%;border-collapse:collapse;font-size:12px;margin:8px 0}
.cal-table th,.cal-table td{border:1px solid #dae5d3;padding:6px 8px;text-align:center}
.cal-table th{background:#f4f7f2;color:#53695e}
</style>

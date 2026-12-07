<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {key} from './platform-api'

defineProps<{locked:boolean}>()
const emit=defineEmits<{active:[value:boolean],bound:[]}>()
const state=ref({ready:false,session_id:null as string|null,step:'IDLE',init_command:''})
const supported=ref(false),busy=ref(false),error=ref('')
const active=computed(()=>['UNPLUG','LEFT','RIGHT'].includes(state.value.step))
const steps=[{id:'UNPLUG',label:'拔掉两侧'},{id:'LEFT',label:'插入左臂'},{id:'RIGHT',label:'插入右臂'}]
const instruction=computed(()=>({
  UNPLUG:'拔掉左右两臂的 USB，Hub 可以保留，然后点下一步。',
  LEFT:'只插左臂 USB，右臂保持拔出，然后点“识别左臂”。',
  RIGHT:'左臂保持连接，再插右臂 USB，然后点“完成绑定”。',
}[state.value.step] || ''))
const nextLabel=computed(()=>({UNPLUG:'已拔掉两侧，下一步',LEFT:'识别左臂',RIGHT:'完成绑定'}[state.value.step] || '下一步'))
let timer:ReturnType<typeof setInterval>|undefined
watch(active,value=>emit('active',value),{immediate:true})
async function request(path='',body?:Record<string,unknown>){
  const response=await fetch('/api/v1/leader/serial-binding'+path,body===undefined?{}:{
    method:'POST',headers:{'Content-Type':'application/json','X-Idempotency-Key':key()},body:JSON.stringify(body),
  })
  const value=await response.json()
  if(!response.ok)throw Error(typeof value.detail==='string'?value.detail:'USB 绑定暂时不可用，请重试')
  return value
}
async function load(){if(!busy.value)state.value=await request()}
async function action(path:string,body:Record<string,unknown>){
  busy.value=true;error.value=''
  try{
    state.value=await request(path,body)
    if(state.value.step==='DONE'){supported.value=false;emit('bound')}
  }catch(e:any){error.value=e.message}
  finally{busy.value=false}
}
onMounted(async()=>{
  try{await load()}catch(e:any){error.value=e.message}
  timer=setInterval(()=>{load().catch(()=>{})},3000)
})
onUnmounted(()=>{if(timer)clearInterval(timer);emit('active',false)})
</script>

<template>
  <section class="panel usb-binding" aria-label="左右 USB 绑定">
    <div class="section-title"><h3>左右 USB 绑定</h3><span class="pill">{{state.step==='DONE'?'已完成':active?'绑定中':'换口后重新绑定'}}</span></div>
    <p class="muted small usb-description">按提示先插左臂、再插右臂，自动识别，无需选择串口号。动作姿态和标定按物理左右臂保留。</p>
    <div v-if="error" class="banner error" role="alert">{{error}}</div>
    <template v-if="active">
      <ol class="usb-steps"><li v-for="item in steps" :key="item.id" :class="{current:state.step===item.id}" :aria-current="state.step===item.id?'step':undefined">{{item.label}}</li></ol>
      <p class="usb-instruction" role="status">{{instruction}}</p>
      <p v-if="state.step==='RIGHT'" class="muted small">左臂已识别。保持 Hub 和左臂插口不动。</p>
      <div class="usb-actions">
        <button :disabled="busy||locked" @click="action('/next',{session_id:state.session_id,step:state.step})">{{busy?'正在处理…':nextLabel}}</button>
        <button class="secondary" :disabled="busy" @click="action('/cancel',{session_id:state.session_id})">取消绑定</button>
      </div>
    </template>
    <template v-else>
      <p v-if="state.step==='DONE'" class="banner success" role="status">左右绑定已生效，下方连接选项已更新。可分别连接示教臂。</p>
      <p v-if="state.step==='EXPIRED'" class="muted small">上次绑定步骤已超时，请重新开始。</p>
      <template v-if="state.ready">
        <div class="usb-controls">
          <label class="usb-confirm"><input v-model="supported" type="checkbox" :disabled="busy||locked"><span>已结束示教/采集，双臂已扶稳承托</span></label>
          <button :disabled="busy||locked||!supported" @click="action('/start',{supported:true})">开始左右绑定</button>
        </div>
        <p class="muted small usb-footnote">开始后会断开网页中的两侧 USB 连接，绑定完成后由你手动连接。</p>
        <p v-if="locked" class="muted small usb-footnote">请先结束当前调姿、采集或回零任务。</p>
      </template>
      <details v-else><summary>USB 绑定服务尚未就绪</summary><p>正常安装和升级会自动配置；已有安装请运行一次标准服务安装，随后即可在网页操作：</p><code>{{state.init_command||'正在读取安装方式…'}}</code></details>
    </template>
  </section>
</template>

<style scoped>
.usb-binding{margin-bottom:18px}
.usb-description{margin:0 0 16px}
.usb-controls{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
.usb-controls>button{flex:none;margin:0}
.usb-steps{display:flex;gap:28px;flex-wrap:wrap;padding-left:22px;color:#7b8780}
.usb-steps .current{font-weight:600;color:#234d40}
.usb-instruction{font-size:16px;font-weight:600;margin:18px 0}
.usb-confirm{display:inline-flex;flex-direction:row;align-items:center;justify-content:flex-start;gap:10px;margin:0;font-size:13px;line-height:1.6;cursor:pointer;min-width:0}
.usb-confirm input{flex:0 0 16px;width:16px;height:16px;padding:0;margin:0;accent-color:#356a57}
.usb-confirm span{min-width:0}
.usb-actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.usb-footnote{margin:10px 0 0}
code{display:block;overflow-wrap:anywhere}
@media(max-width:760px){.usb-controls{flex-direction:column;align-items:stretch;gap:14px}.usb-confirm{align-items:flex-start}.usb-confirm input{margin-top:2px}.usb-controls>button{width:100%}}
</style>

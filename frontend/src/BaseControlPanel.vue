<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from 'vue'
import {api,type Item} from './platform-api'
const props=defineProps<{state:Item;embedded?:boolean}>()
const emit=defineEmits<{enabled:[value:boolean]}>()
const status=ref<Item>({enabled:false,config:{}}),busy=ref(false),error=ref(''),loaded=ref(false)
const names={forward:'前进',backward:'后退',turn_left:'原地左转',turn_right:'原地右转'}
const motions=Object.keys(names) as (keyof typeof names)[]
const path='leader/base-control'
let timer:ReturnType<typeof setInterval>|undefined,loading=false
async function refresh(){if(loading)return;loading=true;try{status.value=await api(path);emit('enabled',!!status.value.enabled);loaded.value=true}catch(e:any){error.value=e.message}finally{loading=false}}
function keyLabel(side:string,bit:number){const c=status.value.button_calibration?.[side];const dirs:Record<string,string>={up:'上',down:'下',left:'左',right:'右',center:'中'};const direction=c?Object.keys(c).find(k=>c[k]===bit):null;return `${side==='left'?'左':'右'}手柄 · ${direction?dirs[direction]:'键'+(bit+1)}`}
const hasBindings=computed(()=>motions.some(n=>status.value.config[n]))
const missingInput=computed(()=>[...new Set(motions.map(n=>status.value.config[n]?.side).filter(Boolean))].find(side=>!props.state.arms?.[side]?.connected||props.state.handheld?.[side]?.fresh!==true))
const enableReason=computed(()=>!loaded.value?'正在读取配置':!hasBindings.value?'请先在“按键映射配置”中绑定底盘运动键':missingInput.value?(missingInput.value==='left'?'左':'右')+'手柄反馈未就绪':status.value.blocked_reason||'')
async function toggle(event:Event){const el=event.target as HTMLInputElement,requested=el.checked;el.checked=!!status.value.enabled;busy.value=true;error.value='';try{status.value=await api(path+'/enable','POST',{enabled:requested});emit('enabled',!!status.value.enabled)}catch(e:any){error.value=e.message;await refresh()}finally{busy.value=false}}
onMounted(()=>{void refresh();timer=setInterval(refresh,500)})
onUnmounted(()=>{if(timer)clearInterval(timer)})
</script>
<template>
<section class="panel base-control" :class="{embedded}" aria-labelledby="base-control-title">
 <div class="section-title"><h3 id="base-control-title">底盘运动测试</h3><label class="check base-enable"><input type="checkbox" :checked="!!status.enabled&&status.mode!=='capture'" :disabled="busy||status.capture_active||(!status.enabled&&!!enableReason)" @change="toggle">启动底盘测试</label></div>
 <div class="mapping-summary"><span v-for="name in motions" :key="name"><strong>{{names[name]}}</strong><span>{{status.config[name]?keyLabel(status.config[name].side,status.config[name].bit):'未绑定'}}</span></span></div>
 <div class="test-status"><span :class="status.active?'live':'muted'">{{status.active?names[status.direction as keyof typeof names]+' · 持续发送中':status.capture_active?'采集会话中 · 运动按键由采集区开关控制':status.enabled?'已启用 · 长按映射键 0.3 秒持续发送，松键停止':enableReason||'未启动 · 勾选后使用已映射的手柄按键'}}</span><small v-if="loaded">{{status.config.linear_speed_m_s}} m/s · {{status.config.angular_speed_rad_s}} rad/s · {{status.config.publish_hz}} Hz</small></div>
 <p v-if="error||status.error" class="test-error" role="alert">{{error||status.error}}</p>
 <p v-if="status.stop_pending" class="test-error" role="alert">底盘停止待确认，恢复连接后仅补发零速，不恢复运动。</p>
</section>
</template>
<style scoped>
.base-control{margin:18px 0}.base-control.embedded{margin:12px 0 0;padding:18px 0 0;border:0;border-top:1px solid #e6ece1;border-radius:0;box-shadow:none;background:transparent}.section-title{gap:16px}.section-title h3{margin:0}.base-enable{display:flex;flex-direction:row;align-items:center;gap:8px;flex:none;white-space:nowrap}.base-enable input{width:auto;flex:none;margin:0}.mapping-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:18px 0}.mapping-summary>span{display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:12px}.mapping-summary strong{font-size:13px;color:#334b41}.mapping-summary>span>span{color:#7b8780}.test-status{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;font-size:12px;line-height:1.7}.test-status small{color:#7b8780}.test-error{color:#a4422d;font-size:12px;margin:10px 0 0}.live{color:#2f7055}@media(max-width:800px){.mapping-summary{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:480px){.section-title{align-items:flex-start;flex-direction:column}.mapping-summary{grid-template-columns:minmax(0,1fr)}}
</style>

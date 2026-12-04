<script setup lang="ts">
import {onMounted,onUnmounted,ref} from 'vue'
type Item=Record<string,any>
const devices=ref<Item[]>([]),target=ref(''),result=ref<Item|null>(null),error=ref(''),watching=ref(false),busy=ref(false)
let timer:ReturnType<typeof setInterval>|undefined
const deg=(v:any)=>typeof v==='number'?(v*180/Math.PI).toFixed(2)+'°':'—'
async function check(){if(busy.value||!target.value)return;busy.value=true;error.value='';try{const r=await fetch('/api/v1/leader/robot-link?target_device_id='+encodeURIComponent(target.value));const v=await r.json();if(!r.ok)throw Error(v.detail||'读取失败');result.value=v;if(v.device?.url)devices.value=devices.value.map(d=>d.device_id===v.device.device_id?{...d,url:v.device.url}:d)}catch(e:any){result.value=null;error.value=e.message}finally{busy.value=false}}
async function load(){try{const direct=await fetch('/api/v1/leader/wired-h1');if(direct.ok){const v=await direct.json();if(v.enabled){devices.value=[v];target.value=v.device_id;return}}const r=await fetch('/api/v1/devices');const v=await r.json();if(!r.ok)throw Error(v.detail||'设备读取失败');devices.value=v.filter((d:Item)=>d.role==='collector'&&d.paired);if(!target.value&&devices.value.length===1)target.value=devices.value[0].device_id}catch(e:any){error.value=e.message}}
async function start(){await load();if(!target.value)return;watching.value=true;await check();if(!timer)timer=setInterval(()=>{if(watching.value)check()},1000)}
function stop(){watching.value=false;if(timer)clearInterval(timer);timer=undefined}
function changed(){stop();result.value=null;error.value=''}
onMounted(load);onUnmounted(stop)
</script>
<template>
<section class="panel robot-link"><div class="section-title"><h3>遥操设备 ↔ 整机双臂</h3><span class="pill">只读联调 · 不运动</span></div>
<p>校验整机的 ROS 2 链路。示教输入就绪后，可同时对照整机实测关节角度。</p>
<div class="form-row"><label>目标整机<select v-model="target" :disabled="busy" @change="changed"><option value="">请选择已配对整机</option><option v-for="d in devices" :key="d.device_id" :value="d.device_id">{{d.name}} · {{d.url}}</option></select></label><button :disabled="busy||!target||watching" @click="start">开始只读联调</button><button v-if="watching" class="secondary" @click="stop">停止刷新</button><button v-else class="secondary" :disabled="busy" @click="load">刷新设备</button></div>
<p v-if="!devices.length" class="muted">请先在示教工作台底部的“整机设备配对与连接管理”中配对H1。</p><p v-if="error" class="error" role="alert">{{error}}</p>
<template v-if="result">
<p :class="result.ros_ready?'link-status':'error'" role="status">{{result.ros_ready?(result.direct_wired?'原厂有线 ROS 双臂反馈有效':'ROS 2 只读探针通过，目标和 ACK 话题已匹配'):result.ros_error||'ROS 2 链路尚未就绪'}}</p>
<p class="muted">{{watching?'实时对照':'最后一次对照'}} · {{result.network_verified?(result.direct_wired?'已收到原厂有线反馈':'真实输入跨机回显校验通过'):'示教输入尚未就绪'}}<template v-if="result.network_verified&&!result.direct_wired"> · 往返 {{result.round_trip_ms.toFixed(0)}} ms · 整机反馈{{result.feedback_ready?'新鲜':'异常'}}</template></p>
<p v-if="result.direct_wired" :class="result.wired_commands_ready?'link-status':'muted'">
  {{result.wired_commands_ready?'原厂位置通道可接管，等待手动开始':'原厂位置通道尚未就绪'}}
  <template v-if="result.wired_idle_publishers?.length"> · 空闲发布端 {{result.wired_idle_publishers.join('、')}}</template>
</p>
<p class="muted small">{{result.target_space==='vendor_joint'?'整机处于原厂 vendor_joint 直通模式：J1–J6 直接使用官方编码器原始角（1:1 同向），J7 按手持滚轮公式或保持模式映射。':'官方输入与整机逻辑角属于不同坐标。目标列只在主臂适配已应用且反馈有效时显示；差值仅供对照，不表示应立即移动。'}}</p>
<div class="arm-columns"><article v-for="side in ['left','right']" :key="side"><h4>{{side==='left'?'左臂':'右臂'}}</h4><table><thead><tr><th>关节</th><th>官方输入</th><th>{{result.target_space==='vendor_joint'?'原厂目标':'逻辑目标'}}</th><th>整机实测</th><th>差值</th></tr></thead><tbody><tr v-for="j in result.rows.filter((j:Item)=>j.name.startsWith(side+'_'))" :key="j.name"><td>J{{j.name.at(-1)}}</td><td>{{deg(j.source_raw_rad)}}</td><td>{{j.held?'保持整机位置':deg(j.target_rad)}}</td><td>{{deg(j.robot_rad)}}</td><td>{{deg(j.difference_rad)}}</td></tr></tbody></table></article></div>
<details open><summary>跟随准备状态（当前不执行）</summary><ul><li v-for="reason in result.blockers" :key="reason">{{reason}}</li></ul><p class="muted small">整机标定 {{result.contract.calibration_sha256.slice(0,12)}} · 连续接口 {{!result.network_verified?'未检查':result.stream_ready?'已安装':'待安装'}} · 已加载标定 {{!result.network_verified?'未检查':result.loaded_calibration_matches?'匹配':'待核验'}}</p></details>
</template>
</section>
</template>
<style scoped>.arm-columns{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.arm-columns article{overflow:auto}.robot-link{margin-top:20px}.robot-link select{max-width:100%}.link-status{color:#357252}.robot-link details{margin-top:16px}.robot-link li{margin:8px 0}@media(max-width:1100px){.arm-columns{grid-template-columns:1fr}}</style>

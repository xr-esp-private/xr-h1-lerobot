<script setup lang="ts">
import {computed,onUnmounted,ref,watch} from 'vue'
import Modal from './Modal.vue'
import GripperCalibration from './GripperCalibration.vue'
import HandheldButtonCalibration from './HandheldButtonCalibration.vue'
import {jointDisplay,directionMessage} from './joint-display'
import {api,type Item} from './platform-api'
const props=defineProps<{state:Item,calibration:Item}>()
const emit=defineEmits<{changed:[]}>()
const allNames=Array.from({length:14},(_,i)=>`${i<7?'left':'right'}_joint_${i%7+1}`)
const names=computed<string[]>(()=>live.value.controlled_joint_names||allNames)
const retesting=ref(false),onlyGripper=ref(false),gripperPending=ref(false),gripperReady=ref(false),calOpened=ref(false)
const opened=ref(false),step=ref(1),busy=ref(false),error=ref(''),notice=ref(''),zeroConfirm=ref(false)
const live=ref<Item>(props.state),cal=ref<Item>(props.calibration),result=ref<Item>({state:'IDLE'}),axis=ref(0),resetConfirm=ref(false)
let timer:ReturnType<typeof setInterval>|undefined;const checking=ref(false)
watch(()=>props.state,v=>live.value=v)
watch(()=>props.calibration,v=>cal.value=v)
const name=computed(()=>names.value[axis.value])
const label=(n:string)=>`${n.startsWith('left')?'左臂':'右臂'} J${n.at(-1)}`
const semantic=computed(()=>jointDisplay(Number(name.value.at(-1)),cal.value.joint_semantics?.[String(Number(name.value.at(-1)))]||{}))
const isHandheld=computed(()=>live.value.source_layout==='vendor-handheld-v1'&&name.value.endsWith('_7'))
const observing=computed(()=>result.value.state==='OBSERVING')
const targetDelta=computed(()=>{const j=live.value.joints?.find((j:Item)=>j.name===name.value);return observing.value&&j?.raw_valid&&typeof result.value.baseline_raw_rad==='number'?(j.raw_rad-result.value.baseline_raw_rad)*180/Math.PI:result.value.delta_deg})
const matchingDevice=(n:string)=>cal.value.draft?.devices?.[n.split('_')[0]]===live.value.arms?.[n.split('_')[0]]?.device_id&&!!live.value.arms?.[n.split('_')[0]]?.device_id
const hasZero=(n:string)=>Number.isFinite(cal.value.draft?.joints?.[n]?.zero)&&matchingDevice(n)&&cal.value.draft?.source_layout===live.value.source_layout
function hasDirection(n:string){const j=cal.value.draft?.joints?.[n],e=j?.direction_evidence;return [-1,1].includes(j?.verified_direction)&&e?.physical_motion_confirmed===true&&e?.name===n&&e?.direction===j.verified_direction&&e?.source_layout===live.value.source_layout&&matchingDevice(n)&&e?.device_ids?.[n.split('_')[0]]===live.value.arms?.[n.split('_')[0]]?.device_id}
const zeroCount=computed(()=>names.value.filter(hasZero).length),directionCount=computed(()=>names.value.filter(hasDirection).length)
const ready=computed(()=>live.value.alignment_readiness?.[name.value]||{ready:false,reason:'等待新鲜反馈'})
const stable=computed(()=>(live.value.control_raw_ready??live.value.raw_ready)&&names.value.every(n=>live.value.joints?.find((j:Item)=>j.name===n)?.capture_ready))
const draftMismatch=computed(()=>!!cal.value.draft?.source_layout&&cal.value.draft.source_layout!==live.value.source_layout||names.value.some(n=>cal.value.draft?.devices?.[n.split('_')[0]]&&live.value.arms?.[n.split('_')[0]]?.device_id&&cal.value.draft.devices[n.split('_')[0]]!==live.value.arms[n.split('_')[0]].device_id))
const active=computed(()=>props.calibration.active)
const homeActive=computed(()=>props.state.homing&&!['IDLE','SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(props.state.homing.state))
async function reload(){const [c,s]=await Promise.all([api('leader/calibration'),api('leader/state')]);cal.value=c;live.value=s}
async function work(fn:()=>Promise<void>){if(busy.value||checking.value)return;busy.value=true;error.value='';notice.value='';try{await fn()}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function show(){onlyGripper.value=false;gripperPending.value=false;opened.value=true;step.value=1;zeroConfirm.value=false;resetConfirm.value=false;await work(async()=>{await reload();result.value=await api('leader/alignment');if(['OBSERVING','PASSED'].includes(result.value.state)){axis.value=Math.max(0,names.value.indexOf(result.value.name));retesting.value=hasDirection(result.value.name);step.value=2}});if(!timer)timer=setInterval(check,700)}
async function close(){if(busy.value||checking.value||gripperPending.value)return;await work(async()=>{if(['OBSERVING','PASSED'].includes(result.value.state))result.value=await api('leader/alignment/cancel','POST',{});opened.value=false;if(timer)clearInterval(timer);timer=undefined})}
async function showGripper(){await show();if(['OBSERVING','PASSED'].includes(result.value.state)){notice.value='请先完成或取消正在进行的方向识别';return}onlyGripper.value=true;step.value=3}
async function captureZero(){await work(async()=>{if(['OBSERVING','PASSED'].includes(result.value.state))result.value=await api('leader/alignment/cancel','POST',{});await api('leader/calibration/capture','POST',{joint_names:names.value,point:'zero'});await reload();emit('changed');zeroConfirm.value=false;step.value=2;axis.value=Math.max(0,names.value.findIndex(n=>!hasDirection(n)));notice.value=`双臂${names.value.length}个零位已记录。接下来只需按提示轻拖，不用手填方向。`})}
async function startCurrent(){retesting.value=hasDirection(name.value);result.value=await api('leader/alignment/start','POST',{joint_name:name.value,confirm:true})}
async function start(){await work(startCurrent)}
async function check(){if(!opened.value||busy.value||checking.value||!observing.value)return;checking.value=true;try{result.value=await api('leader/alignment/check','POST',{});error.value=''}catch(e:any){error.value=e.message}finally{checking.value=false}}
async function saveNext(){await work(async()=>{const savedName=name.value,stay=retesting.value;await api('leader/alignment/save','POST',{confirm:true});await reload();emit('changed');result.value={state:'IDLE'};if(stay){notice.value=label(savedName)+'方向已更新，保留在当前轴。可手动选择其他轴，或进入保存适配。';return}const next=names.value.findIndex(n=>!hasDirection(n));if(next<0){step.value=3;return}axis.value=next;if(ready.value.ready)await startCurrent();else notice.value='上一轴方向已保存；保持静止后开始下一轴。'})}
async function cancel(){await work(async()=>{result.value=await api('leader/alignment/cancel','POST',{})})}
async function choose(i:number){if(observing.value||result.value.state==='PASSED'||busy.value||checking.value)return;axis.value=i;result.value={state:'IDLE'};error.value=''}
async function reset(){await work(async()=>{await api('leader/calibration/reset','POST',{confirm:true});await reload();emit('changed');resetConfirm.value=false;notice.value='已新建草稿。已有应用版本保留。'})}
async function apply(){await work(async()=>{await api('leader/calibration/apply','POST',{confirm:true,method:'zero_direction',zero_pose_confirmed:true,ratio_confirmed:true});await reload();emit('changed');step.value=5})}
onUnmounted(()=>{if(timer)clearInterval(timer)})
</script>
<template>
<section class="panel setup-entry"><div class="section-title"><h3>首次对接与完整标定</h3><span class="pill">只记录输入 · 整机不运动</span></div>
<p><strong>整机已有标定继续使用。</strong>首次使用依次完成零位、关节方向和夹爪张合标定，已有标定可继续使用。</p>
<p>{{active?'已有示教适配版本；更换设备或需要维护时可重新核对。':'下一步：双臂连接后，打开向导，按提示完成一次对应。'}} 零位 {{zeroCount}}/{{names.length}} · 方向 {{directionCount}}/{{names.length}}</p>
<div class="setup-actions"><button :disabled="!!state.recording||!!state.following||homeActive" @click="show">{{active?'查看 / 重新完整标定':'开始首次对接与标定'}}</button><button v-if="state.source_layout==='vendor-handheld-v1'" class="secondary" :disabled="!!state.recording||!!state.following||homeActive" @click="showGripper">仅重测夹爪张合</button><button v-if="state.source_layout==='vendor-handheld-v1'" class="secondary" :disabled="!!state.recording||!!state.following||homeActive" @click="calOpened=true">手柄按键标定</button></div>
<Modal v-if="opened" :title="onlyGripper?'夹爪张合标定':'示教臂首次对接向导'" :busy="busy||checking||gripperPending" @close="close">
<p class="setup-scope">本向导只保存示教端适配。不会修改整机标定、让整机回零或启动跟随。</p>
<ol v-if="!onlyGripper" class="setup-steps"><li :class="{current:step===1}">① 摆好并记录零位</li><li :class="{current:step===2}">② 轻拖，自动识别方向</li><li :class="{current:step===3}">③ 夹爪张合</li><li :class="{current:step>=4}">④ 保存适配</li></ol>
<p v-if="error" class="banner error" role="alert">{{error}}</p><p v-if="notice" class="banner success" role="status">{{notice}}</p>
<template v-if="step===1">
<h3>先摆示教臂，整机保持当前状态</h3>
<p>把左右示教臂摆到<strong>整机原标定采用的零姿态</strong>。本次只记录示教臂读数，不要求你重新标定整机。</p>
<p v-if="state.source_layout==='vendor-handheld-v1'">J1–J6 对应六个转动关节。{{names.length===12?'J7滚轮已不参与映射，无需回中或标定。':'J7对应手持滚轮，请放在约定的参考中位。'}}</p>
<details><summary>各关节零位名称</summary><ul><li v-for="(s,i) in cal.joint_semantics" :key="i">J{{i}} {{jointDisplay(Number(i),s).name}}：{{s.zero_label}}</li></ul><p>仅凭静止编码器读数无法知道实物是否摆正。若不清楚整机原零姿态，先核对原标定姿态，不要把任意姿态当零位。</p></details>
<p :class="stable?'':'muted'">{{stable?'参与映射的关节反馈新鲜且已稳定，可以记录。':'请连接两侧示教设备，并保持静止至少一秒。'}}</p>
<template v-if="draftMismatch"><p class="error">当前草稿绑定了其他设备或采集布局。新建草稿会清除未应用记录，已应用版本保留。</p><button class="secondary" :disabled="busy" @click="resetConfirm?reset():resetConfirm=true">{{resetConfirm?'确认新建本次适配草稿':'新建本次适配草稿'}}</button></template>
<div v-else class="setup-actions"><template v-if="zeroConfirm"><strong>确认两侧均已摆到对应零姿态？</strong><button :disabled="busy||!stable" @click="captureZero">确认记录双臂全部零位</button><button class="secondary" @click="zeroConfirm=false">取消</button></template><button v-else :disabled="busy||!stable" @click="zeroConfirm=true">一次记录双臂零位</button><button v-if="zeroCount===names.length&&!zeroConfirm" class="secondary" @click="step=2">使用已记录零位，继续</button></div>
</template>
<template v-if="step===2">
<div class="setup-progress">方向 {{directionCount}} / {{names.length}} 已保存 · 每个轴首次核对一次</div>
<div class="setup-axis-list"><button v-for="(n,i) in names" :key="n" class="secondary" :class="{selected:i===axis,done:hasDirection(n)}" :disabled="busy||checking||observing||result.state==='PASSED'" @click="choose(i)">{{label(n)}} {{hasDirection(n)?'✓':''}}</button></div>
<article class="setup-task"><span>当前只操作</span><h3>{{label(name)}} · {{isHandheld?'手持滚轮 → 整机腕部内外旋':semantic.name}}</h3>
<p class="setup-instruction">{{isHandheld?'向你希望代表整机腕部“外旋”的一侧拨动滚轮':'朝“'+(semantic.endpoint_b?.label||'提示正向')+'”方向轻拖'}} 5–20°，保持在抬起/拨动后的位置约0.6秒，不要放回等待。</p>
<p>{{isHandheld?'滚轮是第7轴操控输入。这一步定义哪一侧对应外旋，不需要寻找或拖动第7个电机。':semantic.note}}</p><p class="muted small">先点击“开始自动识别”，看到“起点已记录”后再动。只检查当前目标轴，其他轴无需保持不动。</p>
<p v-if="observing" role="status">{{directionMessage(result.message,Number(name.at(-1)))}} · 目标轴变化 {{targetDelta?.toFixed(1)??'0.0'}}°</p>
<template v-else-if="result.state==='PASSED'"><p class="banner success" role="status">自动识别成功：{{result.direction===1?'读数增加':'读数减少'}}对应提示正向。现在可以放回，然后确认保存。</p><button :disabled="busy||checking" @click="saveNext">{{retesting?'保存本轴重测结果，留在当前轴':'实际动作符合提示，保存并继续'}}</button><button class="secondary" :disabled="busy||checking" @click="cancel">方向操作不符，重新检测</button></template>
<template v-else><p v-if="result.message" role="status">{{directionMessage(result.message,Number(name.at(-1)))}}</p><button :disabled="busy||checking||!ready.ready" @click="start">{{hasDirection(name)?'重新识别本轴':'开始自动识别'}}</button><p v-if="!ready.ready" class="muted" role="status">{{ready.reason}}</p></template>
<button v-if="observing" class="secondary" :disabled="busy||checking" @click="cancel">取消本轴识别</button>
</article>
<div class="setup-actions"><button class="secondary" :disabled="busy||checking||observing||result.state==='PASSED'" @click="step=1">返回零位步骤</button><button v-if="directionCount===names.length" :disabled="busy||checking||observing||result.state==='PASSED'" @click="step=3">方向已齐全，继续夹爪标定</button></div>
</template>
<template v-if="step===3"><h3>核对夹爪张开与闭合</h3><p>分别松开、按住左右扳机采集两端，核对开度预览后保存。某侧硬件暂不可用，可保持该侧停用后继续。</p><GripperCalibration v-if="live.source_layout==='vendor-handheld-v1'" :state="live" @pending="gripperPending=$event" @ready="gripperReady=$event"/><p v-else class="muted">当前设备没有手持扳机输入，可继续保存关节适配。</p><p v-if="gripperPending" class="muted" role="status">请先保存或放弃夹爪未保存修改，再继续。</p><div class="setup-actions"><button v-if="!onlyGripper" :disabled="busy||gripperPending||(live.source_layout==='vendor-handheld-v1'&&!gripperReady)" @click="step=4">夹爪已核对，继续保存适配</button><button v-else :disabled="busy||gripperPending||!gripperReady" @click="close">完成夹爪标定</button><button v-if="!onlyGripper" class="secondary" :disabled="busy||gripperPending" @click="step=2">返回关节方向</button></div></template>
<template v-if="step===4"><h3>保存一次，以后重复使用</h3><p>零位 {{zeroCount}}/{{names.length}} · 方向 {{directionCount}}/{{names.length}}。夹爪张合已核对，启用状态以该侧已保存配置为准。当前采用相同逻辑零姿态和 1:1 关节角比例。</p><p>保存后可在只读联调中查看“逻辑目标”与“整机实测”的差值；这里不会启动真实跟随。</p><button :disabled="busy||zeroCount!==names.length||directionCount!==names.length" @click="apply">确认同零姿态及 1:1 比例，保存示教适配</button><button class="secondary" :disabled="busy" @click="step=3">返回夹爪核对</button></template>
<template v-if="step===5"><h3>示教适配已保存</h3><p>关闭向导，在“诊断”中查看角度对照，或回到示教工作台检查连接。整机标定保持原样，真实跟随需要单独验证和启动。</p></template>
<template #footer><button class="secondary" :disabled="busy||checking||gripperPending" @click="close">{{observing?'取消检测并关闭':'关闭向导'}}</button></template>
</Modal>
</section>
<HandheldButtonCalibration v-if="calOpened" :state="state" @saved="calOpened=false" @close="calOpened=false"/>
</template>
<style scoped>
.setup-entry{border:2px solid #8ea88a;margin:20px 0}.setup-actions{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin:16px 0}.setup-scope{background:#eff4e9;padding:12px;border-radius:8px}.setup-steps{display:flex;gap:12px;list-style:none;padding:0}.setup-steps li{flex:1;padding:12px;background:#f3f4ee;border-radius:8px}.setup-steps .current{background:#dce9d7;font-weight:600}.setup-axis-list{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:8px;margin:16px 0}.setup-axis-list button{padding:10px 4px}.setup-axis-list .selected{outline:2px solid #357252}.setup-axis-list .done{background:#e1ecdb}.setup-task{padding:20px;border:1px solid #c4d2bf;border-radius:12px}.setup-task h3{font-size:24px}.setup-task button{margin:8px 8px 0 0}.setup-instruction{font-size:20px;line-height:1.6}.setup-progress{font-weight:600;margin:14px 0}.gripper-cal{margin:16px 0;padding:16px;border:2px solid #8ea88a;border-radius:12px;background:#f7faf4}.gripper-cal .section-title{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}.gripper-row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:10px 0}.gripper-row .inline-check{display:flex;align-items:center;gap:6px}.gripper-row .inline-check input{width:auto}.gripper-row small{display:block}@media(max-width:700px){.setup-axis-list{grid-template-columns:repeat(4,minmax(0,1fr))}.setup-steps{flex-direction:column}}
</style>

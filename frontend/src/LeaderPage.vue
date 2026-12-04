<script setup lang="ts">
import {computed,nextTick,onMounted,onUnmounted,ref} from 'vue'
import Modal from './Modal.vue'
import {jointDisplay} from './joint-display'
import LeaderMappingMode from './LeaderMappingMode.vue'
import LeaderFollowPanel from './LeaderFollowPanel.vue'
import LeaderHomePanel from './LeaderHomePanel.vue'
import RobotLinkPanel from './RobotLinkPanel.vue'
import HandheldCapturePanel from './HandheldCapturePanel.vue'
import HandheldButtonCalibration from './HandheldButtonCalibration.vue'
import GripperCalibration from './GripperCalibration.vue'
import LeaderSetupWizard from './LeaderSetupWizard.vue'
import AlignmentPanel from './AlignmentPanel.vue'
import {key} from './platform-api'
type Item=Record<string,any>
defineEmits<{data:[device:string]}>()
const props=defineProps<{role:string,view:'workspace'|'devices'|'diagnostics',wiredOnly?:boolean}>()
const wiredLink = ref<Item|null>(null)
const wiredPeers = computed(() => wiredLink.value?.enabled ? [wiredLink.value] : [])
const wiredCaptureLocked = ref(false), showButtonCalibration = ref(false), showGripperCalibration = ref(false)
const state=ref<Item>({joints:[],arms:{}}), inventory=ref<Item>({devices:[],config:{}}), calibration=ref<Item>({draft:{joints:{}},history:[],semantics:{}})
const mapping=ref<Item>({joints:[]}), error=ref(''), notice=ref(''), busy=ref(false), streamStatus=ref('连接中')
const selected=ref<Record<string,string>>({left:'',right:''}), baud=ref<Record<string,number>>({left:921600,right:921600})
const sides=['left','right'], names=Array.from({length:14},(_,i)=>`${i<7?'left':'right'}_joint_${i%7+1}`)
const title=(s:string)=>s==='left'?'左臂':'右臂'
const deg=(v:any)=>typeof v==='number'?(v*180/Math.PI).toFixed(2)+'°':'—'
const hz=(v:any)=>typeof v==='number'?v.toFixed(1)+' Hz':'—'
const deviceLocked=computed(()=>!!state.value.following||!!state.value.recording||state.value.homing&&!['IDLE','SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(state.value.homing.state))
const validAxes=computed(()=>state.value.joints.filter((j:Item)=>j.raw_valid).length)
const popup=ref(''),calSide=ref('left'),preview=ref<Item>({})
let events:EventSource|null=null;let timer:ReturnType<typeof setInterval>
async function api(path:string,method='GET',body?:any){const response=await fetch('/api/v1/leader/'+path,{method,headers:{'Content-Type':'application/json',...(method==='POST'?{'X-Idempotency-Key':key()}: {})},body:body===undefined?undefined:JSON.stringify(body)});const value=await response.json();if(!response.ok)throw Error(typeof value.detail==='string'?value.detail:JSON.stringify(value.detail));return value}
async function refresh() {
  const details = props.wiredOnly
    ? api('wired-h1').catch((err: Error) => { wiredLink.value = null; throw err })
    : api('calibration')
  const [devices, currentState, configuration] = await Promise.all([api('devices'), api('state'), details])
  inventory.value = devices
  state.value = currentState
  if (props.wiredOnly) wiredLink.value = configuration
  else calibration.value = configuration
}
async function action(fn:()=>Promise<any>,message='操作已完成'){busy.value=true;error.value='';notice.value='';try{await fn();await refresh();notice.value=message}catch(e:any){error.value=e.message}finally{busy.value=false}}
function connect(side:string){return action(async()=>{if(state.value.arms[side])await api('disconnect','POST',{side});state.value=await api('connect','POST',{side,device_id:selected.value[side],baudrate:baud.value[side],protocol_confirmed:true,passive_only:false,query_only:true})},'连接已提交；请确认关节反馈是否就绪')}

const calMethod=ref('zero_direction'),calTesting=ref(false)
const calIndex=ref(1), pendingCapture=ref<{point:string,names:string[]}|null>(null)
const captureResult=ref<{point:string,names:string[],message:string,error:boolean}|null>(null)
const jointRows=(side:string)=>state.value.joints.filter((j:Item)=>j.name.startsWith(side+'_'))
const requiredNames=computed<string[]>(()=>state.value.controlled_joint_names||names)
const armCompleted=(side:string)=>requiredNames.value.filter(n=>n.startsWith(side+'_')).reduce((total,n)=>total+(calibration.value.candidates?.[n]?.completed||0),0)
const selectedName=computed(()=>`${calSide.value}_joint_${calIndex.value}`)
const selectedCheck=computed(()=>state.value.alignment_readiness?.[selectedName.value]||{ready:false,reason:'等待状态更新',missing_names:[]})
const selectedJoint=computed(()=>state.value.joints.find((j:Item)=>j.name===selectedName.value)||{})
const selectedStored=computed(()=>calibration.value.draft.joints[selectedName.value]||{})
const selectedCandidate=computed(()=>calibration.value.candidates?.[selectedName.value]||{})
const selectedSemantic=computed(()=>{const semantic=jointDisplay(calIndex.value,calibration.value.joint_semantics?.[calIndex.value]||{});return state.value.source_layout==='vendor-handheld-v1'&&calIndex.value===7?{...semantic,name:'手持滚轮 → 整机 J7',note:'通过手持模块滚轮输入第7轴；按整机腕部内外旋定义核对方向，不存在需要拖动的第7个达妙电机。'}:semantic})
const allCandidatesReady=computed(()=>requiredNames.value.every(n=>calibration.value.candidates?.[n]?.ready))
const simpleReady=computed(()=>requiredNames.value.every(n=>{const j=calibration.value.draft.joints[n];return typeof j?.zero==='number'&&[-1,1].includes(j?.verified_direction)}))
const armZeroCount=(side:string)=>requiredNames.value.filter(n=>n.startsWith(side+'_')&&typeof calibration.value.draft.joints[n]?.zero==='number').length
const armDirectionCount=(side:string)=>requiredNames.value.filter(n=>n.startsWith(side+'_')&&[-1,1].includes(calibration.value.draft.joints[n]?.verified_direction)).length
const zeroCount=computed(()=>requiredNames.value.filter(n=>typeof calibration.value.draft.joints[n]?.zero==='number').length)
const directionCount=computed(()=>requiredNames.value.filter(n=>[-1,1].includes(calibration.value.draft.joints[n]?.verified_direction)).length)

async function requestCapture(point:string,joint?:string){captureResult.value=null;pendingCapture.value={point,names:joint?[joint]:requiredNames.value.filter(n=>n.startsWith(calSide.value+'_'))};await nextTick();document.querySelector<HTMLButtonElement>('[data-capture-confirm]')?.focus()}
async function confirmCapture(){const request=pendingCapture.value;if(!request)return;await action(async()=>{await api('calibration/capture','POST',{joint_names:request.names,point:request.point});pendingCapture.value=null;captureResult.value={...request,message:'已保存为标定草稿',error:false}},'当前反馈已保存为标定草稿');if(error.value)captureResult.value={...request,message:error.value,error:true}}
const pendingPoint=(point:string)=>pendingCapture.value?.names.length===1&&pendingCapture.value.names[0]===selectedName.value&&pendingCapture.value.point===point
const pendingArm=computed(()=>pendingCapture.value?.names.length===(requiredNames.value.length/2))
const resultPoint=(point:string)=>captureResult.value?.names.length===1&&captureResult.value.names[0]===selectedName.value&&captureResult.value.point===point
const resultArm=computed(()=>captureResult.value?.names.length===(requiredNames.value.length/2)&&captureResult.value.names[0]?.startsWith(calSide.value+'_'))

const pointLabel=(point:string)=>point==='zero'?(selectedSemantic.value.zero_label||'零位'):selectedSemantic.value[point==='a'?'endpoint_a':'endpoint_b']?.label||point

async function open(kind:string){pendingCapture.value=null;captureResult.value=null;error.value='';try{if(kind==='mapping')mapping.value=await api('mapping');if(kind==='preview')preview.value=await api('mapping/preview');popup.value=kind}catch(e:any){error.value=e.message}}
function close(){if(busy.value)return;popup.value='';pendingCapture.value=null}
onMounted(async()=>{if(props.role!=='trainer')return;await action(async()=>{await refresh();for(const s of sides){const c=inventory.value.config[s];if(c){selected.value[s]=c.device_id;baud.value[s]=c.baudrate}}},'');events=new EventSource('/api/v1/leader/events');events.addEventListener('state',(e:any)=>{state.value=JSON.parse(e.data);streamStatus.value='实时连接'});events.onerror=()=>streamStatus.value='连接中断，正在重连';timer=setInterval(()=>{refresh().catch(e=>error.value=e.message)},3000)})
onUnmounted(()=>{events?.close();clearInterval(timer)})
</script>
<template>
  <section v-if="role!=='trainer'" class="panel"><h3>示教臂连接在 PC</h3><p>请打开 PC 的具身智能页面使用示教接口。此设备是 H1 采集端。</p></section>
  <template v-else>
    <div class="leader-status-strip"><span v-for="side in sides" :key="side"><i class="dot"></i>{{title(side)}} {{state.arms[side]?.connected?'已连接':'未连接'}}</span><span>示教适配 {{state.source_layout==='vendor-handheld-v1'?'原厂原始角':state.calibration_ready?'已应用':'待核对'}}</span><span>输入反馈 {{state.control_raw_ready?'就绪':'未就绪'}}</span><span>J7 {{state.held_joint_names?.length?'保持起始角度':'滚轮映射'}}</span></div>
    <div v-show="view==='workspace'">
      <div v-if="error" class="banner error" role="alert">{{error}}</div><div v-if="notice" class="banner success" role="status">{{notice}}</div>
      <p class="muted small">{{wiredOnly?'按实体左右臂选择串口，优先使用原厂左右串口绑定。':'按实体左臂、右臂选择串口，可用实时读数核对。更换 USB 插口后，重新选择对应串口即可使用原标定。'}}</p>
      <div class="device-grid leader-devices">
        <section v-for="s in sides" :key="s" class="panel connection-card">
          <div class="section-title"><h3>{{title(s)}}示教臂</h3><span class="pill">{{state.arms[s]?.connected?'串口已连接':'等待连接'}}</span></div>
          <label v-if="!state.arms[s]?.connected">USB串口<select v-model="selected[s]" :disabled="busy||deviceLocked"><option value="">请选择设备</option><option v-for="d in inventory.devices" :key="d.id" :value="d.id">{{d.preferred_side ? d.path : d.node + ' · ' + d.id}}</option><option v-if="selected[s]&&!inventory.devices.some((d:Item)=>d.id===selected[s])" :value="selected[s]">{{selected[s]}}（未挂载）</option></select></label>
          <p v-else class="muted small">{{jointRows(s).filter((j:Item)=>j.feedback_fresh).length}} / 7 轴有反馈 · 连接只查询，不自动使能或卸力。</p>
          <div class="leader-actions"><button v-if="!state.arms[s]?.connected" :disabled="busy||!selected[s]||deviceLocked" @click="connect(s)">连接{{title(s)}}示教臂</button><button v-else class="secondary" :disabled="busy||deviceLocked" @click="action(()=>api('disconnect','POST',{side:s}),'已断开')">断开{{title(s)}}</button></div>
          <p v-if="state.arms[s]?.error" class="error" role="alert">{{state.arms[s].error}}</p>
          <details><summary>串口参数与卸力</summary><label>串口波特率<select v-model.number="baud[s]" :disabled="!!state.arms[s]||busy||deviceLocked"><option :value="921600">921600</option><option :value="460800">460800</option><option :value="115200">115200</option></select></label><button class="secondary" :disabled="busy||deviceLocked||state.arms[s]?.passive_only||!state.arms[s]?.confirmed||!state.arms[s]?.connected" @click="action(()=>api('release','POST',{side:s,confirm:true}),'失能请求已发送，以每轴状态反馈为准')">{{title(s)}}卸力</button></details>
        </section>
      </div>
      <section v-if="wiredOnly" class="panel calibration-board">
        <h3>手柄标定</h3>
        <div class="calibration-row">
          <div><strong>按键</strong><p>录制、急停、保存这些开关。按示意图逐个按下。</p></div>
          <button type="button" class="secondary" :disabled="wiredCaptureLocked||busy" @click="showButtonCalibration=true">按键标定</button>
        </div>
        <div class="calibration-row">
          <div><strong>夹爪张合</strong><p>松开和按到底各采一次。只记录读数，不带动爪子。</p></div>
          <button type="button" class="secondary" :disabled="wiredCaptureLocked||busy" @click="showGripperCalibration=true">张合标定</button>
        </div>
        <HandheldButtonCalibration v-if="showButtonCalibration&&view==='workspace'" :state="state" @saved="showButtonCalibration=false" @close="showButtonCalibration=false"/>
        <Modal v-if="showGripperCalibration&&view==='workspace'" title="夹爪张合标定" @close="showGripperCalibration=false"><GripperCalibration :state="state"/></Modal>
      </section>
      <LeaderSetupWizard v-else :state="state" :calibration="calibration" @changed="refresh"/>
    </div>
    <HandheldCapturePanel v-if="wiredOnly" v-show="view==='workspace'" :state="state" :peers="wiredPeers" wired-only @enabled="wiredCaptureLocked=$event" @data="$emit('data',$event)"/>
    <LeaderFollowPanel v-else v-show="view==='workspace'" :state="state" @data="$emit('data',$event)"/>
    <details v-if="!wiredOnly" v-show="view==='workspace'" class="panel"><summary>示教臂回零与高级维护</summary><LeaderMappingMode :state="state" @changed="refresh"/><LeaderHomePanel :state="state" @changed="refresh"/></details>
    <div v-show="view==='diagnostics'"><RobotLinkPanel v-if="!wiredOnly"/><section class="panel"><div class="section-title"><h3>示教输入诊断</h3><span>{{streamStatus}} · {{validAxes}} / 14 维有效采集输入</span></div>
      <p class="muted small">当前显示官方采集输入（vendor_input），不是 H1 实测位置，也不是已对齐的 H1 逻辑目标。参与映射的输入齐全即可录制；关闭J7后保留有反馈的ADC/JOY，缺失输入记录为空，整帧跨度 {{state.frame_span_s==null?'—':(state.frame_span_s*1000).toFixed(1)+' ms'}}。</p>
      <details class="coordinate-note"><summary>J7 角度是怎么来的？</summary><p>原厂 vendor_joint 直通下对齐实装 arm_record_node：J7（弧度）= (clamp(ADC1, 0, 4095) − 2047.5) / 2047.5 × 2.87（量程 ±2.87 rad，中点 2047.5 为 0°）。<template v-if="!wiredOnly">旧逻辑标定使用 (clamp(ADC1, 0, 4000) − 2000) × 0.001。</template></p><p>手持模块滚轮角用于控制整机 J7，整机的实测角由腕部编码器提供。<template v-if="!wiredOnly">可在映射设置中让 J7 保持会话开始时的位置。</template></p></details>
      <div class="arm-readout-grid">
        <article v-for="s in sides" :key="s" class="arm-readout"><div class="section-title"><h3>{{title(s)}}实时读数</h3><span>{{jointRows(s).filter((j:Item)=>j.feedback_fresh).length}} / 7 轴反馈</span></div>
          <div class="leader-table"><table><thead><tr><th>关节</th><th>官方输入角度 / 来源</th><th>速度 rad/s</th><th>频率 / 年龄</th><th>状态</th></tr></thead><tbody>
            <tr v-for="j in jointRows(s)" :key="j.name"><td>J{{j.name.at(-1)}}</td><td>{{deg(j.raw_rad)}}<small class="metric-age">{{j.source_kind==='handheld_adc'?'手持 ADC':'电机反馈'}}</small></td><td>{{j.velocity_rad_s?.toFixed(3)??'—'}}</td><td>{{hz(j.feedback_hz)}}<small class="metric-age">{{j.feedback_age_s==null?'—':(j.feedback_age_s*1000).toFixed(0)+' ms'}}</small></td><td>{{j.feedback_age_s==null||j.feedback_age_s>.2?'未知 / 陈旧':j.source_kind==='handheld_adc'?'手持输入有效':j.status===0?'已卸力':j.status===1?'仍使能':'状态码 '+j.status}}</td></tr>
          </tbody></table></div>
          <div v-if="state.source_layout==='vendor-handheld-v1'" class="handheld-input"><strong>官方手持末端输入</strong><p v-if="!state.handheld?.[s]?.fresh" class="muted">等待手持模块反馈；J7不从达妙电机读取。</p><template v-else><p>J7 ADC1 输入：{{state.handheld[s].adc1_raw}} → J7 {{deg(state.handheld[s].j7_input_rad)}}</p><p>JOY 原始输入：<strong>{{state.handheld[s].joy_raw}}</strong>（已收到） · 按键 {{state.handheld[s].buttons.map((v:boolean,i:number)=>v?i+1:null).filter(Boolean).join('、')||'无'}}</p><p v-if="state.handheld[s].window_samples>=10" class="muted small">最近 {{state.handheld[s].window_duration_s?.toFixed(1)}} 秒 JOY 范围 {{state.handheld[s].joy_min}}–{{state.handheld[s].joy_max}}：{{state.handheld[s].joy_changed?'检测到变化':'暂未观察到变化'}}。</p><p v-if="state.handheld[s].joy_changed===false" class="muted small">未操作时不变正常；若捏合扳机仍不变，再检查手持设备校准或传感通道，不能把 0 当作断线。</p><p class="muted small">输入年龄 {{(state.handheld[s].feedback_age_s*1000).toFixed(0)}} ms · 此处显示手柄原始输入。</p></template></div>

        </article>
      </div>
    </section>
    </div>
    <details v-if="!wiredOnly" v-show="view==='workspace'" class="panel advanced-tools"><summary>高级标定维护与版本历史</summary>
      <p>主臂输入沿用官方坐标。现有H1 Driver1还会按它自己的标定转换电机角度；完成一次设备坐标适配后，才能下发逻辑目标，不能直接把上面的输入角当作整机已对齐角度。</p>
      <div class="leader-actions"><button class="secondary" :disabled="busy" @click="open('calibration')">高级坐标对齐 · 零位 {{zeroCount}}/{{requiredNames.length}} · 方向 {{directionCount}}/{{requiredNames.length}}</button><button class="secondary" :disabled="busy" @click="open('history')">对齐历史</button><button class="secondary" :disabled="busy" @click="open('mapping')">关节映射</button><button :disabled="busy||!state.valid" @click="open('preview')">H1逻辑目标预览</button></div>
      <p class="muted small">{{state.valid?'H1逻辑目标可预览':'H1逻辑坐标尚未对齐；这不影响官方输入录制'}}。这里仅用于首次适配或维护，不是日常采集前置步骤。官方回到配置姿态与网页重新定义零位是不同操作。</p>

    </details>
    <Modal v-if="!wiredOnly&&popup" :title="({calibration:'高级：H1 坐标对齐',history:'标定历史',mapping:'关节映射',preview:'角度输出预览',reset:'新建标定草稿'} as Item)[popup]" :busy="busy" @close="close">
      <div v-if="error" class="banner error" role="alert">{{error}}</div><p v-if="notice" class="muted">{{notice}}</p>
      <template v-if="popup==='calibration'">
        <p class="muted">此页用于维护坐标适配，不是官方输入录制的必需步骤；不会修改电机固件零点。</p><p>① 记录与整机一致的零姿态 → ② 按提示轻拖，自动检测方向 → ③ 确认比例并应用。</p>
        <p class="muted small">与整机使用相同的逻辑关节定义。默认只记录零位并检测方向，不要求采集行程端点；不会自动移动整机。</p>
        <label>标定方式<select v-model="calMethod" :disabled="busy||!!pendingCapture||calTesting"><option value="zero_direction">零位 + 自动方向核对</option><option value="endpoints">高级：两个动作端标定</option></select></label>
        <p>零位 {{zeroCount}} / {{requiredNames.length}} · 方向核对 {{directionCount}} / {{requiredNames.length}}</p>
        <details v-if="state.source_layout==='vendor-handheld-v1'" class="handheld-guide"><summary>手持设备自身校准方式（与关节零位不同）</summary><p>按手册4.5节，在设备版本适用且现场条件允许时：同时按手持设备左、右键进入红灯状态；反复捏合扳机、左右拨动滚轮到其限位；按中间按钮退出，恢复绿灯。网页只监视输入，不执行这套硬件校准。</p><p>完成后把滚轮置于参考中位，再记录J7零位；关节J1–J6按原姿态标零。灯色不代表整机就绪。</p></details>
        <div class="cal-workbench">
          <aside v-for="s in sides" :key="s" :class="['cal-arm-list','cal-'+s]"><div class="section-title"><h3>{{title(s)}}</h3><span>{{calMethod==='zero_direction'?'零位 '+armZeroCount(s)+'/7 · 方向 '+armDirectionCount(s)+'/7':armCompleted(s)+'/21'}}</span></div>
            <button v-for="n in requiredNames.filter(n=>n.startsWith(s+'_'))" :key="n" class="cal-joint secondary" :class="{selected:n===selectedName}" :disabled="busy||!!pendingCapture||calTesting" @click="calSide=s;calIndex=Number(n.at(-1))"><strong>J{{n.at(-1)}} · {{jointDisplay(Number(n.at(-1)),calibration.joint_semantics?.[n.at(-1)!]||{}).name}}</strong><span>RAW {{deg(state.joints.find((j:Item)=>j.name===n)?.raw_rad)}} · {{calMethod==='zero_direction'?(calibration.draft.joints[n]?.zero!=null?'零位 ✓':'零位 —')+' · '+(calibration.draft.joints[n]?.verified_direction?'方向 ✓':'方向 —'):(calibration.candidates?.[n]?.completed||0)+' / 3'}}</span></button>
          </aside>
          <article class="cal-editor"><h3>{{title(calSide)}} J{{calIndex}} · {{selectedSemantic.name}}</h3><p>{{selectedSemantic.note}}</p><div class="cal-current"><span>当前采集原始角度</span><strong>{{deg(selectedJoint.raw_rad)}}</strong><span>{{selectedJoint.capture_ready?'已稳定，可以记录':selectedJoint.capture_reason||'等待电机反馈'}}</span></div>
            <div v-for="point in (calMethod==='zero_direction'?['zero']:['zero','a','b'])" :key="point" class="cal-point"><div><strong>{{pointLabel(point)}}</strong><span>{{deg(selectedStored[point])}}</span><small>{{selectedStored[point+'_captured_at']?'已记录 '+selectedStored[point+'_captured_at']:'尚未记录'}}</small></div>
              <div class="capture-inline">
                <template v-if="pendingPoint(point)"><strong>保存为{{pointLabel(point)}}？</strong><div class="capture-buttons"><button data-capture-confirm :disabled="busy||!!state.recording||!selectedJoint.capture_ready" @click="confirmCapture">{{busy?'保存中…':'确认保存'}}</button><button class="secondary" :disabled="busy" @click="pendingCapture=null;captureResult=null">取消</button></div><small>只记录反馈，不移动机械臂。</small></template>
                <button v-else class="secondary" :disabled="busy||!!state.recording||!selectedJoint.capture_ready||!!pendingCapture||calTesting" @click="requestCapture(point,selectedName)">{{selectedStored[point]==null?'记录当前位置':'重新记录'}}</button>
                <p v-if="resultPoint(point)" :class="captureResult?.error?'error':'capture-saved'" role="status">{{captureResult?.message}}</p>
              </div>
            </div>
            <AlignmentPanel v-if="calMethod==='zero_direction'" :joint-name="selectedName" :semantic="selectedSemantic" :candidate="selectedCandidate" :ready="selectedCheck.ready" :reason="selectedCheck.reason" :missing-names="selectedCheck.missing_names" :source-kind="selectedJoint.source_kind||'damiao_motor'" :disabled="busy||!!state.recording||!!pendingCapture" :disabled-reason="state.recording?'请先停止录制':pendingCapture?'请先确认或取消当前位置记录':busy?'正在处理操作':''" @saved="refresh" @active="calTesting=$event" />
            <p v-if="calMethod==='endpoints'">动作范围：{{deg(selectedCandidate.span_rad)}} · 方向：{{selectedCandidate.direction==null?'待记录动作端':selectedCandidate.direction===1?'朝 '+selectedSemantic.endpoint_b?.label+' 时 RAW 增加':'朝 '+selectedSemantic.endpoint_a?.label+' 时 RAW 增加'}}</p>
            <p v-if="calMethod==='endpoints'" :class="selectedCandidate.ready?'':'muted'">{{selectedCandidate.ready?'本轴候选完整，等待应用':selectedCandidate.reason}}</p>
            <div class="capture-inline capture-arm">
              <template v-if="pendingArm"><strong>保存{{title(calSide)}}全部 {{requiredNames.length/2}} 轴零位？</strong><div class="capture-buttons"><button data-capture-confirm :disabled="busy||!!state.recording||!jointRows(calSide).filter((j:Item)=>requiredNames.includes(j.name)).every((j:Item)=>j.capture_ready)||jointRows(calSide).filter((j:Item)=>requiredNames.includes(j.name)).length!==requiredNames.length/2" @click="confirmCapture">{{busy?'保存中…':'确认保存'}}</button><button class="secondary" :disabled="busy" @click="pendingCapture=null;captureResult=null">取消</button></div><small>只记录反馈，不移动机械臂。</small></template>
              <button v-else class="secondary" :disabled="busy||!!state.recording||!!pendingCapture||calTesting||!jointRows(calSide).filter((j:Item)=>requiredNames.includes(j.name)).every((j:Item)=>j.capture_ready)||jointRows(calSide).filter((j:Item)=>requiredNames.includes(j.name)).length!==requiredNames.length/2" @click="requestCapture('zero')">记录{{title(calSide)}}全部 {{requiredNames.length/2}} 轴零位</button>
              <p v-if="resultArm" :class="captureResult?.error?'error':'capture-saved'" role="status">{{captureResult?.message}}</p>
            </div>
          </article>
        </div>

        <p v-if="calMethod==='endpoints'" class="muted small">两动作端间隔需超过 4°，零位须位于两端之间。不需要拖到机械硬限位。已应用版本保持有效，重新记录后需再次应用。</p>
        <div class="leader-actions"><span>{{calMethod==='zero_direction'?'零位 '+zeroCount+'/'+requiredNames.length+' · 方向 '+directionCount+'/'+requiredNames.length:(calibration.completed||0)+' / 42 项'}} · {{calibration.active?'已有应用版本':'尚未应用标定'}}</span><button :disabled="busy||(calMethod==='zero_direction'?!simpleReady:!allCandidatesReady)||!!state.recording||!!pendingCapture||calTesting" @click="action(()=>api('calibration/apply','POST',{confirm:true,method:calMethod,zero_pose_confirmed:true,ratio_confirmed:true}),'示教标定已应用')">{{calMethod==='zero_direction'?'确认同零姿态、传动 1:1，应用':'应用完整端点标定'}}</button><button class="secondary" :disabled="busy||!!state.recording||!!pendingCapture" @click="popup='reset'">新建草稿</button></div>
      </template>
      <template v-if="popup==='reset'"><p>确认清空当前未应用的标定草稿？已应用版本与历史保留。</p><button :disabled="busy||!!state.recording" @click="action(async()=>{await api('calibration/reset','POST',{confirm:true});popup='calibration'},'已新建草稿')">确认新建草稿</button></template>
      <template v-if="popup==='history'"><p v-if="!calibration.history.length">尚无应用版本。</p><article v-for="p in calibration.history" :key="p.id" class="leader-history"><div>{{p.created_at}}<small>{{p.id}}</small></div><button class="secondary" :disabled="busy||!!state.recording||p.id===calibration.active?.id" @click="action(()=>api('calibration/rollback','POST',{version:p.id,confirm:true}),'示教标定已回滚')">{{p.id===calibration.active?.id?'当前版本':'应用此版本'}}</button></article></template>
      <template v-if="popup==='mapping'"><p>在已完成方向标定的逻辑角度上做映射，默认 1:1。下列预览不会发送 H1 动作。</p><table><thead><tr><th>示教关节 → H1 关节</th><th>比例</th><th>偏移 rad</th></tr></thead><tbody><tr v-for="row in mapping.joints" :key="row.source"><td>{{row.source}} → {{row.target}}<small v-if="row.mode==='hold'">（保持整机会话起始位置）</small></td><td><input :disabled="row.mode==='hold'" v-model.number="row.ratio" type="number" min="0.001" max="10" step="0.01"></td><td><input :disabled="row.mode==='hold'" v-model.number="row.offset_rad" type="number" step="0.01"></td></tr></tbody></table><button :disabled="busy||!!state.recording" @click="action(()=>api('mapping','POST',mapping),'关节映射已保存')">保存映射</button></template>
      <template v-if="popup==='preview'"><p v-if="preview.held_joint_names?.length">J7滚轮不参与映射。跟随时保持整机会话启动位置；此预览中的空值不代表0°。</p><p>标准 14 轴，单位 rad；这是当前快照，不发送真实动作。</p><pre>{{JSON.stringify(preview,null,2)}}</pre></template>
      <template #footer><button class="secondary" :disabled="busy" @click="close">关闭</button></template>
    </Modal>
  </template>
</template>
<style scoped>
.advanced-tools summary,.coordinate-note summary{cursor:pointer;font-weight:600}.advanced-tools>summary{padding:8px 0}.coordinate-note{margin:12px 0}.handheld-input{background:#f5f7f1;border-radius:8px;padding:12px;margin:12px 0}.handheld-input p{margin:8px 0}.handheld-guide{padding:12px;border:1px solid #dfe5db;border-radius:8px;margin:12px 0}.arm-readout-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.arm-readout{min-width:0;border:1px solid #dfe5db;border-radius:12px;padding:16px}.metric-age{display:block;color:#788578}.cal-workbench{display:grid;grid-template-columns:minmax(160px,1fr) minmax(260px,1.6fr) minmax(160px,1fr);gap:16px}.cal-left{grid-column:1;grid-row:1}.cal-right{grid-column:3;grid-row:1}.cal-editor{grid-column:2;grid-row:1;background:#f5f7f1;padding:18px;border-radius:12px}.cal-joint{display:flex;flex-direction:column;align-items:flex-start;width:100%;margin:8px 0;text-align:left;padding:10px}.cal-joint span{font-size:12px;margin-top:6px}.cal-joint.selected{outline:2px solid #357252;background:#e3eddf}.cal-current{display:flex;flex-direction:column;gap:8px;padding:14px;background:white;border-radius:8px}.cal-current strong{font-size:24px}.cal-point{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:14px 0;border-bottom:1px solid #dfe5db}.cal-point span,.cal-point small{display:block;margin-top:4px}.cal-point small{font-size:11px;color:#788578}.capture-inline{display:flex;flex-direction:column;gap:8px;min-width:0;max-width:65%}.capture-buttons{display:flex;gap:8px;flex-wrap:wrap}.capture-inline small{color:#788578}.capture-inline p{margin:0;overflow-wrap:anywhere}.capture-saved{color:#357252}.capture-arm{margin-top:14px;max-width:100%}@media(max-width:1100px){.arm-readout-grid{grid-template-columns:1fr}.cal-workbench{grid-template-columns:1fr 1fr}.cal-right{grid-column:2}.cal-editor{grid-column:1 / -1;grid-row:2}}.leader-devices{margin-top:20px}.leader-devices label{display:block;margin:12px 0}.leader-devices select{width:100%;max-width:100%}.leader-actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:14px 0}.leader-table{overflow:auto}.leader-table td{white-space:nowrap}.leader-chart{width:100%;height:210px;background:#f5f5ee;margin:16px 0;color:#357252;border-radius:8px}.leader-slider{width:100%}.leader-history{display:flex;justify-content:space-between;gap:15px;padding:16px 0;border-bottom:1px solid #ddd}.leader-history small{display:block}.leader-devices .inline-check{display:flex}.leader-devices .inline-check input{width:auto}td input{max-width:120px}
</style>

<style scoped>
.connection-card{margin-bottom:0}.connection-card .leader-actions{margin:10px 0}.connection-card label{margin:8px 0}.connection-card details summary{margin-top:8px}.leader-devices{margin-top:0}
.calibration-board{margin-top:20px}.calibration-board>h3{margin-bottom:4px}
.calibration-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:28px;align-items:center;padding:16px 0;border-top:1px solid #e6ece1}
.calibration-row:first-of-type{border-top:0;padding-top:10px}
.calibration-row strong{display:block;font-size:15px;font-weight:500}
.calibration-row p{margin:4px 0 0;max-width:46ch;color:#62716a;font-size:13px;line-height:1.55}
.calibration-row button{justify-self:end;white-space:nowrap}
@media(max-width:640px){.calibration-row{grid-template-columns:1fr;gap:10px;align-items:start}.calibration-row button{justify-self:start}}
</style>

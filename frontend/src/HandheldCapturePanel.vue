<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {api,type Item} from './platform-api'
import CaptureCameraPreview from './CaptureCameraPreview.vue'
import GripDiagram from './GripDiagram.vue'
const props=defineProps<{state:Item}>()
const emit=defineEmits<{enabled:[value:boolean]}>()
const status=ref<Item>({state:'DISABLED',voice:{},holding:{state:'RELEASED'}}),peers=ref<Item[]>([])
const task=ref('苹果按颜色分类'),target=ref(''),cameras=ref(['left','right','head']),startSide=ref('left'),startBit=ref(0),stopSide=ref('left'),stopBit=ref(1),saveSide=ref('left'),saveBit=ref(2),activeHigh=ref(true),singleSide=ref(false),toggleBit=ref(3),showMap=ref(false)
const busy=ref(false),error=ref(''),confirmed=ref(false),heard=ref(false),supported=ref(false)
const startDir=ref('上'),testDirection=ref('return'),stopDir=ref('上'),saveDir=ref('上'),toggleDir=ref('上')
const DIRS=['上','下','左','右','中']
const GLYPH2DIR:Record<string,string>={'上':'up','下':'down','左':'left','右':'right','中':'center'}
const DEFAULT_DIR_BITS:Record<string,number>={up:0,down:1,left:2,right:3,center:4}
const labels:Record<string,string>={DISABLED:'未启用',PREPARING:'准备跟随会话',ADJUSTING:'跟随调姿中 · 尚未录制',SAVING_POSE:'正在记录安全位',RETURNING:'沿轨迹返回安全位 · 请配合',GOING_SAFE:'沿轨迹前往起点位置 · 整机跟随',HOLDING:'已受力保持 · 等待录制',STARTING:'准备本段录制',RECORDING:'正在录制',STOPPING:'结束本段并保持',SEALING:'保存片段中',TRAJ_GUIDE:'轨迹引导 · 演示安全位到起点位置',FAULT:'采集已中断'}
const bitLabel=(side:string,bit:number)=>{
  if(startSide.value===side&&startBit.value===bit)return '开始'
  if(stopSide.value===side&&stopBit.value===bit)return '结束'
  if(saveSide.value===side&&saveBit.value===bit)return '记录'
  if(toggleBit.value===bit)return '切换'
  return ''
}
const gripCollapsed=ref(localStorage.getItem('grip-card-collapsed')==='1')
const calib=computed(()=>status.value.button_calibration)
const calibrated=computed(()=>!!(calib.value?.left&&calib.value?.right))
const bitOf=(side:string,glyph:string)=>{const c=calib.value?.[side];const d=GLYPH2DIR[glyph];return typeof c?.[d]==='number'?c[d]:DEFAULT_DIR_BITS[d]}
const glyphOf=(side:string,bit:number)=>{const c=calib.value?.[side];return DIRS.find(g=>(typeof c?.[GLYPH2DIR[g]]==='number'?c[GLYPH2DIR[g]]:DEFAULT_DIR_BITS[GLYPH2DIR[g]])===bit)||''}
const syncDirsFromBits=()=>{startDir.value=glyphOf(startSide.value,startBit.value)||startDir.value;stopDir.value=glyphOf(stopSide.value,stopBit.value)||stopDir.value;saveDir.value=glyphOf(saveSide.value,saveBit.value)||saveDir.value;toggleDir.value=glyphOf('left',toggleBit.value)||toggleDir.value}
let calibSynced=''
watch(calib,v=>{const j=v?JSON.stringify(v):'';if(j===calibSynced)return
 const first=calibSynced==='';calibSynced=j
 if(first)return
 const nb=[bitOf(startSide.value,startDir.value),bitOf(stopSide.value,stopDir.value),bitOf(saveSide.value,saveDir.value)]
 if(nb[0]===startBit.value&&nb[1]===stopBit.value&&nb[2]===saveBit.value&&bitOf('left',toggleDir.value)===toggleBit.value)return
 void(async()=>{try{await configure()}catch{syncDirsFromBits()}})()})
const gripConnected=computed(()=>!!((props.state.handheld?.left?.buttons||[]).length||(props.state.handheld?.right?.buttons||[]).length))
const toggleGripCard=()=>{gripCollapsed.value=!gripCollapsed.value;localStorage.setItem('grip-card-collapsed',gripCollapsed.value?'1':'0')}
const AUTO_STATES=['SAVING_POSE','RETURNING','GOING_SAFE','STARTING','STOPPING','SEALING','PREPARING']
const nextHint=computed(()=>{
 const st=status.value.state
 if(!status.value.enabled)return '未启用：勾选安全确认后点击“进入跟随调姿”开始'
 if(AUTO_STATES.includes(st))return '自动流程进行中，请托住示教臂等待'
 if(singleSide.value){const tg=`切换（${toggleDir.value}键）`
  if(st==='ADJUSTING')return `单按【${tg}】：卸力一侧摆姿，再按同键锁定；两侧同按0.5秒=保存安全位`
  if(st==='TRAJ_GUIDE')return `按${tg}卸力开始记录轨迹（从安全位拖到起点位置：保存后去起点=原序播放、回安全位=倒序播放），拖到起点位置后再按同键锁定；长按保存键1秒完成（直接长按保存=跳过）`
  if(st==='HOLDING')return `两侧${tg}同按0.5秒=开始录制；网页【沿轨迹去起点位置】可前往起点`
  if(st==='RECORDING')return `两侧${tg}同按0.5秒=结束本段并保存`
  return ''
 }
 if(st==='ADJUSTING')return '摆好姿态后长按【记录】键1秒保存起点'
 if(st==='HOLDING')return '长按【开始】键1秒开始录制'
 if(st==='RECORDING')return '按【结束】键结束本段并保存'
 return ''
})
const highlightBits=(side:'left'|'right')=>{
 if(!gripConnected.value||!status.value.enabled)return []
 const st=status.value.state
 if(singleSide.value){
    if(st==='TRAJ_GUIDE'){
      const pts=(status.value.trajectory?.points?.left??0)+(status.value.trajectory?.points?.right??0)
      return pts>0?(side===saveSide.value?[saveBit.value]:[]):[toggleBit.value]
    }
    return ['ADJUSTING','HOLDING','RECORDING'].includes(st)?[toggleBit.value]:[]
  }
 if(st==='ADJUSTING')return side===saveSide.value?[saveBit.value]:[]
 if(st==='HOLDING')return side===startSide.value?[startBit.value]:[]
 if(st==='RECORDING')return side===stopSide.value?[stopBit.value]:[]
 return []
}
const poseReady=computed(()=>{const p=status.value.start_pose;return p&&p.target_device_id===target.value&&p.leader_profile_version===props.state.leader_profile_version&&p.mapping_version===props.state.mapping_version&&['left','right'].every(s=>p.device_ids[s]===props.state.arms?.[s]?.device_id)})
const poseTime=(v:string)=>new Date(v).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
const cameraNames:Record<string,string>={left:'左相机',right:'右相机',head:'头部相机'}
let timer:ReturnType<typeof setInterval>|undefined,loading=false,initialized=false
const path='leader/handheld-capture'
async function refresh(){if(loading)return;loading=true;try{
 status.value=await api(path);emit('enabled',status.value.enabled||status.value.holding?.state!=='RELEASED')
 if(!initialized){peers.value=(await api('devices')).filter((v:Item)=>v.paired&&v.role==='collector');const c=status.value.config
  if(c?.task){task.value=c.task;target.value=c.target_device_id;cameras.value=c.cameras;startSide.value=c.start.side;startBit.value=c.start.bit;stopSide.value=c.stop.side;stopBit.value=c.stop.bit;activeHigh.value=c.start.active_high;if(c.save){saveSide.value=c.save.side;saveBit.value=c.save.bit};singleSide.value=!!c.single_side;if(c.toggle)toggleBit.value=c.toggle.bit;syncDirsFromBits()}
  else if(peers.value.length===1)target.value=peers.value[0].device_id
  initialized=true
 }
}catch(e:any){error.value=e.message}finally{loading=false}}
async function perform(action:()=>Promise<unknown>){busy.value=true;error.value='';try{await action();await refresh()}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function configure(){const start={side:startSide.value,bit:bitOf(startSide.value,startDir.value),active_high:activeHigh.value}
 const stop={side:stopSide.value,bit:bitOf(stopSide.value,stopDir.value),active_high:activeHigh.value}
 const save={side:saveSide.value,bit:bitOf(saveSide.value,saveDir.value),active_high:activeHigh.value}
 const toggle={bit:bitOf('left',toggleDir.value),active_high:true}
 const r=await api(path+'/configure','POST',{task:task.value,target_device_id:target.value,cameras:cameras.value,start,stop,save,...(singleSide.value?{single_side:true,toggle}:{})})
 startBit.value=start.bit;stopBit.value=stop.bit;saveBit.value=save.bit;toggleBit.value=toggle.bit
 return r}
async function savePose(){await perform(async()=>{await api(path+'/start-pose','POST',{})})}
async function enable(setupPose=false){await perform(async()=>{
 await configure()
 await api(path+'/enable','POST',{confirm:confirmed.value&&heard.value,supported:confirmed.value,setup_pose:setupPose});confirmed.value=false
})}
onMounted(()=>{void refresh();timer=setInterval(()=>void refresh(),750)});onUnmounted(()=>clearInterval(timer))
</script>
<template>
 <section class="panel handheld-capture">
  <div class="section-title"><h3>手柄连续采集</h3><span class="pill">{{labels[status.state]||status.state}}</span></div>
  <p class="intro">先进入跟随调姿，把双臂摆到安全位并记录 → 录一段安全位到起点位置的轨迹 → 按键录制，每段保存后自动沿轨迹回安全位。跟随卸力期间持续托住示教臂。</p>
  <div class="grip-op-card">
   <div class="grip-op-head">
    <strong>手柄操作</strong>
    <span class="grip-op-hint">{{nextHint}}</span>
    <button class="secondary grip-op-toggle" @click="toggleGripCard">{{gripCollapsed?'展开':'收起'}}</button>
   </div>
   <div v-if="!gripCollapsed" class="grip-pair main">
    <GripDiagram v-for="side in (['left','right'] as const)" :key="'main-'+side" :side="side"
      :buttons="state.handheld?.[side]?.buttons" :bit-label="bitLabel" :bit-of="bitOf"
      :highlight="highlightBits(side)" :dim="!gripConnected"/>
   </div>
   <p v-if="!gripCollapsed" class="hint">{{gripConnected?'按键按下变绿 · 键旁绿字=绑定的功能 · 闪烁橙边=下一步该按的键':'手柄未连接：先在示教页连接两侧示教臂，连接后这里显示实时按键反馈'}}</p>
   <p v-if="!gripCollapsed&&!calibrated" class="hint cal-flag-line">⚠ 手柄按键未标定：图示键位为默认假设，请到「首次对接与完整标定 → 手柄按键标定」完成标定。</p>
  </div>
  <div class="capture-layout">
   <div class="capture-controls">
    <fieldset :disabled="busy||status.state==='SAVING_POSE'||status.enabled||status.holding?.state!=='RELEASED'">
     <div class="fields"><label>采集名称<input v-model="task" maxlength="500"></label><label>整机<select v-model="target"><option value="">请选择已配对整机</option><option v-for="p in peers" :key="p.device_id" :value="p.device_id">{{p.name}} · {{p.url}}</option></select></label></div>
     <div class="pose-box"><div class="pose-heading"><strong>自定义安全位</strong><span :class="{error:!poseReady}">{{poseReady?'已记录 · '+poseTime(status.start_pose.saved_at):status.start_pose?'绑定或标定变化，请重新记录':'尚未记录'}}</span></div>
        <p class="hint">先进入下方“跟随调姿”，边看整机和画面边把双臂摆到安全位，再长按记录键或点击记录按钮。调姿不录制，J7滚轮仍手动。</p></div>
     <div class="inline-row cameras"><span class="field-caption">录制相机</span><label v-for="c in ['left','right','head']" :key="c" class="check"><input type="checkbox" v-model="cameras" :value="c">{{cameraNames[c]}}</label></div>
     <div class="inline-row map-summary"><span class="hint">按键绑定：开始 {{startSide==='left'?'左':'右'}}手柄·{{startDir}}键 · 结束 {{stopSide==='left'?'左':'右'}}手柄·{{stopDir}}键 · 记录 {{saveSide==='left'?'左':'右'}}手柄·{{saveDir}}键<template v-if="singleSide"> · 单条切换 {{toggleDir}}键（两侧同键）</template><template v-if="!calibrated"> · <em class="cal-flag">未标定·默认键位</em></template></span><button class="secondary" :disabled="!target" @click="error='';showMap=true">按键映射配置…</button></div>
     
     <div class="inline-row voice-row"><button class="secondary" @click="perform(async()=>{await api(path+'/voice-test','POST',{});heard=true})">试听声音</button><label class="check"><input type="checkbox" v-model="heard">已听到训练端声音</label><span class="hint">提示音已增强 · 不录音</span></div>
     <div class="prepare-box"><label class="check safety-check"><input type="checkbox" v-model="confirmed"><span>我已站到示教臂旁并托住、让开双方运动区域。跟随调姿及录制卸力期间不离开；启用已存安全位及片段结束会自动沿轨迹回安全位。</span></label><div class="fields"><button class="prepare-button" :disabled="!confirmed||!heard||!target||!cameras.length" @click="enable(true)">{{poseReady?'重新跟随调姿 · 设置安全位':'进入跟随调姿 · 设置安全位'}}</button><button class="prepare-button secondary" :disabled="!confirmed||!heard||!target||!cameras.length||!poseReady" @click="enable(false)">使用已存安全位 · 启用本轮</button></div></div>
     <div class="inline-row"><label class="check"><input type="checkbox" v-model="singleSide">单条示教（逐侧卸力，另一侧保持受力，切换键在按键映射中配置）</label><button v-if="singleSide" class="secondary" :disabled="!target" @click="perform(configure)">应用模式</button></div>
     
    </fieldset>
    <div v-if="status.start_pose?.return_trajectory" class="inline-row traj-test-row">
      <select v-model="testDirection" class="traj-dir"><option value="return">方向：回安全位</option><option value="forward">方向：去起点位置</option></select>
      <button class="secondary" :disabled="busy||status.enabled||(status.holding&&status.holding.state!=='RELEASED'&&status.holding.state!=='HELD')" @click="perform(()=>api(path+'/trajectory-test','POST',{direction:testDirection}))">测试轨迹（仅示教臂 · 到位后可换向连测）</button>
      <button class="secondary" :disabled="busy||status.enabled||status.holding?.state!=='RELEASED'||!confirmed||!heard||!target||!poseReady" @click="perform(()=>enable(false))">测试轨迹（联动整机 · 需先结束本轮卸力）</button>
      <span v-if="status.trajectory_test?.error" class="hint" style="color:#a64237">{{status.trajectory_test.error}}</span>
      <span class="hint">仅示教臂测试到位后双臂受力保持：可切换方向继续测，或勾选下方“结束本轮”卸力。</span>
    </div>
    <div v-if="status.enabled" class="active-controls">
     <p v-if="status.state==='ADJUSTING'" class="adjusting-note">整机正在跟随，尚未录制。请查看三路画面并把双臂摆到安全位，摆稳后长按记录姿态键，双方将保持并保存安全位。</p><p v-else-if="status.state==='SAVING_POSE'" class="adjusting-note">正在定住示教臂并等待整机跟到位，随后记录安全位；请继续托住。</p><p v-else-if="status.state==='RETURNING'" class="adjusting-note">正在沿轨迹返回安全位，此过程不录制。请在示教臂旁托住并配合回位。</p><p v-else-if="status.state==='TRAJ_GUIDE'" class="adjusting-note"><strong>轨迹引导</strong>：按<em>切换键</em>卸力一侧即开始记录轨迹（从安全位拖到起点位置：保存后【去起点位置】=原序播放、【回安全位】=倒序播放），沿安全路径拖动到起点位置，再按<em>切换键</em>锁定；<em>长按保存键1秒</em>完成轨迹（不记录直接长按保存=跳过，回安全位走直线）。另一侧自动镜像，无需演示。已录 左{{status.trajectory?.points?.left??0}}点 · 右{{status.trajectory?.points?.right??0}}点 · {{status.trajectory?.duration_s??0}}秒 <button class="secondary" :disabled="busy" @click="perform(()=>api(path+'/action','POST',{action:'traj_skip'}))">跳过</button> <button class="secondary" :disabled="busy" @click="perform(()=>api(path+'/action','POST',{action:'traj_finish'}))">完成</button></p>
     <p v-else-if="status.state==='HOLDING'" class="session-info">双方已受力保持。请站好托住；长按开始键开录，或按【沿轨迹去起点位置】前往起点位置。</p>
     <p class="hint">手势：单键=切换该侧卸力/锁定（互不影响）；两侧键同按住0.5秒=下一步（保存起点 / 开录 / 停录）；轨迹录制中长按保存键1秒完成。</p>
     <div class="inline-row"><button v-if="status.setting_pose" :disabled="busy||status.state!=='ADJUSTING'" @click="savePose">记录当前姿态并保持</button><button :disabled="busy||status.state!=='HOLDING'" @click="perform(()=>api(path+'/action','POST',{action:'start'}))">开始本段</button><button v-if="singleSide&&status.start_pose?.return_trajectory" :disabled="busy||status.state!=='HOLDING'" @click="perform(()=>api(path+'/action','POST',{action:'traj_forward'}))">沿轨迹去起点位置</button><button :disabled="busy||status.state!=='RECORDING'" @click="perform(()=>api(path+'/action','POST',{action:'stop'}))">结束并保存</button><button class="danger" :disabled="busy" @click="perform(()=>api(path+'/abort','POST',{}))">停止全部</button></div>
     <p class="session-info">已保存 <strong>{{status.saved_segments}}</strong> 段<span v-if="status.session_id"> · 会话 {{status.session_id.slice(0,8)}}</span></p>
    </div>
    <p v-if="status.segment?.dataset_id" class="session-info">片段 {{status.segment.dataset_id.slice(0,8)}} · {{status.segment.phase==='sealed'?'已保存':'采集中/处理中'}}</p>
    <div v-if="status.enabled||status.holding?.state!=='RELEASED'" class="exit-row"><label class="check"><input type="checkbox" v-model="supported">已托住示教臂，确认结束并卸力</label><button class="danger" :disabled="busy||!supported||(status.enabled&&!['HOLDING','ADJUSTING','TRAJ_GUIDE','GOING_SAFE'].includes(status.state))" @click="perform(()=>api(path+'/disable','POST',{supported:true}))">结束本轮</button></div>
    <p v-if="status.error||error" class="capture-error" role="alert">{{error||status.error}}</p>
    <p class="hint safety-note">串口或反馈中断会语音提醒并中止采集。断开侧无法保证保持，请立即托住。</p>
   </div>
   <CaptureCameraPreview :target="target"/>
  </div>
 
     <div v-if="showMap" class="map-overlay" @click.self="showMap=false">
      <div class="map-dialog">
       <h4>按键映射配置</h4>
       <p class="hint">一处配好全部功能键，保存后采集流程直接绑定。开始/记录键长按1秒触发，结束与单条切换键按下即生效。</p>
       <p v-if="!calibrated" class="hint map-warn">手柄按键未标定：以下方向按默认键位换算。建议先到「首次对接与完整标定 → 手柄按键标定」，之后这里直接用真实键位。</p>
       <p v-if="!(state.handheld?.left?.buttons||[]).length && !(state.handheld?.right?.buttons||[]).length" class="hint map-warn">未收到手柄反馈：请先在示教页连接两侧示教臂；连接后此处会显示按键 1–5 的实时状态灯，按一下就能对上号。</p>
       <div class="signals"><div v-for="side in ['left','right']" :key="side" class="signal-row"><span>{{side==='left'?'左':'右'}}手柄</span><span v-for="(v,i) in state.handheld?.[side]?.buttons||[]" :key="i" class="signal" :class="{pressed:!!v}">{{Number(i)+1}}<b>{{v?1:0}}</b></span></div><label class="check polarity"><input type="checkbox" v-model="activeHigh">按下为1</label></div>
       <p class="hint">按动按钮核对信号，避开夹爪开合控件。</p>
       <div class="grip-pair">
        <GripDiagram v-for="side in (['left','right'] as const)" :key="'map-'+side" :side="side"
          :buttons="state.handheld?.[side]?.buttons" :bit-label="bitLabel" :bit-of="bitOf"/>
       </div>
       <p class="hint">按实物绘制：顶部为J7滚轮（第七轴·手动），下方梅花五键=上/下/左/右+中心。完成「手柄按键标定」后图示与实体一一对应；键N为协议按键编号，供对照。绿色=当前按下；切换键两侧同键，同按住0.5秒=“下一步”（保存起点/完成轨迹/开录/停录）。</p>
       <div class="fields">
        <label>开始录制 · 长按1秒<div class="select-pair"><select v-model="startSide"><option value="left">左手柄</option><option value="right">右手柄</option></select><select v-model="startDir"><option v-for="g in DIRS" :key="g" :value="g">{{g}}</option></select></div></label>
        <label>结束保存<div class="select-pair"><select v-model="stopSide"><option value="left">左手柄</option><option value="right">右手柄</option></select><select v-model="stopDir"><option v-for="g in DIRS" :key="g" :value="g">{{g}}</option></select></div></label>
        <label>记录姿态 · 长按1秒<div class="select-pair"><select v-model="saveSide"><option value="left">左手柄</option><option value="right">右手柄</option></select><select v-model="saveDir"><option v-for="g in DIRS" :key="g" :value="g">{{g}}</option></select></div></label>
        <label>单条示教切换键 · 两侧同键<select v-model="toggleDir"><option v-for="g in DIRS" :key="g" :value="g">{{g}}</option></select></label>
        <p v-if="calibrated&&bitOf('left',toggleDir)!==bitOf('right',toggleDir)" class="hint map-warn">该方向两侧手柄对应的按键不同（左·键{{bitOf('left',toggleDir)+1}} / 右·键{{bitOf('right',toggleDir)+1}}），双键手势以左侧为准。</p>
       </div>
       <p v-if="error" class="capture-error" role="alert">{{error}}</p>
       <div class="inline-row map-actions"><button :disabled="!target||busy" @click="perform(async()=>{await configure();showMap=false})">保存并绑定</button><button class="secondary" @click="showMap=false">取消</button></div>
      </div>
     </div>
</section>
</template>
<style scoped>
.handheld-capture{position:relative}.map-overlay{position:fixed;inset:0;background:rgba(20,30,25,.45);display:flex;align-items:center;justify-content:center;z-index:50}.map-dialog{background:#fff;border:1px solid #a5bca0;border-radius:10px;padding:18px 20px;width:min(560px,94vw);max-height:90vh;overflow:auto;box-shadow:0 12px 40px rgba(0,0,0,.25)}.map-dialog h4{margin:0 0 8px}.map-warn{color:#8a5a17;background:#fdf6e3;border:1px solid #ead9ad;border-radius:5px;padding:7px 9px}.grip-pair{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:10px 0}
.cal-flag{font-style:normal;color:#8a5a17}
.traj-dir{height:32px;font-size:12px;padding:4px 6px}.cal-flag-line{color:#8a5a17}
.traj-test-row{margin:10px 0 0}
.grip-op-card{border:1px solid #cfe0c8;background:#fbfdf9;border-radius:8px;padding:10px 12px;margin:0 0 14px}
.grip-op-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.grip-op-head strong{font-size:13px;color:#2f4a3a;flex:none}
.grip-op-hint{flex:1;min-width:220px;font-size:12px;color:#1f6e3a;font-weight:600;line-height:1.5}
.grip-op-toggle{flex:none;padding:5px 10px;font-size:11px}
.grip-pair.main{margin:10px 0 2px;max-width:420px}
.map-summary{margin:10px 0}.map-actions{margin-top:16px;padding-top:14px;border-top:1px solid #e7ece4;justify-content:flex-end}.handheld-capture{border:1px solid #a5bca0;padding:18px}.section-title{margin-bottom:7px}.intro{font-size:12px;color:#6e8074;line-height:1.6;margin:0 0 16px}.capture-layout{display:grid;grid-template-columns:minmax(320px,1.05fr) minmax(240px,1fr);gap:20px;align-items:start}.capture-controls{min-width:0}fieldset{border:0;padding:0;margin:0;min-width:0}label{margin:0;gap:5px;font-size:12px;min-width:0}input,select{padding:8px 9px;height:35px;font-size:12px;min-width:0}button{font-size:12px;padding:9px 12px}.fields{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:10px}.inline-row{display:flex;align-items:center;flex-wrap:wrap;gap:10px}.check{display:flex;flex-direction:row;align-items:center;gap:6px;margin:0;line-height:1.6;color:#53695e}.check input{width:14px;height:14px;flex:none;margin:0;accent-color:#356a57}.cameras{margin:12px 0 16px;gap:14px}.field-caption{font-size:11px;color:#8a968e}.select-pair{display:grid;grid-template-columns:1fr 1fr;gap:6px}.signals{position:relative;display:flex;gap:8px 16px;flex-wrap:wrap;margin-top:11px;padding:9px;background:#f4f7f2;border-radius:6px}.signal-row{display:flex;align-items:center;gap:4px;font-size:10px;color:#77877d}.signal-row>span:first-child{margin-right:3px}.signal{display:inline-flex;align-items:center;gap:4px;font-family:monospace;background:#e7eee4;color:#82917e;border-radius:3px;padding:3px 5px}.signal b{font-weight:500;color:#4e6656}.signal.pressed{background:#bad9b3;color:#254d32}.polarity{font-size:10px;margin-left:auto}.hint{font-size:11px;color:#829087;line-height:1.6;margin:6px 0 0}.voice-row{border-top:1px solid #e7ece4;padding-top:12px;margin-top:12px;gap:8px 12px}.voice-row .hint{margin:0}.pose-box{padding:10px;border:1px solid #dae5d3;border-radius:7px;margin-top:10px;background:#fafcf8}.pose-heading{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:12px}.pose-heading span{font-size:10px;color:#7d8f78}.pose-key{margin-top:8px;gap:8px}.pose-key label{flex:1;min-width:80px}.pose-key button{padding:8px;font-size:11px;align-self:end}.prepare-box{margin-top:12px;padding:11px;background:#f4f7f1;border:1px solid #e1e9dc;border-radius:7px}.safety-check{align-items:flex-start;font-size:11px}.safety-check input{margin-top:2px}.prepare-button{margin-top:10px;width:100%}.adjusting-note{font-size:12px;line-height:1.7;color:#365f42;background:#edf5e6;padding:9px;border-radius:5px;margin:0 0 10px}.active-controls{border-top:1px solid #e2e9de;margin-top:12px;padding-top:12px}.session-info{font-size:11px;color:#687e6d;margin:8px 0 0;line-height:1.6}.exit-row{display:flex;align-items:center;justify-content:space-between;gap:10px;border-top:1px solid #e2e9de;margin-top:12px;padding-top:12px}.exit-row label{font-size:11px}.exit-row button{flex:none}.capture-error{font-size:12px;line-height:1.6;color:#a64237;background:#fdf0eb;border-radius:5px;padding:8px 10px;margin:10px 0 0;overflow-wrap:anywhere}.safety-note{margin-top:10px}@media(max-width:1000px) and (min-width:761px){.capture-layout{grid-template-columns:1fr}.capture-layout :deep(.camera-grid){grid-template-columns:repeat(3,minmax(0,1fr))}.capture-layout :deep(.wide){grid-column:auto}}@media(max-width:760px){.capture-layout{grid-template-columns:1fr;gap:16px}.fields{grid-template-columns:1fr}.button-fields{grid-template-columns:1fr 1fr}.select-pair{grid-template-columns:1fr}.handheld-capture{padding:14px}.cameras{gap:10px}.exit-row{flex-wrap:wrap}}
</style>

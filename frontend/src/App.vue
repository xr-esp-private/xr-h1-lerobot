<script setup lang="ts">
import { ref, onMounted, onUnmounted, computed, watch, nextTick } from 'vue'
import Modal from './Modal.vue'
import DatasetBatchDelete from './DatasetBatchDelete.vue'
import RecordGroup from './RecordGroup.vue'
import { datasetListKind, hasLeRobotData, selectedDatasets, toggleDatasetGroup, type DatasetChoice, type DatasetListKind } from './dataset-batch'
import { datasetTime as recordTime, datasetDateTime, datasetDateGroups, filterDatasets } from './dataset-time'
import LeaderPage from './LeaderPage.vue'
import OfficialWorkflowPanel from './OfficialWorkflowPanel.vue'
import OfficialPolicyPanel from './OfficialPolicyPanel.vue'
import DemonstrationExportPanel from './DemonstrationExportPanel.vue'
import PolicyRunPanel from './PolicyRunPanel.vue'
import RobotMonitor from './RobotMonitor.vue'
import TransferTaskPanel from './TransferTaskPanel.vue'
import { isTransferJob, taskGroup } from './transfer-tasks'
import { isTrainingMetric } from './training-metrics'

type Item = Record<string, any>
const tabs = computed(()=>identity.value.role==='trainer'?['示教','数据集','传输','训练','模型','诊断']:['总览','示教','数据集','模型','设备'])
const tab = ref('总览')
const labels:Record<string,string>={'示教':'示教工作台','数据集':'数据中心','总览':'运行监控','设备':'设备管理','诊断':'诊断','训练':'训练','模型':'模型','传输':'传输任务','设置':'运行配置'}
const activeFollow=computed(()=>jobs.value.find(j=>j.kind==='follow-control'&&!terminal(j)))
function openRemoteData(device:string){datasetView.value='recordings';scope.value=device;tab.value='数据集'}
async function stopFollow(){if(activeFollow.value)await action(()=>api(`jobs/${activeFollow.value!.id}/cancel`,'POST',{}),'停止请求已提交，等待整机确认')}

const identity = ref<Item>({}), cap = ref<Item>({}), devices = ref<Item[]>([]), datasets = ref<Item[]>([]), jobs = ref<Item[]>([]), models = ref<Item[]>([])
const error = ref(''), notice = ref(''), busy = ref(false), pairing = ref(''), pairUrl = ref(''), pairCode = ref(''), scope = ref('')
const task = ref('H1 双臂只读观测'), duration = ref(10), fps = ref(5), cameras = ref(['left']), target = ref('')
const batchSize=ref(1), advice=ref<Item|null>(null)
const datasetId = ref(''), preset = ref('act'), steps = ref(10000), selected = ref<Item|null>(null), log = ref(''), video = ref(''), settings = ref<Item>({})
const scopedDatasets = ref<Item[]>([]), scopedJobs = ref<Item[]>([]), scopeLoading = ref(false)
const restartDialog = ref(false)
const serviceRestarting = ref(false)
let refreshGeneration = 0

async function restartService() {
  if (!restartDialog.value || serviceRestarting.value) return
  serviceRestarting.value = true
  refreshGeneration++
  error.value = ''
  notice.value = ''
  let recovered = false
  async function readHealth() {
    const response = await fetch('/api/v1/health', { cache: 'no-store', signal: AbortSignal.timeout(2500) })
    if (!response.ok) throw Error('无法读取当前服务状态')
    return response.json()
  }
  try {
    const before = await readHealth()
    if (!before.service_instance) throw Error('当前服务无法确认重启结果，请刷新页面后重试')
    // A connection can close after the server accepts the request. Poll for a
    // new instance in that case, without issuing another restart request.
    const response = await fetch('/api/v1/service/restart', {
      method: 'POST', headers: { 'X-XR-Service-Intent': 'restart' }, signal: AbortSignal.timeout(4000),
    }).catch(() => null)
    if (response && !response.ok) {
      const result = await response.json().catch(() => null)
      throw Error(result?.detail || '重启请求失败（HTTP ' + response.status + '）')
    }
    const deadline = Date.now() + 30000
    while (Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 1000))
      const current = await readHealth().catch(() => null)
      if (current?.ok && current.device_id === before.device_id &&
          current.service_instance && current.service_instance !== before.service_instance) {
        recovered = true
        return
      }
    }
    throw Error('等待服务恢复超时，请刷新页面确认状态')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '无法确认服务重启结果'
  } finally {
    restartDialog.value = false
    serviceRestarting.value = false
    if (recovered) {
      error.value = ''
      notice.value = '服务已重启并恢复'
      void refresh()
    }
  }
}
const deployTarget=ref(''),deployVersion=ref(''),deployRunning=ref(false),remoteInstallation=ref<Item>({})
const chosenModel=computed(()=>models.value.find(m=>m.episode_id===deployVersion.value))
const installation = ref<Item>({}), metrics = ref<Item[]>([])
type ModelDeleteEntry = { id: string, status: 'pending' | 'deleted' | 'failed', error?: string }
const selectedModelIds = ref<Set<string>>(new Set())
const modelDeleteEntries = ref<ModelDeleteEntry[]>([])
const deletableModels = computed(() => models.value.filter(model => !modelDeletionBlocker(model)))
const selectedModels = computed(() => deletableModels.value.filter(model => selectedModelIds.value.has(model.episode_id)))
const modelDeleteRemaining = computed(() => modelDeleteEntries.value.filter(entry => entry.status !== 'deleted').length)
const modelDeletedCount = computed(() => modelDeleteEntries.value.length - modelDeleteRemaining.value)
watch(deletableModels, rows => {
  const available = new Set(rows.map(model => model.episode_id))
  selectedModelIds.value = new Set([...selectedModelIds.value].filter(id => available.has(id)))
})
function modelDeletionBlocker(model: Item) {
  const current = installation.value.current
  if (current?.model_id === model.episode_id) return '当前安装'
  if (current?.previous_model_id === model.episode_id) return '回滚版本'
  return ''
}
function setModelSelected(id: string, checked: boolean) {
  const next = new Set(selectedModelIds.value)
  if (checked) next.add(id)
  else next.delete(id)
  selectedModelIds.value = next
}
function selectAllModels() {
  selectedModelIds.value = new Set(deletableModels.value.map(model => model.episode_id))
}
function askModelDelete(rows: Item[]) {
  const entries: ModelDeleteEntry[] = rows.filter(model => !modelDeletionBlocker(model))
    .map(model => ({ id: model.episode_id, status: 'pending' }))
  if (!entries.length) return
  modelDeleteEntries.value = entries
  openPopup('model-delete', entries.length > 1 ? '批量删除模型' : '删除模型版本', '')
}
async function confirmModelDelete() {
  if (!modelDeleteRemaining.value || popupBusy.value) return
  popupBusy.value = true
  popupError.value = ''
  try {
    for (const entry of modelDeleteEntries.value) {
      if (entry.status === 'deleted') continue
      try {
        await api('models/' + entry.id + '/delete', 'POST', {model_id: entry.id, confirm: true})
        entry.status = 'deleted'
        entry.error = undefined
        setModelSelected(entry.id, false)
        if (deployVersion.value === entry.id) deployVersion.value = ''
      } catch (e: any) {
        entry.status = 'failed'
        entry.error = e.message
      }
    }
    await refresh()
    if (!modelDeleteRemaining.value) {
      notice.value = '已删除 ' + modelDeletedCount.value + ' 个模型版本'
      popupBusy.value = false
      closePopup()
    }
  } finally {
    popupBusy.value = false
  }
}
// loss曲线(日志弹窗):原始线+滑动平均趋势线,数据来自已解析的step/loss日志
const lossChart=computed(()=>{
  const ms=metrics.value.filter((m:Item)=>typeof m.loss==='number')
  if(ms.length<2)return null
  const x0=ms[0].step,x1=ms[ms.length-1].step
  let y0=Infinity,y1=-Infinity;for(const m of ms){if(m.loss<y0)y0=m.loss;if(m.loss>y1)y1=m.loss}
  const sx=(v:number)=>10+((v-x0)/((x1-x0)||1))*580,sy=(v:number)=>128-((v-y0)/((y1-y0)||1))*116
  const raw=ms.map(m=>`${sx(m.step).toFixed(1)},${sy(m.loss).toFixed(1)}`).join(' ')
  const w=Math.max(5,Math.floor(ms.length/20))
  const smooth=ms.map((_,i)=>{let s=0,n=0;for(let k=Math.max(0,i-w+1);k<=i;k++){s+=ms[k].loss;n++}return s/n})
  const sm=smooth.map((v,i)=>`${sx(ms[i].step).toFixed(1)},${sy(v).toFixed(1)}`).join(' ')
  return {raw,smooth:sm,min:y0,max:y1,latest:ms[ms.length-1].loss,lastStep:x1}
})
const inferenceTask = ref('')
const popup = ref(''), popupTitle = ref(''), popupScope = ref(''), popupError = ref(''), popupLoading = ref(false), popupBusy = ref(false)
const logJob = ref<Item|null>(null), deletion = ref<Item|null>(null), trash = ref<Item[]>([]), purgeId = ref(''), search = ref(''), category = ref(''), clipPath = ref(''), previewTab = ref('overview'), videoError = ref('')
const recordDate=ref('')
const datasetView = ref<DatasetListKind>('recordings')
const trashDatasetView = ref<DatasetListKind>('recordings')
const datasetViewLabel = (view: DatasetListKind) => view === 'training' ? '训练集' : '录制与观测'
watch(datasetView, () => { recordDate.value=''; category.value='' }, {flush:'sync'})
const directDelete = ref(false), cleanupMode = ref('log'), streamStatus = ref(''), followLog = ref(true), logOutput = ref<HTMLElement|null>(null), lastLogAt = ref('')
let logSource: EventSource|null = null
let popupVersion=0
const terminal = (j:Item) => ['SUCCEEDED','FAILED','CANCELLED','INTERRUPTED','RETRYABLE'].includes(j.state)
const latestStep = computed(()=>metrics.value.at(-1)?.step || 0)
const totalSteps = computed(()=>logJob.value?.spec?.steps || 0)
const stepProgress = computed(()=>totalSteps.value ? Math.min(100,latestStep.value/totalSteps.value*100) : 0)

let timer: ReturnType<typeof setInterval>
const trainers = computed(() => devices.value.filter(x => x.paired && x.role === 'trainer'))
const collectors = computed(() => devices.value.filter(x => x.paired && x.role === 'collector'))
const trainable = computed(() => datasets.value.filter(x => x.category === 'trainable' && hasLeRobotData(x)).sort((a,b)=>(Date.parse(b.created_at)||0)-(Date.parse(a.created_at)||0)))
const officialTrainingData=computed(()=>datasets.value.find(d=>d.episode_id===datasetId.value)?.engine==='onero-official-0.6.1')
const trainingReady=computed(()=>officialTrainingData.value?cap.value.official_ml?.configured:cap.value.train)
watch(officialTrainingData,native=>{if(native&&preset.value==='smolvla')preset.value='act'})
const activeJobs = computed(() => jobs.value.filter(x => ['RUNNING','QUEUED','RECORDING','TRANSFERRING','FINALIZING','WAITING_RECEIVER','PULLING','VERIFYING'].includes(x.state)))
const scopedRole = computed(() => scope.value ? devices.value.find(x => x.device_id === scope.value)?.role : identity.value.role)
const scopedTrainingDatasets = computed(() => scopedDatasets.value.filter(d => datasetListKind(d) === 'training'))
const datasetViewRows = computed(() => datasetView.value === 'training'
  ? scopedTrainingDatasets.value : scopedDatasets.value.filter(d => datasetListKind(d) === 'recordings'))
const visibleDatasets = computed(() => filterDatasets(datasetViewRows.value as Array<Item & {episode_id:string}>,search.value,category.value,recordDate.value))
const dateGroups=computed(()=>datasetDateGroups(visibleDatasets.value))
const dateChoices=computed(()=>datasetDateGroups(datasetViewRows.value as Array<Item & {episode_id:string}>))
const popupDevice = computed(()=>popupScope.value ? devices.value.find(d=>d.device_id===popupScope.value)?.name || popupScope.value : identity.value.name)
const clips = computed(()=>selected.value?.files?.filter((f:Item)=>f.path.endsWith('.mp4')) || [])
const bytes = (n: number) => n == null ? '—' : n >= 1024**3 ? (n/1024**3).toFixed(1)+' GB' : n >= 1024**2 ? (n/1024**2).toFixed(1)+' MB' : n >= 1024 ? (n/1024).toFixed(1)+' KB' : n+' B'
const size = (d: Item) => Number.isFinite(d.storage_bytes)?d.storage_bytes:(d.files||[]).reduce((n:number,f:Item)=>n+f.size,0)
const short = (s: string) => s?.slice(0,12) || '—'
const requestId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('')
async function api(path: string, method='GET', body?: any): Promise<any> {
  const response = await fetch('/api/v1/' + path, { method, headers: { 'Content-Type': 'application/json', ...(method==='POST'?{'X-Idempotency-Key':requestId()}: {}) }, body: body === undefined ? undefined : JSON.stringify(body) })
  const value = await response.json()
  if (!response.ok) { throw Error(typeof value.detail==='string'?value.detail:JSON.stringify(value.detail)) }
  return value
}
function atScope(path: string, device: string) { return device ? `devices/${device}/proxy/${path}` : path }
function scoped(path: string) { return atScope(path,scope.value) }
async function action(fn: () => Promise<any>, message='操作已提交') {
  error.value='';notice.value='';busy.value=true
  try { await fn(); notice.value=message; await refresh() } catch(e: any) { error.value=e.message } finally { busy.value=false }
}
let deviceSnapshot = 0
let appliedDeviceSnapshot = 0
async function refresh() {
  if (serviceRestarting.value) return
  const current=scope.value
  const generation=refreshGeneration
  const deviceRequest=++deviceSnapshot
  try {
    const deviceList=api('devices').then(rows=>{
      if(generation===refreshGeneration && deviceRequest>appliedDeviceSnapshot){
        devices.value=rows
        appliedDeviceSnapshot=deviceRequest
      }
    })
    const snapshot = await Promise.all(['capabilities','datasets','jobs','models','model-installations'].map(x=>api(x)).concat(deviceList))
    if (generation !== refreshGeneration) return
    ;[cap.value,datasets.value,jobs.value,models.value,installation.value] = snapshot
    if(!target.value && trainers.value.length)target.value=trainers.value[0].device_id
    if(current!==scope.value)return
    if(current){const [ds,js]=await Promise.all([api(atScope('datasets',current)),api(atScope('jobs',current))]);if(current===scope.value && generation===refreshGeneration){scopedDatasets.value=ds;scopedJobs.value=js;scopeLoading.value=false}}
    else {scopedDatasets.value=datasets.value;scopedJobs.value=jobs.value;scopeLoading.value=false}
    if(datasetId.value && !trainable.value.some(d=>d.episode_id===datasetId.value))datasetId.value=''
  } catch(e: any) {if(generation===refreshGeneration)error.value=e.message}
}
watch(scope,()=>{recordDate.value='';scopedDatasets.value=[];scopedJobs.value=[];scopeLoading.value=true;void refresh()},{flush:'sync'})
function disconnectLog(){logSource?.close();logSource=null}
function openPopup(kind: string,title: string,device=scope.value){disconnectLog();popupVersion++;popup.value=kind;popupTitle.value=title;popupScope.value=device;popupError.value='';popupLoading.value=false;videoError.value=''}
function closePopup(){if(popupBusy.value)return;disconnectLog();popupVersion++;popup.value='';modelDeleteEntries.value=[];video.value='';selected.value=null;logJob.value=null;log.value='';metrics.value=[]}
function selectClip(){videoError.value='';video.value=clipPath.value&&selected.value ? '/api/v1/'+atScope(`datasets/${selected.value.episode_id}/files/${clipPath.value.split('/').map(encodeURIComponent).join('/')}`,popupScope.value):''}
function inspect(d: Item) {selected.value=d;previewTab.value='overview';openPopup('dataset','数据回看');clipPath.value=clips.value[0]?.path||'';selectClip()}
function sendDataset(d: Item) {return action(()=>api(scoped('transfers'),'POST',{episode_id:d.episode_id,target_device_id:target.value || identity.value.device_id,kind:'dataset'}),'传输任务已创建，源数据保留')}
const picked=ref<Set<string>>(new Set())
const expandedDates=ref<Set<string>>(new Set())
function expandDate(day:string,open:boolean){const next=new Set(expandedDates.value);open?next.add(day):next.delete(day);expandedDates.value=next}
const pickedRows=computed(()=>selectedDatasets(visibleDatasets.value as Array<Item & DatasetChoice>,picked.value))
const allVisiblePicked=computed(()=>visibleDatasets.value.length>0&&pickedRows.value.length===visibleDatasets.value.length)
const batchDeleteRequest=ref<{items:DatasetChoice[],scope:string,device:string,filtered:boolean,mode:'trash'|'purge'}|null>(null)
watch([scope,datasetView,search,category,recordDate],()=>{picked.value=new Set()})
watch([scope,datasetView,search,category,recordDate],()=>{expandedDates.value=search.value.trim()||recordDate.value?new Set(dateGroups.value.map(g=>g.day)):new Set()})
watch(scopedDatasets,rows=>{const ids=new Set(rows.map(d=>d.episode_id));picked.value=new Set([...picked.value].filter(id=>ids.has(id)))})
function askBatchDelete(all=false){
 if(busy.value||scopeLoading.value)return
 const rows=all?visibleDatasets.value:pickedRows.value
 if(!rows.length)return
 batchDeleteRequest.value={items:rows.map(d=>({episode_id:d.episode_id,task:d.task})),scope:scope.value,device:scope.value?devices.value.find(d=>d.device_id===scope.value)?.name||scope.value:identity.value.name,filtered:!!search.value.trim()||!!category.value||!!recordDate.value,mode:'trash'}
}
function batchDeleted(ids:string[]){const removed=new Set(ids);picked.value=new Set([...picked.value].filter(id=>!removed.has(id)));void refresh()}
function askEmptyTrash(){
 const request={items:trash.value.map(d=>({episode_id:d.episode_id,task:d.task})),scope:popupScope.value,device:popupDevice.value,filtered:false,mode:'purge' as const}
 if(!request.items.length)return
 closePopup();batchDeleteRequest.value=request
}
const focusedTransferJob=ref('')
const pullProgress=ref<{show:boolean,done:number,total:number,finished:boolean,ok:number,fail:number}>({show:false,done:0,total:0,finished:false,ok:0,fail:0})
const navTransferBadge=computed(()=>jobs.value.filter(j=>isTransferJob(j)&&taskGroup(j)==='active').length)
const nowTick=ref(Date.now());setInterval(()=>{nowTick.value=Date.now()},1000)
function fmtElapsed(sec:number){if(sec<60)return Math.floor(sec)+' 秒';if(sec<3600)return Math.floor(sec/60)+' 分 '+(Math.floor(sec%60)?Math.floor(sec%60)+' 秒':'');return Math.floor(sec/3600)+' 小时 '+(Math.floor(sec%3600/60)?Math.floor(sec%3600/60)+' 分':'')}
function elapsed(j:Item){const start=j.created_at?new Date(j.created_at).getTime():0;if(!start)return'';const end=terminal(j)&&j.updated_at?new Date(j.updated_at).getTime():nowTick.value;return fmtElapsed(Math.max(0,(end-start)/1000))}
function tTime(j:Item){return j.created_at?new Date(j.created_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'时间未知'}
function openLocalDatasets(view: DatasetListKind, id?: string) {
  datasetView.value = view
  scope.value = ''
  search.value = id || ''
  recordDate.value = ''
  category.value = ''
  tab.value = '数据集'
}
function openTransferData(id?:string) {
  const dataset = datasets.value.find(d => d.episode_id === id)
  openLocalDatasets(dataset ? datasetListKind(dataset) : 'recordings', id)
}
function openTransferPull(){const device=collectors.value.find(d=>d.connection==='online')||collectors.value[0];if(!device){error.value='尚未配对整机，请先在示教工作台的设备配对中连接整机。';return}openRemoteData(device.device_id);search.value='';category.value=''}
async function retryTransfer(j:Item){await action(async()=>{const next=await api(`jobs/${j.id}/retry`,'POST',{});focusedTransferJob.value=next.id},j.kind==='dataset-export'?'新的导出任务已创建':'新的传输任务已创建')}
function togglePick(id: string){const next=new Set(picked.value);next.has(id)?next.delete(id):next.add(id);picked.value=next}
function togglePickAll(){const ids=visibleDatasets.value.map((d:Item)=>d.episode_id);const all=ids.length>0&&ids.every((id:string)=>picked.value.has(id));picked.value=all?new Set():new Set(ids)}
async function deleteDownloaded(j:Item){
 const id=j.spec?.episode_id
 const d=datasets.value.find((x:Item)=>x.episode_id===id)
 if(!d){action(()=>Promise.resolve(),'本地未找到该已下载的数据（可能已删除或正在入库）');return}
 askDelete(d)
}
async function pullPicked(){
 if(!picked.value.size||busy.value)return
 const ids=[...picked.value];busy.value=true;error.value=''
 openPopup('pull-progress','批量取回')
 pullProgress.value={show:false,done:0,total:ids.length,finished:false,ok:0,fail:0}
 let ok=0,fail=0
 try{
  await api('batch-pull','POST',{episode_ids:ids,source_device_id:scope.value})
  ok=ids.length
 }catch(e:any){
  error.value=e.message
  for(let i=0;i<ids.length;i++){
   try{await api(scoped('transfers'),'POST',{episode_id:ids[i],target_device_id:target.value||identity.value.device_id,kind:'dataset'});ok++}
   catch{fail++}
   pullProgress.value={show:false,done:i+1,total:ids.length,finished:i+1>=ids.length,ok,fail}
   await refresh()
  }
 }
 busy.value=false;picked.value=new Set()
 pullProgress.value={show:false,done:ids.length,total:ids.length,finished:true,ok,fail}
}
const deployments=ref<Record<string,string>>({})
const deploymentKey=computed(()=>deployTarget.value+':'+deployVersion.value)
const isOfficial=(x:Item)=>x?.engine==='onero-official-0.6.1'
const ownerLabel=(d:Item)=>{const id=d.owner_device_id||d.recording_device_id;if(!id)return '';if(id===identity.value.device_id)return identity.value.name||'本机';const dev=devices.value.find(x=>x.device_id===id);return dev?.name||short(id)}
const sampleModel=(m:Item)=>String(m.robot_model||'').startsWith('synthetic')||String(m.policy||'').endsWith('smoke')
const modelType=(m:Item)=>{const base=String(m.policy||'').includes('smolvla')?'SmolVLA（语言＋视觉＋动作）':String(m.policy||'').includes('act')?'ACT（动作模仿）':m.policy||'未知类型';return isOfficial(m)?`[官方] ${base}`:base}
const modelTime=(m:Item)=>m.created_at?new Date(m.created_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'时间未知'
const datasetTime=(t?:string)=>t&&Number.isFinite(Date.parse(t))?new Date(t).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hourCycle:'h23',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'}):'时间未知'
const compactTime=(t?:string)=>t?new Date(t).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'—'
// 训练/样例/推理任务的可读标题: 训练任务反查数据集的任务描述,让用户知道当前跑的是哪条数据
const presetName=(v:any)=>v==='smolvla'?'SmolVLA':v==='act'?'ACT 示教训练':v==='act-smoke'?'ACT 样例':'未知策略'
// 模型下拉与训练页同风格:任务名 / 短ID · 策略 · 时间;优先取模型自带的dataset_task,再反查本机数据集
const modelTask=(m:Item)=>m.dataset_task||datasets.value.find(d=>d.episode_id===m.dataset_id)?.task||short(m.dataset_id)
const modelLabel=(m:Item)=>sampleModel(m)?`${isOfficial(m)?'[官方] ':''}环境验收样例（${m.policy==='smolvla'?'SmolVLA':'ACT'}） / ${short(m.episode_id)} · ${compactTime(m.created_at)}`:`${isOfficial(m)?'[官方] ':''}${modelTask(m)} / ${short(m.episode_id)} · ${presetName(m.policy)} · ${compactTime(m.created_at)}`
function jobTitle(j:Item){
  if(j.kind==='dataset-export')return '训练集导出'
  if(['transfer','receive'].includes(j.kind))return j.spec?.kind==='model'?'模型传输':'数据传输'
  if(j.kind==='training'){const d=datasets.value.find(x=>x.episode_id===j.spec?.dataset_id);return `训练 · ${d?.task||short(j.spec?.dataset_id)} · ${presetName(j.spec?.preset)}`}
  if(j.kind==='sample')return `环境验收 · 合成样例 · ${j.spec?.preset==='smolvla'?'SmolVLA':'ACT'}`
  if(j.kind==='inference'){const m=models.value.find(x=>x.episode_id===j.spec?.model_id);return `离线推理 · ${m?modelType(m):short(j.spec?.model_id)}`}
  return j.kind
}
function jobSub(j:Item){
  const base=`${j.kind} / ${short(j.id)}`
  if(j.kind==='training')return `${base} · ${j.spec?.steps||'—'} 步 · 批大小 ${j.spec?.batch_size||'—'}`
  if(j.kind==='inference'&&j.spec?.task)return `${base} · 指令“${j.spec.task}”`
  return base
}
async function inspectDeploymentTarget(){const id=deployTarget.value;remoteInstallation.value={};if(!id)return;try{const v=await api(`devices/${id}/proxy/model-installations`);if(deployTarget.value===id)remoteInstallation.value=v}catch(e:any){if(deployTarget.value===id)remoteInstallation.value={error:e.message}}}
watch(deployTarget,()=>{deployVersion.value='';void inspectDeploymentTarget()})
async function deployModel(m:Item){
 const id=m.episode_id,did=deployTarget.value,key=did+':'+id;if(!did||deployRunning.value||sampleModel(m))return
 deployRunning.value=true
 deployments.value[key]='进行中 · 正在传输模型'
 try{
  const transfer=await api('transfers','POST',{episode_id:id,target_device_id:did,kind:'model'})
  const deadline=Date.now()+600000
  while(true){const j=await api('jobs/'+transfer.id);if(j.state==='SUCCEEDED')break;if(['FAILED','CANCELLED','INTERRUPTED','RETRYABLE'].includes(j.state))throw Error(j.error||j.state);if(Date.now()>deadline)throw Error('传输等待超时，请在传输任务中确认结果后重试部署');await new Promise(r=>setTimeout(r,1500))}
  deployments.value[key]='进行中 · 正在校验并安装'
  await api(`devices/${did}/proxy/model-installations`,'POST',{model_id:id})
  deployments.value[key]='部署完成 · 执行需单独确认';await refresh();await inspectDeploymentTarget()
 }catch(e:any){deployments.value[key]='部署未完成：'+e.message}finally{deployRunning.value=false}
}
function stopJob(j: Item) {return action(()=>api(scoped(`collections/${j.id}/stop`),'POST',{}),'正在保存当前集')}
function updateLog(text:string,reset=false){
  log.value=(reset?text:log.value+text).slice(-50000)
  metrics.value=log.value.split('\n').flatMap(line=>{try{const item=JSON.parse(line);return isTrainingMetric(item)?[item]:[]}catch{return []}}).slice(-1000)
  lastLogAt.value=new Date().toLocaleTimeString()
  if(followLog.value)void nextTick(()=>{if(logOutput.value)logOutput.value.scrollTop=logOutput.value.scrollHeight})
}
function connectLog(){
  disconnectLog()
  if(!logJob.value || popup.value!=='log')return
  const version=popupVersion
  streamStatus.value='正在连接实时日志…'
  logSource=new EventSource('/api/v1/'+atScope(`jobs/${logJob.value.id}/log-stream`,popupScope.value))
  logSource.onopen=()=>{if(version===popupVersion){streamStatus.value='实时连接已建立';popupLoading.value=false;popupError.value=''}}
  for(const kind of ['snapshot','log'])logSource.addEventListener(kind,(e)=>{if(version===popupVersion)updateLog(JSON.parse((e as MessageEvent).data).text,kind==='snapshot')})
  logSource.addEventListener('state',(e)=>{if(version===popupVersion){logJob.value={...logJob.value,...JSON.parse((e as MessageEvent).data)};void refresh()}})
  logSource.addEventListener('end',(e)=>{if(version===popupVersion){const end=JSON.parse((e as MessageEvent).data);streamStatus.value=end.deleted?'任务已删除':'任务已结束，日志接收完毕';disconnectLog()}})
  logSource.onerror=()=>{if(version===popupVersion){streamStatus.value='连接中断，正在自动重连…';popupLoading.value=false}}
}
function reloadLog(){connectLog()}
function gotoTransferLog(j:Item){tab.value='传输';focusedTransferJob.value=j.id;void refresh()}
const logJobLive=computed(()=>logJob.value?(jobs.value.find((x:Item)=>x.id===logJob.value!.id)||logJob.value):null)
function showLog(j:Item){log.value='';metrics.value=[];logJob.value=j;followLog.value=true;lastLogAt.value='';openPopup('log','任务日志与训练指标','');popupLoading.value=true;connectLog()}
watch(datasetId,async()=>{advice.value=null;if(!datasetId.value)return;try{advice.value=await api(`datasets/${datasetId.value}/training-advice`)}catch{/*无推荐时静默,不阻断训练*/}},{immediate:true})
async function startTraining(){
  await action(async()=>{const j=await api('training-jobs','POST',{dataset_id:datasetId.value,preset:preset.value,steps:steps.value,batch_size:batchSize.value});showLog(j)},'训练任务已创建，日志实时更新')
}
function askJobCleanup(j:Item,mode='record'){logJob.value=j;cleanupMode.value=mode;openPopup('job-delete',mode==='log'?'清空任务日志':j.kind==='training'?'删除训练任务':'删除任务记录','')}
async function cleanJob(){
  if(!logJob.value)return
  const job=logJob.value
  popupBusy.value=true;popupError.value=''
  try{
    await api(`jobs/${job.id}/${cleanupMode.value==='record'?'delete':'clear-log'}`,'POST',{confirm:true,job_id:job.id})
    notice.value=cleanupMode.value==='record'?'任务记录和临时文件已删除，数据集与模型保留':'任务日志已清空'
    await refresh();popupBusy.value=false
    if(cleanupMode.value==='record')closePopup();else showLog(job)
  }catch(e:any){popupError.value=e.message}finally{popupBusy.value=false}
}
function showResult(j: Item){logJob.value=j;openPopup('result','推理结果与动作序列','')}
function downloadLog(){const url=URL.createObjectURL(new Blob([log.value],{type:'text/plain;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download=`${logJob.value?.id||'task'}.log`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
async function askDelete(d: Item){
  selected.value=d;deletion.value=null;directDelete.value=false;openPopup('delete','删除数据集');popupLoading.value=true;const version=popupVersion
  try{const info=await api(atScope(`datasets/${d.episode_id}/deletion-check`,popupScope.value));if(version===popupVersion)deletion.value=info}
  catch(e:any){if(version===popupVersion)popupError.value=e.message}finally{if(version===popupVersion)popupLoading.value=false}
}
async function loadTrash(version=popupVersion) {
  const rows: Item[] = await api(atScope('dataset-trash',popupScope.value))
  if (version === popupVersion) trash.value = rows.filter(row => datasetListKind(row.manifest || {}) === trashDatasetView.value)
}
async function showTrash() {
  trash.value = []
  selected.value = null
  trashDatasetView.value = datasetView.value
  openPopup('trash', datasetViewLabel(trashDatasetView.value) + '回收站')
  popupLoading.value = true
  const version = popupVersion
  try { await loadTrash(version) }
  catch (e: any) { if (version === popupVersion) popupError.value = e.message }
  finally { if (version === popupVersion) popupLoading.value = false }
}
async function mutateDataset(kind: string, info: Item){
  popupBusy.value=true;popupError.value=''
  try{
    await api(atScope(`datasets/${info.episode_id}/${kind}`,popupScope.value),'POST',{confirm:true,manifest_hash:info.manifest_hash,...(['purge','delete-permanently'].includes(kind)?{episode_id:kind==='purge'?purgeId.value:info.episode_id}:{})})
    notice.value=kind==='trash'?'已移入当前设备回收站，可恢复；其他设备副本保留':kind==='restore'?'数据已恢复':'当前设备数据已永久删除'
    await refresh()
    if(['trash','delete-permanently'].includes(kind)){popupBusy.value=false;closePopup()}else{popup.value='trash';popupTitle.value=datasetViewLabel(trashDatasetView.value)+'回收站';await loadTrash()}
  }catch(e:any){popupError.value=e.message}finally{popupBusy.value=false}
}
function askPurge(info: Item){deletion.value=info;purgeId.value='';const device=popupScope.value;openPopup('purge','永久删除数据集',device)}
onMounted(async()=>{try{identity.value=await api('identity');tab.value=identity.value.role==='trainer'?'示教':'总览';await refresh()}catch(e:any){error.value=e.message}timer=setInterval(()=>{void refresh()},3000)})
onUnmounted(()=>{clearInterval(timer);disconnectLog()})
</script>

<template>
  <div class="shell">
    <aside class="sidebar"><div class="brand"><span class="brand-icon">XR</span><div>具身智能<small>H1 LEARNING PLATFORM</small></div></div><div class="node"><span class="dot"></span>{{identity.role==='collector'?'采集端 / COLLECTOR':'训练端 / TRAINER'}}<small>{{identity.name}}</small></div><nav><button v-for="(t,i) in tabs" :key="t" :class="{active:tab===t}" @click="tab=t;if(t==='设置')action(async()=>settings=await api('settings'),'')"><span class="nav-index">0{{i+1}}</span>{{labels[t]||t}}<span v-if="t==='传输'&&navTransferBadge" class="nav-badge">{{navTransferBadge}}</span><span v-if="tab===t">↗</span></button></nav>
      <div class="sidebar-controls">
        <button type="button" class="sidebar-restart" :disabled="serviceRestarting || !identity.device_id" @click="restartDialog = true">重启服务</button>
        <div class="sidebar-foot">示教 · 数据 · 训练 · 模型<br><small>v{{identity.version}} / {{short(identity.device_id)}}</small></div>
      </div>
    </aside>
    <main><header><span>WORKSPACE / {{labels[tab]||tab}}</span><div><span class="dot"></span>平台在线 <button class="text-button" @click="tab='传输'">传输任务 {{activeJobs.filter(j=>['transfer','receive','dataset-export'].includes(j.kind)).length||''}}</button><button class="text-button" @click="refresh">刷新 ↻</button></div></header><div class="title-row"><div><div class="eyebrow">XR H1 · {{(identity.role || 'device').toUpperCase()}}</div><h1>{{labels[tab]||tab}}</h1></div><span class="pill">{{cap.url || identity.url}}</span></div><div v-if="error" class="banner error" role="alert">{{error}}<button @click="error=''">×</button></div><div v-if="notice" class="banner success">{{notice}}</div>
      <div v-if="activeFollow" class="global-session" role="status"><span>跟随会话进行中 · {{activeFollow.spec.purpose==='debug'?'调试':'采集素材'}} · {{activeFollow.spec.task}}</span><button class="secondary" @click="tab=activeFollow.spec.source==='leader'?'示教':'模型'">{{activeFollow.spec.source==='leader'?'返回工作台':'返回策略试跑'}}</button><button class="danger" @click="stopFollow">停止跟随</button></div>
      <OfficialWorkflowPanel v-show="tab==='示教'" :name="identity.name" :role="identity.role" :collectors="collectors" @saved="refresh"/>
      <OfficialPolicyPanel v-show="tab==='模型'"/>
      <details v-if="identity.role==='trainer'" v-show="['示教','设备','诊断'].includes(tab)" class="panel"><summary>兼容：原示教维护与诊断</summary><LeaderPage :role="identity.role" :view="tab==='设备'?'devices':tab==='诊断'?'diagnostics':'workspace'" @data="openRemoteData"/></details>
      <RobotMonitor v-if="identity.role==='collector'" :compact="tab!=='总览'"/>
      <template v-if="tab==='总览'">

        <div class="stats"><article><small>已配对设备</small><strong>{{devices.filter(x=>x.paired).length}}</strong><span>局域网协作</span></article><article><small>本机数据集</small><strong>{{datasets.length}}</strong><span>{{trainable.length}} 个可训练</span></article><article><small>活动任务</small><strong>{{activeJobs.length}}</strong><span>后台持续运行</span></article><article><small>可用空间</small><strong class="smaller">{{bytes(cap.storage?.free)}}</strong><span>原始数据默认保留</span></article></div>
        <section class="panel"><div class="section-title"><h3>环境状态</h3><span class="pill">{{cap.ml?.ready?(identity.role==='collector'?'采集环境已就绪':'训练环境已就绪'):'环境待验证'}}</span></div><p>{{cap.ml?.device==='cuda' ? 'GPU · '+cap.ml.gpu : cap.ml?.ready ? (identity.role==='collector'?'CPU 数据环境':'CPU 训练 · '+(cap.ml.threads || 4)+' 线程') : '计算环境待验证'}}</p><pre v-if="cap.ml?.error">{{cap.ml.error}}</pre><p class="muted">{{cap.capture_limit}}</p><div class="note">专家示教片段在PC取回并质检导出后用于训练；仅观测记录和合成样例单独标记。</div></section>
      </template>
      <template v-if="tab==='设备'||(tab==='示教'&&identity.role==='trainer')"><details class="panel" :open="identity.role==='collector'"><summary>整机设备配对与连接管理</summary>
        <section class="panel"><div class="section-title"><h3>发现与配对</h3><button @click="action(async()=>{pairing=(await api('pairing-code','POST',{})).code},'配对码 5 分钟有效，单次使用')">生成本机配对码</button></div><code v-if="pairing" class="pair-code">{{pairing}}</code><p class="muted">在目标设备生成配对码，然后在这里连接。发现不等于已配对。</p><form class="form-row" @submit.prevent="action(()=>api('pairings','POST',{url:pairUrl,code:pairCode}),'设备配对成功')"><label>设备地址<input v-model="pairUrl" placeholder="http://192.168.5.47:8092" required></label><label>目标设备配对码<input v-model="pairCode" placeholder="从目标网页复制" required></label><button :disabled="busy">配对设备 ↗</button></form></section>
        <div class="device-grid">
          <article v-for="d in devices" :key="d.device_id" class="panel">
            <div class="section-title">
              <span class="pill">{{d.role==='collector'?'采集端':'训练端'}}</span>
              <span>{{d.paired?(d.connection==='online'?'● 在线':'○ 离线/异常'):'待配对'}}</span>
            </div>
            <h3>{{d.name}}</h3>
            <p v-if="d.address_state==='last-known'" class="muted">上次地址 {{d.url}}</p>
            <p v-else>{{d.url}}</p>
            <small class="muted">{{short(d.device_id)}} · {{d.paired?'身份已验证':'等待配对验证'}}</small>
            <p v-if="d.identity_conflict" class="error">发现同一设备 ID 使用了不同的证书。</p>
            <p v-if="d.link==='receiver-pull'" class="muted">PC 主动接收连接正常；主动访问 PC 受网络限制。</p>
            <p v-else-if="d.error" class="error">{{d.error}}</p>
            <button v-if="!d.paired" class="secondary" @click="pairUrl=d.url">填写配对地址</button>
            <template v-else>
              <button @click="openRemoteData(d.device_id)" :disabled="d.role!=='collector'||d.address_state==='last-known'">查看整机数据</button>
              <button v-if="identity.role==='collector'&&d.role==='trainer'" class="secondary" @click="action(()=>api(`devices/${d.device_id}/allow-rsync`,'POST',{}),'已允许该训练端免密传输(rsync)')">允许免密传输</button>
              <button v-if="identity.role==='trainer'&&d.role==='collector'" class="secondary" @click="action(()=>api(`devices/${d.device_id}/proxy/devices/${identity.device_id}/allow-rsync`,'POST',{}),'免密通道已开通：批量取回将自动走rsync')">开通免密传输(rsync)</button>
            </template>
          </article>
          <p v-if="!devices.length" class="empty">正在发现局域网设备。也可以填写地址配对。</p>
        </div>
      </details></template>
      <template v-if="tab==='采集' || tab==='数据集'">
        <section class="toolbar"><label>当前设备<select v-model="scope"><option value="">本机 · {{identity.name}}</option><option v-for="d in collectors" :value="d.device_id">{{d.name}}</option></select></label><button class="secondary" v-if="identity.role==='collector'||scope" @click="tab=tab==='采集'?'数据集':'采集'">{{tab==='采集'?'返回数据中心':'新建仅观测记录'}}</button></section>
        <section v-if="tab==='采集'" class="panel"><h3>创建观测记录</h3><p class="muted">采集图像和双臂反馈，不驱动机器人。网页关闭后任务继续。</p><form @submit.prevent="action(()=>api(scoped('collections'),'POST',{task,cameras,fps,duration_s:duration}),'录制已开始')"><label>任务描述<input v-model="task" required maxlength="500"></label><div class="form-row"><label>持续时间（秒）<input type="number" v-model.number="duration" min="1" max="3600"></label><label>采样频率（Hz）<input type="number" v-model.number="fps" min="1" max="5"></label></div><div class="checks"><label v-for="c in ['left','right','head']"><input type="checkbox" :value="c" v-model="cameras">{{c==='left'?'左侧相机':c==='right'?'右侧相机':'头部相机'}}</label></div><button :disabled="busy || scopeLoading || scopedRole!=='collector' || !cameras.length">开始采集 ●</button></form><div v-for="j in scopedJobs.filter(x=>x.kind==='collection'&&['RECORDING','QUEUED','FINALIZING'].includes(x.state))" class="task-row"><span>{{j.state}} · {{j.samples||0}} 帧</span><button @click="stopJob(j)">结束并保存</button><button class="secondary" @click="action(()=>api(scoped(`collections/${j.id}/discard`),'POST',{}),'当前集已废弃')">废弃当前集</button></div></section>
        <section class="panel">
          <div class="section-title"><h3>数据记录</h3><label v-if="identity.role==='collector'"><select v-model="target"><option value="">选择训练端</option><option v-for="d in trainers" :value="d.device_id">{{d.name}}</option></select></label></div>
          <div class="dataset-view-switch" role="group" aria-label="数据类型">
            <button type="button" :class="{secondary:datasetView!=='recordings'}" :aria-pressed="datasetView==='recordings'" @click="datasetView='recordings'">录制与观测（{{scopedDatasets.length-scopedTrainingDatasets.length}}）</button>
            <button type="button" :class="{secondary:datasetView!=='training'}" :aria-pressed="datasetView==='training'" @click="datasetView='training'">训练集（{{scopedTrainingDatasets.length}}）</button>
          </div>
          <div class="dataset-filters"><label>搜索记录<input v-model="search" placeholder="任务名称、日期、时间或数据 ID" type="search"></label><label>录制 / 生成日期<select v-model="recordDate"><option value="">全部日期</option><option v-for="g in dateChoices" :key="g.day" :value="g.day">{{g.label}} · {{g.items.length}} 个包</option></select></label><label v-if="datasetView==='recordings'">数据类别<select v-model="category"><option value="">全部类别</option><option value="observation-only">仅观测</option><option value="trainable">可训练</option></select></label><button class="secondary" :disabled="busy||scopeLoading" @click="showTrash">回收站</button></div>
          <div class="dataset-bulk-toolbar">
            <div class="dataset-selection"><button class="secondary" :disabled="busy||scopeLoading||!visibleDatasets.length" @click="togglePickAll">{{allVisiblePicked?'取消全选':'全选'}}（{{visibleDatasets.length}}）</button><span>已选 {{pickedRows.length}} 条</span></div>
            <div class="dataset-bulk-actions"><button v-if="identity.role==='trainer'&&scope&&scopedRole==='collector'" :disabled="busy||scopeLoading||!pickedRows.length" @click="pullPicked">取回选中（{{pickedRows.length}}）↗</button><button class="danger-outline" :disabled="busy||scopeLoading||!pickedRows.length" @click="askBatchDelete()">删除选中（{{pickedRows.length}}）</button><button class="danger-outline" :disabled="busy||scopeLoading||!visibleDatasets.length" @click="askBatchDelete(true)">删除全部（{{visibleDatasets.length}}）</button></div>
          </div>
          <p class="muted small">{{visibleDatasets.length}} / {{datasetViewRows.length}} 条{{datasetViewLabel(datasetView)}} · 当前列表 {{bytes(visibleDatasets.reduce((n,d)=>n+size(d),0))}} · 按北京时间分组 · 新记录在前<br>全选和删除全部仅作用于当前列表的筛选结果。</p>
          <div v-if="dateGroups.length" class="record-display-tools"><span>{{dateGroups.length}} 个日期 · 折叠不影响已选记录</span><div><button class="secondary" type="button" @click="expandedDates=new Set(dateGroups.map(g=>g.day))">展开全部日期</button><button class="secondary" type="button" @click="expandedDates=new Set()">收起全部日期</button></div></div>
          <RecordGroup v-for="g in dateGroups" :key="g.day" :title="g.label" :count="g.items.length" :selected="g.items.filter(d=>picked.has(d.episode_id)).length" :expanded="expandedDates.has(g.day)" :disabled="busy||scopeLoading" select-label="全选当天" clear-label="取消选择当天" @expand="open=>expandDate(g.day,open)" @select="picked=toggleDatasetGroup(g.items,picked)">
          <div v-for="d in g.items" :key="d.episode_id" class="data-row"><input type="checkbox" :aria-label="'选择 '+(d.task||d.episode_id)+' '+short(d.episode_id)" :disabled="busy||scopeLoading" :checked="picked.has(d.episode_id)" @change="togglePick(d.episode_id)"><div class="data-record-main"><strong>{{d.task || d.episode_id}}</strong><time class="dataset-record-time" :datetime="recordTime(d)?.iso" :title="datasetDateTime(d)+' · 北京时间'">{{recordTime(d)?.field==='ended_at'?'结束时间':recordTime(d)?.field==='saved_at'?'保存时间':d.source_kind==='h1-follow'?'录制时间':'创建时间'}} {{recordTime(d)?.clock||'未知'}}</time><small>{{short(d.episode_id)}} · {{d.samples??0}} 帧 · {{bytes(size(d))}}{{ownerLabel(d)?' · 主机 '+ownerLabel(d):''}}</small></div><span class="pill">{{isOfficial(d)?'官方 LeRobot':datasetListKind(d)==='training'?'传统训练集':d.source_kind==='h1-follow'?'整机动作片段':d.source_kind==='leader'?'示教输入':'观测 / 样例'}}</span><div class="data-record-actions"><button class="secondary" @click="inspect(d)">回看</button><button v-if="scopedRole==='collector'" :disabled="busy || (!scope&&!target)" @click="sendDataset(d)">{{identity.role==='trainer'&&scope?'取回PC':'发送到PC'}} ↗</button><button class="danger-outline" :disabled="busy" @click="askDelete(d)">删除</button></div></div>
          </RecordGroup>
          <p v-if="scopeLoading" class="empty" role="status">正在读取所选设备的数据…</p><p v-else-if="!visibleDatasets.length" class="empty">{{datasetViewRows.length?'没有符合筛选条件的记录。':datasetView==='training'?'还没有导出的训练集。':'还没有封存的录制与观测。'}}</p>
        </section>
        <DemonstrationExportPanel :records="datasets" @refresh="refresh" v-if="tab==='数据集'&&identity.role==='trainer'" @train="(id:string)=>{datasetId=id;tab='训练';refresh()}" @launched="gotoTransferLog"/>
      </template>
      <TransferTaskPanel v-if="tab==='传输'" :jobs="jobs" :datasets="datasets" :models="models" :devices="devices" :busy="busy" :now="nowTick" :focus-job-id="focusedTransferJob" :loading="!cap.device_id" @log="showLog" @retry="retryTransfer" @cancel="j=>action(()=>api(`jobs/${j.id}/cancel`,'POST',{}),'取消请求已提交，等待后台确认')" @remove="j=>askJobCleanup(j,'record')" @train="id=>{datasetId=id;tab='训练'}" @data="openTransferData" @pull="openTransferPull" @created="gotoTransferLog" @refresh="refresh"/>
      <template v-if="tab==='训练'"><section class="panel"><div class="section-title"><h3>训练任务</h3><button type="button" class="secondary" @click="openLocalDatasets('training')">管理训练集</button></div><p v-if="officialTrainingData" class="note">官方原生 ACT 训练 · 数据和检查点保留官方格式。运行设备：{{cap.official_ml?.device||'待配置'}}；{{cap.official_ml?.configured?'已配置独立训练环境，启动时核验版本':'请先配置官方训练环境'}}。</p><p v-else class="muted">自动选择训练设备：CUDA 可用时使用 GPU，否则使用 CPU。当前：{{cap.ml?.device==='cuda'?'GPU':cap.train?'CPU':'环境待验证'}}。仅可训练数据可启动任务。</p><form @submit.prevent="startTraining"><label>训练数据<select v-model="datasetId" required><option value="">选择可训练数据</option><option v-for="d in trainable" :key="d.episode_id" :value="d.episode_id">{{d.engine==='onero-official-0.6.1'?'[官方] ':''}}{{d.task || '未命名训练集'}} · {{datasetTime(d.created_at)}} / {{short(d.episode_id)}}</option></select></label><div class="form-row"><label>策略<select v-model="preset"><option value="act">ACT 示教训练</option><option v-if="!officialTrainingData" value="smolvla">SmolVLA（语言＋视觉＋动作）</option><option v-if="officialTrainingData" value="act-smoke">ACT 短任务验收</option></select></label><label>训练步数<input v-model.number="steps" type="number" min="1" max="100000"></label><label>批大小<input v-model.number="batchSize" type="number" min="1" max="8"></label></div><div v-if="advice?.available" class="note" role="note"><strong>推荐方案：批大小 {{advice.batch_size}} · 训练步数 {{advice.steps}}</strong> <button class="secondary" type="button" @click="batchSize=advice!.batch_size;steps=advice!.steps">采用推荐值</button><ul style="margin:6px 0 0"><li v-for="r in advice.reasons" style="margin:2px 0">{{r}}</li></ul></div><div v-else-if="advice&&!advice.available&&datasetId" class="note">{{advice.reason}}</div><button :disabled="busy || !trainingReady || !datasetId">启动训练 ↗</button></form></section><section class="panel"><div v-for="j in jobs.filter(x=>['training','sample','inference'].includes(x.kind))" class="job"><div class="section-title"><strong>{{jobTitle(j)}}</strong><span class="pill">{{j.state}}</span></div><small class="muted">{{jobSub(j)}} · {{tTime(j)}} · {{terminal(j)?'耗时':'已进行'}} {{elapsed(j)}}</small><p v-if="j.error" class="error">{{j.error}}</p><button v-if="j.result" class="secondary" @click="showResult(j)">{{j.kind==='training'?'查看评估结果':'查看推理结果'}}</button><button class="secondary" @click="showLog(j)">查看日志</button><button class="secondary" :disabled="busy || !terminal(j)" @click="askJobCleanup(j,'log')">清空日志</button><button class="danger-outline" :disabled="busy || !terminal(j)" :title="terminal(j)?'删除记录及任务工作目录':'请先取消任务，等待结束后再删除'" @click="askJobCleanup(j,'record')">{{j.kind==='training'?'删除训练':'删除记录'}}</button><button v-if="['RUNNING','QUEUED','VALIDATING'].includes(j.state)" class="secondary" @click="action(()=>api(`jobs/${j.id}/cancel`,'POST',{}))">取消任务</button></div></section></template>
      <template v-if="tab==='模型'">
        <section v-if="identity.role==='trainer'" class="panel deploy-panel">
          <div class="section-title"><h3>部署模型到整机</h3><span class="pill">选择整机 → 选择版本 → 部署</span></div>
          <p class="muted">把训练好的模型传到指定整机并校验安装。部署完成后不会自动运行机械臂。</p>
          <div class="form-row"><label>1. 目标整机<select v-model="deployTarget" :disabled="deployRunning"><option value="">请选择已配对整机</option><option v-for="d in collectors" :key="d.device_id" :value="d.device_id">{{d.name}} · {{d.url}}</option></select></label><label>2. 模型版本<select v-model="deployVersion" :disabled="!deployTarget||deployRunning"><option value="">{{deployTarget?'请选择训练好的模型版本':'请先选择整机'}}</option><option v-for="m in models" :key="m.episode_id" :value="m.episode_id" :disabled="sampleModel(m)">{{modelLabel(m)}}</option></select></label></div>
          <p v-if="deployTarget" class="muted small">该整机当前安装：{{remoteInstallation.current?.model_id?short(remoteInstallation.current.model_id):remoteInstallation.error?'读取失败：'+remoteInstallation.error:'尚无已安装模型'}}</p>
          <div v-if="chosenModel" class="note"><strong>{{modelLabel(chosenModel)}}</strong><p>完整模型 ID：{{chosenModel.episode_id}} · 适用机器人：{{chosenModel.robot_model||'由安装时校验'}}</p></div>
          <button :disabled="deployRunning||!deployTarget||!chosenModel||sampleModel(chosenModel)" @click="deployModel(chosenModel!)">{{deployRunning?'部署中…':'3. 部署所选版本'}}</button>
          <p v-if="deployments[deploymentKey]" :class="deployments[deploymentKey].startsWith('部署未完成')?'error':'muted'" role="status">{{deployments[deploymentKey]}}</p>
          <p v-if="!models.length" class="muted">暂无模型，请先在训练页完成训练。</p><p v-else-if="models.every(sampleModel)" class="muted">当前只有环境验收样例，请用真实示教数据训练后再部署。</p>
        </section>
        <section v-else class="panel"><h3>本机模型安装</h3><p>选择已接收的模型版本，校验后安装到本机。</p><label>模型版本<select v-model="deployVersion"><option value="">请选择模型版本</option><option v-for="m in models" :key="m.episode_id" :value="m.episode_id" :disabled="sampleModel(m)">{{modelLabel(m)}}</option></select></label><button :disabled="busy||!chosenModel||sampleModel(chosenModel)" @click="action(()=>api('model-installations','POST',{model_id:deployVersion}),'模型安装完成，运行需单独确认')">检查并安装所选版本</button><p v-if="installation.current">当前安装：{{short(installation.current.model_id)}}</p><button v-if="installation.current?.previous_model_id" class="secondary" :disabled="busy" @click="action(()=>api('model-installations/rollback','POST',{}),'已回滚上一模型版本')">回滚上一版本</button></section>
        <PolicyRunPanel/>
        <section class="panel">
          <div class="section-title"><h3>已有模型版本</h3><span class="muted">{{models.length}} 个版本</span></div>
          <div v-if="models.length" class="form-row model-selection">
            <button class="secondary" :disabled="busy || selectedModels.length===deletableModels.length" @click="selectAllModels">全选</button>
            <button class="secondary" :disabled="busy || !selectedModels.length" @click="selectedModelIds=new Set()">全不选</button>
            <button class="danger-outline" :disabled="busy || !selectedModels.length" @click="askModelDelete(selectedModels)">删除所选</button>
            <span class="muted">已选 {{selectedModels.length}} 个</span>
          </div>
          <div v-if="models.length" class="model-table">
            <table>
              <thead><tr><th>选择</th><th>版本</th><th>类型</th><th>训练时间</th><th>来源数据</th><th>用途</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="m in models" :key="m.episode_id" :class="{'selected-model':m.episode_id===deployVersion}">
                  <td><input type="checkbox" :aria-label="'选择模型 '+short(m.episode_id)" :checked="selectedModelIds.has(m.episode_id)" :disabled="busy || !!modelDeletionBlocker(m)" @change="setModelSelected(m.episode_id, ($event.target as HTMLInputElement).checked)"></td>
                  <td>{{short(m.episode_id)}}</td><td>{{modelType(m)}}</td><td>{{modelTime(m)}}</td>
                  <td>{{datasets.find(d=>d.episode_id===m.dataset_id)?.task||short(m.dataset_id)}}</td>
                  <td>{{sampleModel(m)?'环境验收样例':'训练模型'}}</td>
                  <td><span v-if="modelDeletionBlocker(m)" class="muted">{{modelDeletionBlocker(m)}}</span><button v-else class="danger-outline" :disabled="busy" @click="askModelDelete([m])">删除</button></td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="empty">训练完成后，模型版本会出现在这里。</p>
        </section>
        <details v-if="identity.role==='trainer'" class="panel" :open="activeFollow?.spec.source==='policy'"><summary>高级：模型输出检查与策略测试</summary><p class="muted">离线推理只生成动作结果；策略试跑用于检查模型能否完成任务，真机模式会驱动机械臂，需要单独确认。日常部署无需操作这里。</p><div class="form-row"><label>离线检查指令（ACT可留空）<input v-model="inferenceTask" maxlength="500"></label><button :disabled="busy||!chosenModel||(chosenModel.policy==='smolvla'&&!inferenceTask)" @click="action(()=>api('inference-jobs','POST',{model_id:deployVersion,task:inferenceTask||chosenModel?.dataset_task||'示教动作检查'}),'离线推理已提交，可在训练页查看结果')">检查所选模型的离线输出</button></div></details>
      </template>
      <template v-if="tab==='设置'"><section class="panel"><h3>设备与运行配置</h3><pre>{{JSON.stringify(settings,null,2)}}</pre><div class="note">角色、地址与目录由部署配置管理。凭据和原始数据仅存本机；未提供远程 shell。重启本服务由 systemd 自动拉回，凭据与数据不受影响。</div></section></template>
      <footer>XR H1 LEARNING PLATFORM <span>观测可追溯 · 传输可校验 · 模型可回滚</span></footer>
    </main>
    <Modal v-if="restartDialog" title="重启服务" compact :busy="serviceRestarting" @close="restartDialog = false">
      <p v-if="serviceRestarting" role="status">正在重启并等待服务恢复…</p>
      <template v-else>
        <p>是否重启当前服务「{{ identity.name }}」？</p>
        <p class="muted">页面会短暂断开，进行中的任务可能中断。</p>
      </template>
      <template #footer>
        <button type="button" class="secondary" :disabled="serviceRestarting" @click="restartDialog = false">取消</button>
        <button type="button" :disabled="serviceRestarting" @click="restartService">确认重启</button>
      </template>
    </Modal>
    <DatasetBatchDelete v-if="batchDeleteRequest" :items="batchDeleteRequest.items" :scope="batchDeleteRequest.scope" :device="batchDeleteRequest.device" :filtered="batchDeleteRequest.filtered" :mode="batchDeleteRequest.mode" @close="batchDeleteRequest=null" @deleted="batchDeleted" />
    <Modal v-if="popup" :key="popup" :title="popupTitle" :busy="popupBusy" :compact="['delete','purge','job-delete','model-delete'].includes(popup)" @close="closePopup">
      <p class="modal-context">设备：{{popupDevice}}<template v-if="selected"> · {{selected.episode_id}}</template><template v-else-if="logJob"> · {{logJob.id}}</template></p>
      <div v-if="popupError" class="banner error" role="alert">{{popupError}}</div>
      <p v-if="popupLoading" role="status">正在加载…</p>
      <template v-if="popup==='dataset' && selected">
        <h3>{{selected.task || selected.episode_id}}</h3><div class="preview-stats"><span>{{selected.samples || 0}} 帧</span><span>{{selected.fps || '—'}} Hz</span><span>{{bytes(size(selected))}}</span><span>{{selected.category==='trainable'?'可训练':'仅观测'}}</span></div>
        <label v-if="clips.length>1">回看相机<select v-model="clipPath" @change="selectClip"><option v-for="c in clips" :value="c.path">{{c.path}}</option></select></label>
        <video v-if="video" :key="video" :src="video" controls preload="metadata" aria-label="数据集视频回看" @error="videoError='视频读取失败，请检查设备连接后重新打开回看。'"></video><p v-if="videoError" class="error">{{videoError}}</p><p v-if="!clips.length" class="note">此记录不含视频，可查看质量报告与文件清单。</p>
        <div class="preview-tabs"><button v-for="(label,key) in {overview:'记录概览',quality:'质量报告',files:'文件清单'}" :class="previewTab===key?'':'secondary'" @click="previewTab=String(key)">{{label}}</button></div>
        <pre v-if="previewTab==='quality'">{{JSON.stringify(selected.quality || {说明:'此记录尚无独立质量报告'},null,2)}}</pre>
        <table v-else-if="previewTab==='files'"><thead><tr><th>文件</th><th>大小</th></tr></thead><tbody><tr v-for="f in selected.files"><td class="wrap">{{f.path}}</td><td>{{bytes(f.size)}}</td></tr></tbody></table>
        <dl v-else class="record-info"><dt>完整 ID</dt><dd>{{selected.episode_id}}</dd><dt>记录时间</dt><dd>{{datasetDateTime(selected as any)}} · 北京时间</dd><dt>文件数</dt><dd>{{selected.files?.length??selected.storage_files??0}}</dd><dt>来源</dt><dd>{{selected.provenance || selected.robot_model || 'H1 观测采集'}}</dd></dl>
      </template>
      <template v-if="popup==='log' && logJob">
        <p class="muted small" style="margin:0 0 8px">{{jobSub(logJob)}}</p>
        <div class="section-title"><strong>{{jobTitle(logJob)}}</strong><span class="pill">{{logJob.state}}</span><span role="status">{{streamStatus}}</span><button class="secondary" @click="reloadLog">重新连接</button><button class="secondary" :disabled="!log" @click="downloadLog">下载日志</button><button class="secondary" :disabled="!terminal(logJob)" @click="askJobCleanup(logJob,'log')">清空日志</button><button class="danger-outline" :disabled="!terminal(logJob)" @click="askJobCleanup(logJob,'record')">{{logJob.kind==='training'?'删除训练':'删除记录'}}</button></div>
        <div class="training-status"><strong v-if="totalSteps">{{latestStep}} / {{totalSteps}} 步 · {{terminal(logJob)?'耗时':'已进行'}} {{elapsed(logJobLive!)}}</strong><strong v-else>{{logJobLive!.state}} · {{terminal(logJob)?'耗时':'已进行'}} {{elapsed(logJobLive!)}}</strong><span>{{logJobLive!.note || (!terminal(logJob)&&!latestStep?'正在准备环境、加载数据或模型，日志到达后立即显示':terminal(logJob)?'后台任务已结束':'训练进行中')}}<template v-if="lastLogAt"> · 最新日志 {{lastLogAt}}</template></span><button v-if="logJobLive!.kind==='dataset-export'&&logJobLive!.state==='SUCCEEDED'&&logJobLive!.dataset_id" @click="closePopup();datasetId=logJobLive!.dataset_id;tab='训练';refresh()">使用此数据训练 →</button></div>
        <progress v-if="totalSteps && latestStep" :value="stepProgress" max="100" aria-label="训练步数进度"></progress><progress v-else-if="!terminal(logJob)" aria-label="正在准备任务"></progress>
        <label class="inline-check"><input v-model="followLog" type="checkbox" @change="updateLog('')">自动滚动到最新日志</label><p class="muted small">实时增量接收 · 窗口保留最后 50,000 字符 · 关闭窗口不停止任务</p>
        <svg v-if="lossChart" class="loss-chart" viewBox="0 0 600 140" preserveAspectRatio="none" role="img" aria-label="训练loss曲线"><polyline :points="lossChart.raw" fill="none" stroke="#7aa6c2" stroke-width="1" opacity="0.5"/><polyline :points="lossChart.smooth" fill="none" stroke="#1a7f5a" stroke-width="2"/></svg><p v-if="lossChart" class="muted small" style="margin:4px 0 10px">loss 曲线 · 范围 {{lossChart.min.toFixed(4)}} ~ {{lossChart.max.toFixed(4)}} · 最新 {{lossChart.latest.toFixed(4)}}（step {{lossChart.lastStep}}）· 绿线为平滑趋势</p>
        <table v-if="metrics.length"><thead><tr><th>Step</th><th>Loss</th><th>运行设备</th><th>显存峰值</th><th>进程内存峰值</th></tr></thead><tbody><tr v-for="v in metrics.slice(-5)"><td>{{v.step}}</td><td>{{typeof v.loss==='number'?v.loss.toFixed(6):'—'}}</td><td>{{v.device==='cuda'?'GPU':v.device==='cpu'?'CPU':'—'}}</td><td>{{bytes(v.gpu_peak_bytes)}}</td><td>{{bytes(v.process_peak_rss_bytes)}}</td></tr></tbody></table><pre ref="logOutput" class="log-output" aria-label="实时任务日志">{{log || (popupLoading?'正在读取日志…':'等待 worker 输出…')}}</pre>
      </template>
      <template v-if="popup==='result' && logJob"><p class="note">以下是离线推理结果，不会自动下发真实机器人。</p><div v-if="logJob.result?.diagnostics?.model" class="note"><p>已检查 {{logJob.result.diagnostics.samples}} 个观测。关节平均误差 {{(logJob.result.diagnostics.model.joint_mae_rad*180/Math.PI).toFixed(2)}}°；保持当前位置基线 {{(logJob.result.diagnostics.copy_state_baseline.joint_mae_rad*180/Math.PI).toFixed(2)}}°。</p><p v-if="logJob.result.diagnostics.model.gripper_mae!=null">夹爪开度平均误差 {{(logJob.result.diagnostics.model.gripper_mae*100).toFixed(1)}}%；保持当前位置基线 {{(logJob.result.diagnostics.copy_state_baseline.gripper_mae*100).toFixed(1)}}%。</p><p>模型误差应与基线比较；离线误差不能代表实际抓取成功率。</p></div><details><summary>查看完整评估与动作数据</summary><pre>{{JSON.stringify(logJob.result,null,2)}}</pre></details></template>
      <template v-if="popup==='delete' && deletion">
        <h3>{{deletion.task}}</h3><p>{{deletion.files}} 个文件 · {{bytes(deletion.bytes)}}</p><div v-if="deletion.blockers.length" class="note"><strong>此数据暂不能删除</strong><p v-for="b in deletion.blockers">{{b.reason}} · {{short(b.id)}}</p></div>
        <label class="inline-check"><input type="checkbox" v-model="directDelete">完全删除，不放入回收站</label>
        <p v-if="directDelete" class="banner error">确认后立即永久删除当前设备的数据并释放空间，无法恢复。</p><p v-else>将此设备上的记录移入回收站，之后可恢复。回收站仍占用磁盘空间。</p><p class="muted small">其他设备的副本、训练产物和任务日志保留。</p>
      </template>
      <template v-if="popup==='pull-progress'">
        <p class="note" style="margin-top:0">已选 {{pullProgress.total}} 个数据集，正在逐个创建下载任务（创建后自动排队串行下载）。</p>
        <progress :value="pullProgress.done" :max="pullProgress.total"></progress>
        <p style="text-align:center">{{pullProgress.finished?'':`正在创建任务 ${pullProgress.done} / ${pullProgress.total} …`}}</p>
        <p v-if="pullProgress.finished" class="banner success" style="display:block">已提交 {{pullProgress.ok}} 个下载任务{{pullProgress.fail?`，${pullProgress.fail} 个失败`:''}}。正在排队下载，进度见"传输"页签。</p>
        <div style="display:flex;gap:10px;justify-content:flex-end">
          <button v-if="!pullProgress.finished" class="secondary" disabled>创建中…</button>
          <button v-else class="secondary" @click="closePopup()">留在本页</button>
          <button v-if="pullProgress.finished" @click="closePopup();tab='传输'">前往传输列表 →</button>
        </div>
      </template>
      <template v-if="popup==='model-delete' && modelDeleteEntries.length">
        <p>确认永久删除这 {{modelDeleteEntries.length}} 个本机模型版本？来源数据集可在数据中心单独管理。</p>
        <p v-if="modelDeletedCount" role="status">已删除 {{modelDeletedCount}} / {{modelDeleteEntries.length}} 个</p>
        <ul class="model-delete-list">
          <li v-for="entry in modelDeleteEntries" :key="entry.id">
            <span class="wrap">{{ modelDeleteEntries.length===1 ? entry.id : short(entry.id) }}</span>
            <span v-if="entry.status==='deleted'" class="muted"> · 已删除</span>
            <p v-if="entry.error" class="error">{{entry.error}}</p>
          </li>
        </ul>
      </template>
      <template v-if="popup==='job-delete' && logJob"><h3>{{jobTitle(logJob)}}</h3><p class="muted small" style="margin:0 0 10px">{{jobSub(logJob)}}</p><p v-if="cleanupMode==='record'" class="banner error">确认删除此任务的记录、日志和工作目录？此操作不可恢复。<template v-if="logJob.kind==='training'">训练 checkpoint 也会删除。</template>已取回的数据、生成的训练集和已保存的模型包保留。</p><p v-else>删除此任务的日志文本和日志指标，任务记录、checkpoint、数据集和模型保留。</p><p class="note">仅支持已结束任务。需要保留的日志请先下载。</p></template>
      <template v-if="popup==='trash'">
        <div class="section-title"><span>{{trash.length}} 条回收数据</span><button class="danger-outline" :disabled="popupBusy||popupLoading||!trash.length" @click="askEmptyTrash">清空{{datasetViewLabel(trashDatasetView)}}回收站</button></div>
        <p class="note">仅管理 {{popupDevice}} 的回收数据。恢复后可再次回看和使用；永久删除不可恢复。回收站占用 {{bytes(trash.reduce((n,d)=>n+d.bytes,0))}}。</p>
        <article v-for="d in trash" :key="d.episode_id" class="trash-row"><div><strong>{{d.task}}</strong><small class="wrap">{{d.episode_id}} · {{bytes(d.bytes)}} · {{d.deleted_at}}</small></div><button class="secondary" :disabled="popupBusy||d.state==='PURGING'" @click="mutateDataset('restore',d)">恢复</button><button class="danger-outline" :disabled="popupBusy" @click="askPurge(d)">永久删除</button></article><p v-if="!trash.length && !popupLoading" class="empty">回收站为空。</p>
      </template>
      <template v-if="popup==='purge' && deletion"><h3>{{deletion.task}}</h3><p>将永久删除 {{popupDevice}} 上的 {{deletion.files}} 个文件，约 {{bytes(deletion.bytes)}}。此操作不可恢复，其他设备的副本保留。</p><p class="wrap"><strong>{{deletion.episode_id}}</strong></p><label>输入上方完整数据 ID 确认<input v-model="purgeId" placeholder="完整数据 ID" autocomplete="off"></label></template>
      <template #footer><button class="secondary" :disabled="popupBusy" @click="closePopup">{{['delete','purge','job-delete','model-delete'].includes(popup)?'取消':'关闭'}}</button><button v-if="popup==='delete'" class="danger" :disabled="popupBusy || popupLoading || !deletion || deletion.blockers.length>0" @click="mutateDataset(directDelete?'delete-permanently':'trash',deletion!)">{{popupBusy?'处理中…':directDelete?'确认完全删除':'确认移入回收站'}}</button><button v-if="popup==='model-delete'" class="danger" :disabled="popupBusy || !modelDeleteRemaining" @click="confirmModelDelete">{{popupBusy?'删除中…':'确认删除 '+modelDeleteRemaining+' 个模型'}}</button><button v-if="popup==='job-delete'" class="danger" :disabled="popupBusy || !logJob || !terminal(logJob)" @click="cleanJob">{{popupBusy?'清理中…':cleanupMode==='record'?(logJob?.kind==='training'?'确认删除训练':'确认删除记录'):'确认清空日志'}}</button><button v-if="popup==='purge'" class="danger" :disabled="popupBusy || !deletion || purgeId!==deletion.episode_id" @click="mutateDataset('purge',deletion!)">{{popupBusy?'删除中…':'确认永久删除'}}</button></template>
    </Modal>
  </div>
</template>

<style scoped>
.dataset-view-switch { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; }

.model-selection { align-items: center; }
.model-table input[type="checkbox"] { width: auto; }
.model-delete-list { max-height: 32vh; overflow: auto; padding-left: 20px; }
.model-delete-list li + li { margin-top: 8px; }
.model-delete-list .error { margin: 4px 0 0; overflow-wrap: anywhere; }

.sidebar-controls {
  margin-top: auto;
  padding-top: 16px;
}
.sidebar-restart {
  width: 100%;
  margin-bottom: 12px;
  padding: 9px 12px;
  background: #b5393b;
  color: #fff;
  font-size: 13px;
  text-align: center;
}
.sidebar-restart:hover:not(:disabled) {
  background: #982d30;
}
@media (max-width: 760px) {
  .sidebar-restart { width: auto; margin-bottom: 0; }
}
</style>

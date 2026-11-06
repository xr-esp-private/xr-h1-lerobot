<script setup lang="ts">
import {onMounted,onUnmounted,ref,watch} from 'vue'
const props=defineProps<{target:string,cameras?:string[]}>()
const root=ref<HTMLElement>(),enabled=ref(true),visible=ref(false)
const makeFeeds=()=>['head','left','right'].filter(name=>!props.cameras||props.cameras.includes(name)).map(name=>({name,label:({head:'头部相机',left:'左相机',right:'右相机'} as Record<string,string>)[name],url:'',error:'',time:''}))
const feeds=ref(makeFeeds())
let observer:IntersectionObserver|undefined,epoch=0,mounted=false
const requests=new Set<AbortController>(),timers=new Set<ReturnType<typeof setTimeout>>()
function stop(){epoch++;requests.forEach(c=>c.abort());requests.clear();timers.forEach(clearTimeout);timers.clear()}
function clearFrames(){for(const f of feeds.value){if(f.url)URL.revokeObjectURL(f.url);f.url='';f.error='';f.time=''}}
function restart(){
 stop()
 if(!mounted||!enabled.value||!visible.value||document.hidden||!props.target)return
 const current=epoch,device=props.target
 for(const f of feeds.value){
  const update=async()=>{
   if(current!==epoch)return
   const controller=new AbortController();requests.add(controller)
   const timeout=setTimeout(()=>controller.abort(),4500)
   try{
    const response=await fetch(`/api/v1/devices/${encodeURIComponent(device)}/proxy/cameras/${f.name}`,{signal:controller.signal,cache:'no-store'})
    if(!response.ok)throw Error(`画面暂不可用 · ${response.status}`)
    if(!response.headers.get('content-type')?.startsWith('image/jpeg'))throw Error('未收到相机画面')
    const blob=await response.blob()
    if(current!==epoch)return
    const url=URL.createObjectURL(blob),previous=f.url
    f.url=url;f.error='';f.time=new Date().toLocaleTimeString('zh-CN',{hour12:false})
    if(previous)URL.revokeObjectURL(previous)
   }catch(e:any){if(current===epoch)f.error=e.name==='AbortError'?'画面请求超时':e.message}
   finally{clearTimeout(timeout);requests.delete(controller)}
   if(current===epoch){const timer=setTimeout(()=>{timers.delete(timer);void update()},f.error?1500:500);timers.add(timer)}
  }
  void update()
 }
}
watch(()=>props.target,()=>{stop();clearFrames();restart()})
watch(()=>props.cameras,()=>{stop();clearFrames();feeds.value=makeFeeds();restart()},{deep:true})
watch(enabled,restart)
onMounted(()=>{mounted=true;observer=new IntersectionObserver(entries=>{visible.value=entries[0]?.isIntersecting??false;restart()});if(root.value)observer.observe(root.value);document.addEventListener('visibilitychange',restart)})
onUnmounted(()=>{mounted=false;stop();clearFrames();observer?.disconnect();document.removeEventListener('visibilitychange',restart)})
</script>
<template>
 <aside ref="root" class="camera-preview" aria-label="录制相机实时预览">
  <div class="preview-heading"><strong>相机实时预览</strong><button type="button" class="secondary" @click="enabled=!enabled">{{enabled?'暂停预览':'恢复预览'}}</button></div>
  <p class="preview-note">仅预览已选录制相机 · 检查完整抓取与放置范围</p>
  <div class="camera-grid">
   <figure v-for="f in feeds" :key="f.name" :class="{wide:f.name==='head'||feeds.length===1}">
    <div class="frame"><img v-if="f.url" :src="f.url" :alt="f.label+'实时画面'"><span v-else class="placeholder">{{!target?'请选择整机':!enabled?'预览已暂停':f.error||'正在连接相机…'}}</span><span v-if="f.url&&f.error" class="frame-error">{{f.error}} · 显示最后画面</span></div>
    <figcaption><span>{{f.label}}</span><span :class="{live:f.url&&!f.error&&enabled&&visible}">{{!enabled||!visible?'已暂停':f.error?'连接异常':f.time?'实时 · '+f.time:'等待画面'}}</span></figcaption>
   </figure>
  </div>
 </aside>
</template>
<style scoped>
.camera-preview{min-width:0;background:#f4f7f3;border:1px solid #e0e8dd;border-radius:9px;padding:14px;align-self:start}.preview-heading{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:13px}.preview-heading button{padding:5px 9px;font-size:11px}.preview-note{font-size:11px;color:#7b8780;line-height:1.5;margin:6px 0 12px}.camera-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:10px}figure{margin:0;min-width:0}.wide{grid-column:1/-1}.frame{aspect-ratio:16/9;background:#172b2b;border-radius:6px;overflow:hidden;position:relative;display:flex;align-items:center;justify-content:center}.frame img{width:100%;height:100%;object-fit:contain}.placeholder{font-size:12px;color:#aabbb4;text-align:center;padding:16px}.frame-error{position:absolute;bottom:0;left:0;right:0;background:#142728d9;color:#f0c0ac;font-size:10px;padding:5px 7px}figcaption{display:flex;justify-content:space-between;gap:6px;font-size:10px;color:#89958e;padding:6px 1px 0;flex-wrap:wrap}figcaption>span:first-child{color:#4c6258;font-size:11px}.live{color:#4b805d}
</style>

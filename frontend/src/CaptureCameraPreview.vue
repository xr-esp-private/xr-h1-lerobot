<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import CameraMjpeg from './CameraMjpeg.vue'
import {cameraStreamUrl} from './mjpeg'
const props=defineProps<{target:string,cameras?:string[],wired?:boolean}>()
const enabled=ref(true)
const labels={head:'头部相机',left:'左相机',right:'右相机'}
const focused=ref<keyof typeof labels|null>(null),focusDialog=ref<HTMLDialogElement|null>(null)
const stream=(name:string)=>props.wired?`/api/v1/leader/wired-h1/cameras/${name}/stream.mjpeg`:cameraStreamUrl(name,props.target)
watch(focused,name=>{if(name)focusDialog.value?.showModal();else focusDialog.value?.close()})
watch(()=>props.target,()=>{focused.value=null})
const feeds=computed(()=>(Object.keys(labels) as (keyof typeof labels)[])
 .filter(name=>!props.cameras||props.cameras.includes(name)))
watch(feeds,names=>{if(focused.value&&!names.includes(focused.value))focused.value=null})
function closeBackdrop(event:MouseEvent){
 const dialog=focusDialog.value
 if(event.target!==dialog||!dialog)return
 const rect=dialog.getBoundingClientRect()
 if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)focused.value=null
}
</script>
<template>
 <aside class="camera-preview" aria-label="录制相机实时预览">
  <div class="preview-heading"><strong>相机实时预览</strong><button type="button" class="secondary" @click="enabled=!enabled">{{enabled?'暂停预览':'恢复预览'}}</button></div>
  <p class="preview-note">仅预览已选录制相机 · 检查完整抓取与放置范围</p>
  <div class="camera-grid" :style="{'--camera-count':feeds.length||1}">
   <figure v-for="name in feeds" :key="name" >
    <button class="frame" type="button" :aria-label="'放大'+labels[name]" @click="focused=name">
      <CameraMjpeg v-if="target" :src="stream(name)" :label="labels[name]" :enabled="enabled&&focused!==name" />
      <span v-else class="placeholder">请选择整机</span>
      <span class="expand-hint" aria-hidden="true">放大查看</span>
    </button>
    <figcaption>{{labels[name]}}</figcaption>
   </figure>
  </div>
  <dialog ref="focusDialog" class="modal camera-focus" aria-labelledby="camera-focus-title" @close="focused=null" @cancel="focused=null" @click="closeBackdrop">
   <div class="modal-header"><h2 id="camera-focus-title">{{focused?labels[focused]:''}} · 实时预览</h2><button type="button" class="secondary modal-close" aria-label="关闭相机大图" @click="focused=null">×</button></div>
   <div v-if="focused" class="focus-frame"><CameraMjpeg v-if="target" :src="stream(focused)" :label="labels[focused]" :enabled="enabled"/><span v-else class="placeholder">请选择整机</span></div>
  </dialog>
 </aside>
</template>
<style scoped>
.camera-preview{min-width:0;background:#f4f7f3;border:1px solid #e0e8dd;border-radius:9px;padding:14px;width:100%;align-self:stretch}.preview-heading{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:13px}.preview-heading button{padding:5px 9px;font-size:11px}.preview-note{font-size:11px;color:#7b8780;line-height:1.5;margin:6px 0 12px}.camera-grid{display:grid;grid-template-columns:repeat(var(--camera-count),minmax(0,1fr));gap:10px}figure{margin:0;min-width:0}.frame{width:100%;padding:0;min-height:0;aspect-ratio:16/9;background:#172b2b;border-radius:6px;overflow:hidden;position:relative;display:flex;align-items:center;justify-content:center}.frame:hover{background:#172b2b}.frame:focus-visible{outline:2px solid #608752;outline-offset:3px}.expand-hint{position:absolute;right:6px;top:6px;font-size:10px;color:#eef4e9;background:#142728cf;border-radius:4px;padding:3px 5px;opacity:0}.frame:hover .expand-hint,.frame:focus-visible .expand-hint{opacity:1}.placeholder{font-size:12px;color:#aabbb4;text-align:center;padding:16px}.frame-error{position:absolute;bottom:0;left:0;right:0;background:#142728d9;color:#f0c0ac;font-size:10px;padding:5px 7px}figcaption{display:flex;justify-content:space-between;gap:6px;font-size:10px;color:#89958e;padding:6px 1px 0;flex-wrap:wrap}figcaption>span:first-child{color:#4c6258;font-size:11px}.live{color:#4b805d}
.camera-focus{width:min(1100px,calc(100vw - 32px))}.focus-frame{height:min(70dvh,660px);background:#172b2b;min-height:0;padding:8px}@media(max-width:600px){.camera-grid{grid-template-columns:minmax(0,1fr)}}
</style>

<script setup lang="ts">
import {computed,ref} from 'vue'
import CameraMjpeg from './CameraMjpeg.vue'
import {cameraStreamUrl} from './mjpeg'
const props=defineProps<{target:string,cameras?:string[],wired?:boolean}>()
const enabled=ref(true)
const labels={head:'头部相机',left:'左相机',right:'右相机'}
const feeds=computed(()=>(Object.keys(labels) as (keyof typeof labels)[])
 .filter(name=>!props.cameras||props.cameras.includes(name)))
</script>
<template>
 <aside class="camera-preview" aria-label="录制相机实时预览">
  <div class="preview-heading"><strong>相机实时预览</strong><button type="button" class="secondary" @click="enabled=!enabled">{{enabled?'暂停预览':'恢复预览'}}</button></div>
  <p class="preview-note">仅预览已选录制相机 · 检查完整抓取与放置范围</p>
  <div class="camera-grid">
   <figure v-for="name in feeds" :key="name" :class="{wide:name==='head'||feeds.length===1}">
    <div class="frame">
      <CameraMjpeg v-if="target" :src="wired?`/api/v1/leader/wired-h1/cameras/${name}/stream.mjpeg`:cameraStreamUrl(name,target)" :label="labels[name]" :enabled="enabled" />
      <span v-else class="placeholder">请选择整机</span>
    </div>
    <figcaption>{{labels[name]}}</figcaption>
   </figure>
  </div>
 </aside>
</template>
<style scoped>
.camera-preview{min-width:0;background:#f4f7f3;border:1px solid #e0e8dd;border-radius:9px;padding:14px;align-self:start}.preview-heading{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:13px}.preview-heading button{padding:5px 9px;font-size:11px}.preview-note{font-size:11px;color:#7b8780;line-height:1.5;margin:6px 0 12px}.camera-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:10px}figure{margin:0;min-width:0}.wide{grid-column:1/-1}.frame{aspect-ratio:16/9;background:#172b2b;border-radius:6px;overflow:hidden;position:relative;display:flex;align-items:center;justify-content:center}.frame img{width:100%;height:100%;object-fit:contain}.placeholder{font-size:12px;color:#aabbb4;text-align:center;padding:16px}.frame-error{position:absolute;bottom:0;left:0;right:0;background:#142728d9;color:#f0c0ac;font-size:10px;padding:5px 7px}figcaption{display:flex;justify-content:space-between;gap:6px;font-size:10px;color:#89958e;padding:6px 1px 0;flex-wrap:wrap}figcaption>span:first-child{color:#4c6258;font-size:11px}.live{color:#4b805d}
</style>

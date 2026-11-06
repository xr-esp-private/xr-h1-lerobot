<script setup lang="ts">
import {useId} from 'vue'
defineProps<{title:string,count:number,selected:number,expanded:boolean,disabled?:boolean,selectLabel:string,clearLabel:string}>()
const emit=defineEmits<{expand:[value:boolean],select:[]}>()
const contentId=useId()
</script>

<template>
  <section class="record-group">
    <div class="record-group-header">
      <button type="button" class="record-group-toggle" :aria-expanded="expanded" :aria-controls="contentId" @click="emit('expand',!expanded)">
        <span class="record-group-arrow" aria-hidden="true">{{expanded?'▾':'▸'}}</span>
        <span class="record-group-title">{{title}}</span>
        <span class="record-group-count">{{count}} 条</span>
        <span class="record-group-state">{{expanded?'收起':'展开'}}</span>
      </button>
      <div class="record-group-actions">
        <span class="record-group-selected" :class="{active:selected>0}">已选 {{selected}} / {{count}}</span>
        <button type="button" class="secondary" :aria-label="title+'：'+(selected===count?clearLabel:selectLabel)" :disabled="disabled||!count" @click="emit('select')">{{selected===count?clearLabel:selectLabel}}</button>
      </div>
    </div>
    <div v-if="expanded" :id="contentId" class="record-group-body"><slot /></div>
  </section>
</template>

<style scoped>
.record-group{margin-top:14px;border:1px solid #dce5d6;border-radius:10px;overflow:hidden;background:#fff}
.record-group-header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:12px 16px;background:#f4f7f0}
.record-group-toggle{display:flex;align-items:center;gap:12px;flex:1;min-width:0;padding:6px 0;background:transparent;color:#34523f;text-align:left;line-height:1.6}
.record-group-toggle:hover{background:transparent;color:#1f5038}
.record-group-toggle:focus-visible{outline:2px solid #608752;outline-offset:4px;border-radius:4px}
.record-group-arrow{flex:none;font-size:16px}.record-group-title{font-size:14px;font-weight:600;overflow-wrap:anywhere}
.record-group-count,.record-group-state{font-size:12px;font-weight:400;color:#788772;white-space:nowrap}.record-group-state{margin-left:auto}
.record-group-actions{display:flex;align-items:center;gap:16px;flex:none}.record-group-selected{font-size:12px;color:#85917e;white-space:nowrap;font-variant-numeric:tabular-nums}.record-group-selected.active{color:#356a57;font-weight:600}
.record-group-actions button{font-size:12px;padding:9px 14px;white-space:nowrap;border:1px solid #d7e2ce;background:white}
.record-group-body{padding:0 16px 8px}
@media(max-width:760px){.record-group-header{flex-wrap:wrap;gap:10px;padding:12px}.record-group-toggle{flex-basis:100%;gap:8px}.record-group-actions{width:100%;justify-content:space-between}.record-group-body{padding:0 12px 8px}}
</style>

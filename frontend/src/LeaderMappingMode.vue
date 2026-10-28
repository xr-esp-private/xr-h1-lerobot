<script setup lang="ts">
import {computed,ref} from 'vue'
import {api,type Item} from './platform-api'
const props=defineProps<{state:Item}>();const emit=defineEmits<{changed:[]}>()
const busy=ref(false),error=ref('')
const enabled=computed(()=>!props.state.held_joint_names?.length)
const locked=computed(()=>busy.value||!!props.state.recording||props.state.following||props.state.homing&&!['IDLE','SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'].includes(props.state.homing.state))
async function change(event:Event){const checked=(event.target as HTMLInputElement).checked;busy.value=true;error.value='';try{const map=await api('leader/mapping');map.joints=map.joints.map((row:Item)=>row.source.endsWith('_7')&&row.source===row.target?{...row,mode:checked?'mapped':'hold'}:row);await api('leader/mapping','POST',map);emit('changed')}catch(e:any){error.value=e.message}finally{busy.value=false;(event.target as HTMLInputElement).checked=enabled.value}}
</script>
<template><section v-if="state.source_layout==='vendor-handheld-v1'" class="panel"><h3>手持滚轮 J7 映射</h3><label class="mapping-toggle"><input type="checkbox" :checked="enabled" :disabled="locked" @change="change">使用手持滚轮控制整机 J7</label><p v-if="!enabled"><strong>已关闭：只映射左右 J1–J6。</strong>滚轮不用回中，也不用检测方向；整机 J7 保持每次启动跟随时的位置，不会被设为0°。</p><p v-else>已开启：滚轮控制整机腕部第七轴，需要记录参考中位并核对方向。</p><p class="muted small">切换只保存映射设置，不发送动作。ADC、JOY仍可作为原始输入查看和录制；关闭J7会减少腕部内外旋的示教自由度。</p><p v-if="error" class="error" role="alert">{{error}}</p></section></template>
<style scoped>.mapping-toggle{display:flex;flex-direction:row;gap:10px;align-items:center}.mapping-toggle input{width:auto}</style>

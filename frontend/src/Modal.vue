<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref } from 'vue'
defineProps<{ title: string, busy?: boolean, compact?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement>()
let previousOverflow = ''
onMounted(() => { previousOverflow=document.body.style.overflow; document.body.style.overflow='hidden'; dialog.value?.showModal() })
onBeforeUnmount(() => { dialog.value?.close(); document.body.style.overflow=previousOverflow })
</script>
<template>
  <Teleport to="body"><dialog ref="dialog" class="modal" :class="{compact}" aria-labelledby="modal-title" @cancel.prevent="!busy && emit('close')" @click="e=>{if(e.target===dialog&&!busy){const r=dialog!.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)emit('close')}}">
    <div class="modal-header"><h2 id="modal-title">{{title}}</h2><button class="secondary modal-close" aria-label="关闭弹窗" :disabled="busy" @click="emit('close')">×</button></div>
    <div class="modal-body"><slot /></div><div v-if="$slots.footer" class="modal-footer"><slot name="footer" /></div>
  </dialog></Teleport>
</template>

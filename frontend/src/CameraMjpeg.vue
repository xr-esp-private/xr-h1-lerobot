<script setup lang="ts">
import {onMounted, onUnmounted, ref, watch} from 'vue'
import {readMjpeg} from './mjpeg'

const props = defineProps<{src: string, label: string, enabled: boolean}>()
const root = ref<HTMLElement>()
const image = ref('')
const status = ref('等待画面…')
let visible = false
let mounted = false
let epoch = 0
let retry: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined
let observer: IntersectionObserver | undefined

function clearImage() {
  if (image.value) URL.revokeObjectURL(image.value)
  image.value = ''
}

function restart() {
  const run = ++epoch
  clearTimeout(retry)
  controller?.abort()
  if (!mounted || !props.enabled || !visible || document.hidden || !props.src) {
    status.value = '预览已暂停'
    return
  }
  status.value = '正在连接相机…'
  void connect(run)
}

async function connect(run: number) {
  const request = new AbortController()
  controller = request
  let timeout: ReturnType<typeof setTimeout> | undefined
  function armTimeout() {
    clearTimeout(timeout)
    timeout = setTimeout(() => request.abort(), 6000)
  }
  armTimeout()
  try {
    const response = await fetch(props.src, {cache:'no-store', signal:request.signal})
    if (!response.ok) throw Error('相机暂不可用（' + response.status + '）')
    if (!response.body || !response.headers.get('content-type')?.startsWith('multipart/x-mixed-replace')) throw Error('未收到 MJPEG 视频流')
    await readMjpeg(response.body, jpeg => {
      if (run !== epoch) return
      armTimeout()
      const previous = image.value
      image.value = URL.createObjectURL(new Blob([jpeg], {type:'image/jpeg'}))
      status.value = ''
      if (previous) URL.revokeObjectURL(previous)
    })
    throw Error('视频流已断开')
  } catch (error) {
    if (run !== epoch) return
    status.value = (request.signal.aborted ? '等待相机画面超时' : error instanceof Error ? error.message : '视频流中断') + '，正在重连…'
    retry = setTimeout(() => { if (run === epoch) void connect(run) }, 1500)
  } finally {
    clearTimeout(timeout)
    request.abort()
  }
}

watch(() => props.src, () => {clearImage();restart()})
watch(() => props.enabled, restart)
onMounted(() => {
  mounted = true
  observer = new IntersectionObserver(entries => {
    const next = entries[0]?.isIntersecting ?? false
    if (visible !== next) {visible = next;restart()}
  })
  if (root.value) observer.observe(root.value)
  document.addEventListener('visibilitychange', restart)
})
onUnmounted(() => {
  mounted = false
  restart()
  clearImage()
  observer?.disconnect()
  document.removeEventListener('visibilitychange', restart)
})
</script>

<template>
  <div ref="root" class="mjpeg-frame">
    <img v-if="image" :src="image" :alt="label + '实时画面'">
    <span v-if="status" :class="image ? 'overlay' : 'placeholder'" role="status">{{status}}</span>
  </div>
</template>

<style scoped>
.mjpeg-frame{width:100%;height:100%;min-height:0;position:relative;display:flex;align-items:center;justify-content:center}
img{width:100%;height:100%;object-fit:contain}
.placeholder,.overlay{color:#c7d2cc;font-size:12px;padding:8px;text-align:center}
.overlay{position:absolute;bottom:0;left:0;right:0;background:#142728df}
</style>

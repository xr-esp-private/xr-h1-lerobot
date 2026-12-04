const FRAME_LIMIT = 4 * 1024 * 1024
const HEADER_LIMIT = 512

export async function readMjpeg(body: ReadableStream<Uint8Array>, onFrame: (jpeg: Uint8Array<ArrayBuffer>) => void) {
  const reader = body.getReader()
  let chunk = new Uint8Array(0)
  let offset = 0
  const decoder = new TextDecoder()
  async function refill() {
    while (offset === chunk.length) {
      const next = await reader.read()
      if (next.done) return false
      chunk = next.value
      offset = 0
    }
    return true
  }
  try {
    while (await refill()) {
      const header: number[] = []
      while (true) {
        if (!(await refill())) return
        header.push(chunk[offset++])
        if (header.length > HEADER_LIMIT) throw Error('相机流帧头过长')
        const n = header.length
        if (n >= 4 && header[n - 4] === 13 && header[n - 3] === 10 && header[n - 2] === 13 && header[n - 1] === 10) break
      }
      const lines = decoder.decode(Uint8Array.from(header)).trim().split('\r\n')
      const sizes = lines.slice(1).filter(line => /^content-length:/i.test(line))
      const match = sizes.length === 1 && /^content-length:\s*(\d+)$/i.exec(sizes[0])
      const size = match ? Number(match[1]) : 0
      if (lines[0] !== '--frame' || size < 2 || size > FRAME_LIMIT) throw Error('相机流帧头无效')
      const jpeg = new Uint8Array(size)
      for (let copied = 0; copied < size;) {
        if (!(await refill())) throw Error('相机流在一帧中断开')
        const count = Math.min(size - copied, chunk.length - offset)
        jpeg.set(chunk.subarray(offset, offset + count), copied)
        copied += count
        offset += count
      }
      if (jpeg[0] !== 255 || jpeg[1] !== 216) throw Error('相机流不是 JPEG')
      onFrame(jpeg)
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

export function cameraStreamUrl(name: string, target?: string, wired=false) {
  if (wired) return '/api/v1/leader/wired-h1/cameras/' + encodeURIComponent(name) + '/stream.mjpeg'
  const prefix = target ? '/api/v1/devices/' + encodeURIComponent(target) + '/proxy' : '/api/v1'
  return prefix + '/cameras/' + encodeURIComponent(name) + '/stream.mjpeg'
}

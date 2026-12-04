import test from 'node:test'
import assert from 'node:assert/strict'
import {readMjpeg, cameraStreamUrl} from '../src/mjpeg.ts'

const frame = Buffer.from([255,216,13,10,13,10,255,217])
const part = Buffer.concat([Buffer.from('--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 8\r\n\r\n'),frame,Buffer.from('\r\n')])
function stream(chunks) {
 return new ReadableStream({start(controller){for(const chunk of chunks) controller.enqueue(chunk);controller.close()}})
}

test('consumes successive multipart JPEGs across arbitrary network chunks',async()=>{
 const data=Buffer.concat([part,part]); const parts=[]
 for(let i=0;i<data.length;i+=7)parts.push(data.subarray(i,i+7))
 const images=[];await readMjpeg(stream(parts),jpeg=>images.push(Buffer.from(jpeg)))
 assert.deepEqual(images,[frame,frame])
})

test('rejects unbounded frames and truncated payloads',async()=>{
 await assert.rejects(readMjpeg(stream([Buffer.from('--frame\r\nContent-Length: 999999999\r\n\r\n')]),()=>{}),/帧头无效/)
 await assert.rejects(readMjpeg(stream([part.subarray(0,-6)]),()=>{}),/一帧中断开/)
})

test('uses same-origin direct and paired camera paths',()=>{
 assert.equal(cameraStreamUrl('left'),'/api/v1/cameras/left/stream.mjpeg')
 assert.equal(cameraStreamUrl('head','h1'),'/api/v1/devices/h1/proxy/cameras/head/stream.mjpeg')
 assert.equal(cameraStreamUrl('left','wired-h1',true),'/api/v1/leader/wired-h1/cameras/left/stream.mjpeg')
})

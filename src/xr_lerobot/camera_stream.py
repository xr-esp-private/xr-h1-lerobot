"""Bounded JPEG preview relay for the H1 console's multipart stream."""
import time

import anyio
import httpx
from fastapi import HTTPException
from fastapi.responses import StreamingResponse


MEDIA_TYPE = 'multipart/x-mixed-replace; boundary=frame'
MAX_FRAME_BYTES = 4 * 1024 * 1024
MAX_HEADER_BYTES = 512
PREVIEW_FPS = 8
PREVIEW_BITS_PER_SECOND = 18_000_000
CAMERAS = ('left', 'right', 'head')


async def jpeg_parts(chunks):
    """Parse the console's length-delimited frames across HTTP chunk boundaries."""
    buffer = bytearray()
    length = None
    async for chunk in chunks:
        buffer.extend(chunk)
        while buffer:
            if length is None:
                end = buffer.find(b'\r\n\r\n')
                if end < 0:
                    if len(buffer) > MAX_HEADER_BYTES:
                        raise ValueError('相机流帧头过长')
                    break
                lines = buffer[:end].lstrip(b'\r\n').split(b'\r\n')
                if end > MAX_HEADER_BYTES or lines[0] != b'--frame':
                    raise ValueError('相机流帧头无效')
                lengths = [line.partition(b':')[2].strip() for line in lines[1:]
                           if line.partition(b':')[0].lower() == b'content-length']
                if len(lengths) != 1 or not lengths[0].isdigit():
                    raise ValueError('相机流缺少有效帧长度')
                length = int(lengths[0])
                if not 2 <= length <= MAX_FRAME_BYTES:
                    raise ValueError('相机流帧长度超限')
                del buffer[:end + 4]
            if len(buffer) < length:
                break
            jpeg = bytes(buffer[:length])
            del buffer[:length]
            length = None
            if not jpeg.startswith(b'\xff\xd8'):
                raise ValueError('相机流不是 JPEG')
            yield jpeg


class MjpegResponse(StreamingResponse):
    def __init__(self, content, upstream, client):
        super().__init__(content, media_type=MEDIA_TYPE,
                         headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
        self.upstream = upstream
        self.client = client

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await self.upstream.aclose()
                finally:
                    await self.client.aclose()


async def relay(client, path, *, limit_fps=False):
    """Open one upstream and release it when the browser closes the preview."""
    upstream = None
    try:
        upstream = await client.send(client.build_request('GET', path), stream=True)
        if upstream.status_code != 200:
            raise HTTPException(503 if upstream.status_code in (404, 503) else 502, '相机视频流暂不可用')
        media = upstream.headers.get('content-type', '').lower().replace(' ', '').replace('"', '')
        if media != MEDIA_TYPE.replace(' ', ''):
            raise HTTPException(502, '相机未返回 MJPEG 视频流')
    except BaseException:
        with anyio.CancelScope(shield=True):
            try:
                if upstream is not None:
                    await upstream.aclose()
            finally:
                await client.aclose()
        raise

    async def stream():
        try:
            if not limit_fps:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
                return
            next_frame_at = 0.0
            async for jpeg in jpeg_parts(upstream.aiter_bytes()):
                now = time.monotonic()
                if now < next_frame_at:
                    continue
                next_frame_at = now + max(1 / PREVIEW_FPS, len(jpeg) * 8 / PREVIEW_BITS_PER_SECOND)
                yield (b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '
                       + str(len(jpeg)).encode() + b'\r\n\r\n' + jpeg + b'\r\n')
        except (httpx.HTTPError, ValueError):
            # End the response; a visible preview reconnects with backoff.
            return

    return MjpegResponse(stream(), upstream, client)

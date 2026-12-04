"""Read-only diagnostics and camera preview for the configured wired H1."""
import asyncio
import time

from fastapi import Depends, Request
from fastapi.responses import StreamingResponse

from .artifacts import safe_id
from .wired_teleop import camera_feed, device_id, direct_enabled


def register(app,p,trainer):
    prefix='/api/v1/leader/wired-h1'

    @app.get(prefix,dependencies=[Depends(trainer)])
    def catalog():
        if not direct_enabled(p):return {'enabled':False}
        ros=p.ros_transport
        graph=ros.wired_status()
        return {'enabled':True,'device_id':device_id(p),'direct_wired':True,'name':'H1 原厂有线',
                'url':p.config.get('ros_direct_robot_ip','10.42.0.2'),'role':'collector',
                'feedback_ready':ros.wired_snapshot() is not None,
                'commands_ready':graph.get('commands_ready',False),
                'health_ready':graph.get('health_ready',False),
                'competing_publishers':graph.get('competing_publishers',[]),
                'idle_publishers':graph.get('idle_publishers',[]),
                'command_monitor_ready':graph.get('command_monitor_ready',False),
                'missing_topics':graph.get('missing_topics',[])}

    @app.get(prefix+'/sessions/{sid}',dependencies=[Depends(trainer)])
    def session(sid:str):
        engine=getattr(p,'wired_execution',None)
        if not direct_enabled(p) or engine is None:raise FileNotFoundError(sid)
        return engine.get(safe_id(sid),'admin')

    @app.get(prefix+'/cameras/{name}/stream.mjpeg',dependencies=[Depends(trainer)])
    async def preview(name:str,request:Request):
        if not direct_enabled(p) or name not in ('left','right','head'):raise FileNotFoundError(name)
        feed=await asyncio.to_thread(camera_feed,p)
        if not feed.ready:raise ValueError('原厂 ROS 相机尚未就绪')
        await asyncio.to_thread(feed.set_subscription,True)

        async def frames():
            sequence=None
            while not await request.is_disconnected() and not p.closing.is_set():
                row=await asyncio.to_thread(feed.frame,name,.3)
                if row is None and not await asyncio.to_thread(lambda: feed.ready):
                    return
                if row and row['seq']!=sequence and 0<=time.monotonic()-row['recv_mono']<=.5:
                    sequence=row['seq']
                    image=row['jpeg']
                    yield b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '+str(len(image)).encode()+b'\r\n\r\n'+image+b'\r\n'
                await asyncio.sleep(.08)

        return StreamingResponse(frames(),media_type='multipart/x-mixed-replace; boundary=frame')

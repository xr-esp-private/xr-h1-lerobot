"""Offline operator prompts; playback only, never microphone capture."""
import os
import shutil
import subprocess
import threading

PROMPTS={
    'test':'声音提醒正常',
    'prepare':'准备采集。请让开运动区域，双方将沿轨迹前往作业姿态',
    'support':'请托住示教臂，即将卸力',
    'ready':'录制已经开始', 'holding':'机械臂已保持，正在保存',
    'pose_saved':'作业姿态已记录',
    'setup':'准备设置作业姿态。请托住示教臂，示教臂先回 HOME，整机再跟随',
    'adjusting':'跟随调姿已就绪。请托住示教臂，从 HOME 拖到作业姿态。拖动会自动记录轨迹。摆好后长按记录键一秒，保存作业姿态和轨迹',
    'single_mode':'单条示教已就绪，双臂保持受力。按切换键卸力一侧，从 HOME 拖到作业姿态，拖动会自动记录轨迹。拖完再按切换键锁定，然后长按记录键一秒保存',
    'side_free':'该侧已卸力','side_locked':'该侧已锁定',
    'traj_done':'轨迹已保存。之后将沿这条轨迹前往作业姿态，并在每段结束后返回',
    'traj_skipped':'没有录到轨迹。请重新从 HOME 拖到作业姿态并保存，才能沿轨迹回位',
    'returning':'即将沿轨迹回 HOME。请站在示教臂旁托住，并配合回位',
    'going_safe':'即将沿轨迹前往作业姿态。请让开运动区域',
    'at_start':'已到达作业姿态并保持。请到示教臂前托住，长按开始键一秒，开始录制',
    'saved':'保存片段成功',
    'failed':'操作失败，请托住示教臂并检查网页提示',
    'left_disconnect':'左侧示教臂串口已断开，请立即托住示教臂，正在停止采集',
    'right_disconnect':'右侧示教臂串口已断开，请立即托住示教臂，正在停止采集',
    'feedback':'示教臂反馈中断，请立即托住示教臂，正在停止采集',
    'stopped':'正在停止采集，请托住示教臂并检查状态',
}


class CaptureVoice:
    def __init__(self, root):
        self.folder=root/'assets'/'capture-voice'; self.lock=threading.RLock(); self.proc=None; self.error=None
        self.player=next((p for n in ('paplay','pw-play','aplay') if (p:=shutil.which(n))),None)
        self.generation=0

    def status(self):
        return {'available':bool(self.player and all((self.folder/(n+'.wav')).is_file() for n in PROMPTS)),
                'error':self.error,'playback_only':True,'volume_percent':100}

    def interrupt(self):
        with self.lock:
            self.generation+=1
            proc=self.proc
        if proc and proc.poll() is None:
            proc.terminate()
            try:proc.wait(.5)
            except Exception:proc.kill()

    def say(self, name, current=lambda:True):
        if name not in PROMPTS or not self.status()['available']:raise ValueError('本机语音文件或音频播放器未就绪，请安装pulseaudio-utils并试听')
        with self.lock:
            if not current():raise ValueError('播报已取消')
            if self.proc and self.proc.poll() is None:raise ValueError('语音正在播放，请稍候')
            token=self.generation
            env=os.environ.copy();runtime=f'/run/user/{os.getuid()}'
            env.setdefault('XDG_RUNTIME_DIR',runtime)
            if os.path.exists(runtime+'/pulse/native'):env.setdefault('PULSE_SERVER','unix:'+runtime+'/pulse/native')
            options=['--volume=65536'] if os.path.basename(self.player)=='paplay' else ['--volume=1.0'] if os.path.basename(self.player)=='pw-play' else []
            proc=subprocess.Popen([self.player,*options,str(self.folder/(name+'.wav'))],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            self.proc=proc
        try:
            elapsed=0.
            while proc.poll() is None:
                if not current() or token!=self.generation:proc.terminate();raise ValueError('播报已取消')
                try:proc.wait(timeout=.05)
                except subprocess.TimeoutExpired:pass
                elapsed+=.05
                if elapsed>30:proc.kill();raise ValueError('音频播放超时')
            if proc.returncode:raise ValueError('声音播放失败，请检查训练端音频输出')
            self.error=None
        except Exception as exc:self.error=str(exc);raise
        finally:
            if proc.poll() is None:proc.kill()
            proc.wait()
            with self.lock:
                if self.proc is proc:self.proc=None

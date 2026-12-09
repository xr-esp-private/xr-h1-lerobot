"""Held USB buttons -> independent wired base lease, never hand-arm targets."""
import copy
import threading
import time
import uuid

from .handheld_buttons import HeldMotion, MOTIONS, INPUT_MAX_AGE, motion_config, unique_bindings, binding



class HandheldBase:
    def __init__(self, capture):
        self.capture = capture
        self.p = capture.p
        self.input = HeldMotion()
        self.lock = threading.RLock()
        self.id = self.generation = None
        self.seq = 0
        self.last_input_seq = -1
        self.last_send = -float('inf')
        self.direction = self.error = None
        self.token = None
        self.enabled = False
        self.mode = "test"
        self.enabled_generation = None
        self.request_epoch = 0
        self.input_connections = {}
        self._snapshot()

    def _snapshot(self):
        # One atomic reference replacement; status never waits for IPC while
        # holding the capture lock used by the high-rate arm sender.
        self._status = {'enabled':self.enabled, 'active': self.id is not None, 'direction': self.direction,
                        'error': self.error, 'hold_seconds': .3}

    def public(self):
        value = dict(self._status)
        ros = getattr(self.p, 'ros_transport', None)
        status = ros.wired_status() if ros is not None and callable(getattr(ros, 'wired_status', None)) else {}
        value['accepting_buttons']=self._allowed()
        value['mode']=self.mode
        value['capture_active']=bool(self.capture.enabled)
        value['capture_motion_enabled']=bool(self.capture.enabled and getattr(self.capture,'motion_buttons_enabled',False))
        value['stop_pending'] = bool(status.get('base_stop_pending'))
        value['ready'] = bool(status.get('base_ready'))
        value['config'] = motion_config(self.capture.config.get('base_motion'))
        value['button_calibration'] = getattr(self.capture, 'button_calibration', None)
        value['default_active_high'] = (self.capture.config.get('start') or {}).get('active_high', True)
        value['limits'] = {'linear_speed_m_s': .2, 'angular_speed_rad_s': .5, 'publish_hz': [5,20]}
        value['blocked_reason'] = '' if value['ready'] else '等待底盘有线发布通道就绪'
        return value

    def stop(self, reason=None):
        with self.lock:
            try:
                self.input.reset()
                if reason:
                    self.error = reason
                if self.id is None:
                    return
                current, generation = self.id, self.generation
                self.id = self.generation = self.direction = None
                try:
                    self.p.ros_transport.wired_exchange('base_stop', {'id': current}, generation=generation, timeout=.2)
                except Exception as exc:
                    self.error = '底盘停止未确认：'+str(exc)
            finally:
                self._snapshot()

    def configure(self, body: dict):
        config = motion_config(body)
        c = self.capture
        with c.lock, self.lock:
            if self.enabled:
                raise ValueError('请先关闭底盘控制再修改映射')
            buttons = {k:c.config[k] for k in ('start','stop','save') if c.config.get(k)}
            toggle = c.config.get('toggle')
            unique_bindings(buttons, binding(toggle,'单条切换',legacy_side='left') if toggle else None, config)
            c.config = {**c.config, 'base_motion':config}
            self.p.db.put('leader','handheld-capture',c.config)
        return self.public()

    def set_enabled(self, body: dict):
        if body.get('enabled') is False:
            with self.capture.lock:
                if self.capture.enabled:self.capture.motion_buttons_enabled=False
        return self._set_enabled(body, mode='test')

    def _set_enabled(self, body: dict, *, mode):
        if type(body.get('enabled')) is not bool:
            raise ValueError('请明确启用或关闭底盘控制')
        with self.lock:
            self.request_epoch += 1
            epoch = self.request_epoch
            if not body['enabled']:
                self.disarm()
                return self.public()
        with self.capture.lock:
            config = motion_config(self.capture.config.get('base_motion'))
            capture_token=getattr(self.capture,'token',None)
        required = {config[name]['side'] for name in MOTIONS if config[name]}
        if not required:
            raise ValueError('请先保存至少一个底盘运动按键映射')
        if self.p.config.get('allow_hardware_execution') is not True:
            raise ValueError('原厂有线直连真机执行尚未启用')
        with self.capture.leader.lock:
            now=time.monotonic()
            connections={side:self.capture.leader.arms.get(side) for side in required}
            for side in required:
                sample=self.capture.leader.handheld.get(side,{})
                at=sample.get('received_monotonic',-float('inf'))
                if (not self.capture.leader.arms.get(side,{}).get('connected')
                        or type(at) not in (int,float) or not 0<=now-at<=INPUT_MAX_AGE):
                    raise ValueError(('左' if side=='left' else '右')+'手柄反馈未就绪')
        generation = self.p.ros_transport.ensure_base(timeout=.2)
        with self.capture.lock, self.lock:
            if mode=='test' and self.capture.enabled:
                raise ValueError('采集会话中请使用采集区的运动按键开关')
            if mode=='capture' and (not self.capture.enabled or not getattr(self.capture,'motion_buttons_enabled',False)
                                    or getattr(self.capture,'token',None)!=capture_token):
                raise ValueError('本轮采集的运动按键授权已取消')
            if epoch != self.request_epoch:
                raise ValueError('底盘启用操作已取消')
            if config != motion_config(self.capture.config.get('base_motion')):
                raise ValueError('映射已变化，请重新启用')
            if self.capture.shutdown.is_set() or self.p.closing.is_set():
                raise ValueError('服务正在关闭')
            with self.capture.leader.lock:
                if any(self.capture.leader.arms.get(side) is not arm or not arm.get('connected') for side,arm in connections.items()):
                    raise ValueError('手柄连接已变化，请重新启用')
            if self.p.ros_transport.base_generation()!=generation:
                raise ValueError('有线连接已变化，请重新启用')
            if not self.enabled:
                self.mode=mode
                self.input_connections=connections
                self.input.reset()
                self.token=uuid.uuid4().hex
                self.enabled_generation=generation
                self.error=None
                self.enabled=True
                self._snapshot()
        return self.public()

    def disarm(self, reason=None):
        with self.lock:
            self.enabled=False
            self.mode="test"
            self.token=None
            self.enabled_generation=None
            self.input_connections={}
            self.stop(reason)

    def _allowed(self):
        c=self.capture
        if not self.enabled or c.shutdown.is_set() or self.p.closing.is_set() or self.p.config.get('allow_hardware_execution') is not True:
            return False
        if self.mode=='test':return not c.enabled
        return (c.enabled and getattr(c,'motion_buttons_enabled',False) is True
                and c.state in ('ADJUSTING','HOLDING','RECORDING') and not c.switching and not c.worker_busy
                and c.linked_test is None)

    def tick(self, now=None):
        clock = time.monotonic if now is None else lambda: now
        c = self.capture
        # Capture state is copied quickly; no IPC waits hold its arm-stream lock.
        with c.lock:
            allowed = self._allowed()
            token = self.token
            stored = copy.deepcopy(c.config.get('base_motion'))
        def current():
            return (self.token == token and self._allowed()
                    and self.p.ros_transport.base_generation()==self.enabled_generation
                    and all(c.leader.arms.get(side) is arm and arm.get('connected')
                            for side,arm in self.input_connections.items()))
        with self.lock:
            try:
                if not allowed:
                    if self.enabled and self.mode=='capture' and c.enabled and getattr(c,'motion_buttons_enabled',False):self.stop()
                    elif self.enabled:self.disarm('底盘控制已停止')
                    else:self.stop()
                    return
                if not current():
                    self.disarm('手柄或有线连接已变化，请重新勾选启动底盘控制')
                    return
                config = motion_config(stored)
                if not any(config[name] for name in MOTIONS):
                    self.stop()
                    return
                if self.p.ros_transport.base_generation() != self.enabled_generation:
                    self.disarm('有线连接已变化，请重新勾选启动底盘控制')
                    return
                failure = None
                required = {config[name]['side'] for name in MOTIONS if config[name]}
                with c.leader.lock:
                    samples = copy.deepcopy(c.leader.handheld)
                    sampled_at = clock()  # after waiting for the reader lock
                    for side in required:
                        if not c.leader.arms.get(side, {}).get('connected'):
                            failure = 'USB连接中断'
                            break
                        at = samples.get(side, {}).get('received_monotonic', -float('inf'))
                        if type(at) not in (int, float) or not 0 <= sampled_at-at <= INPUT_MAX_AGE:
                            failure = '手柄反馈中断'
                            break
                if failure:
                    self.disarm(failure)
                    return
                wanted = self.input.feed(config, samples, sampled_at)
                if wanted is None:
                    if self.id is not None:
                        self.stop()
                    if self.input.armed and self.input.direction is None:
                        self.error = None
                    return
                if self.error:
                    self.stop()
                    return
                selected = config[wanted]
                sample = samples[selected['side']]
                # Freshness renewals are at least 10Hz even when ROS output is
                # configured at 5Hz, leaving margin within the 200ms input TTL.
                renewal_period = min(.1, 1/config['publish_hz'])
                if self.id is not None and (sample['seq'] == self.last_input_seq or sampled_at-self.last_send < renewal_period):
                    return
                try:
                    ros = self.p.ros_transport
                    if self.id is None:
                        generation = ros.ensure_base(timeout=.2)
                        if generation!=self.enabled_generation or not current():
                            self.disarm('手柄或有线连接已变化，请重新勾选启动底盘控制')
                            return
                        self.generation, self.id = generation, uuid.uuid4().hex
                        self.seq, self.last_input_seq = 0, -1
                        ros.wired_exchange('base_begin', {'id': self.id,
                            'publish_hz': config['publish_hz'], 'sent_at': clock(),
                            'mode':'standalone','control_id':token}, generation=generation, timeout=.2)
                    if not current():
                        self.disarm('手柄或有线连接已变化，请重新勾选启动底盘控制')
                        return
                    self.seq += 1
                    linear = config['linear_speed_m_s'] * (1 if wanted == 'forward' else -1) if wanted in ('forward', 'backward') else 0.
                    angular = config['angular_speed_rad_s'] * (1 if wanted == 'turn_left' else -1) if wanted in ('turn_left', 'turn_right') else 0.
                    ros.wired_exchange('base_target', {'id': self.id, 'seq': self.seq,
                        'input_seq': sample['seq'], 'input_at': sample['received_monotonic'],
                        'sent_at': clock(), 'linear_x': linear, 'angular_z': angular},
                        generation=self.generation, timeout=.2)
                    self.last_input_seq, self.last_send, self.direction = sample['seq'], sampled_at, wanted
                except Exception as exc:
                    self.stop(str(exc))
            finally:
                self._snapshot()

    def monitor(self):
        while not self.capture.shutdown.wait(.02) and not self.p.closing.is_set():
            try:
                self.tick()
            except Exception as exc:
                self.stop(str(exc))
        self.disarm()

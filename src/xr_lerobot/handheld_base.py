"""Held USB buttons -> independent wired base lease, never hand-arm targets."""
import copy
import threading
import time
import uuid

from .handheld_buttons import HeldMotion, MOTIONS, INPUT_MAX_AGE, motion_config
from .wired_teleop import device_id

ALLOWED_STATES = ('ADJUSTING', 'HOLDING', 'RECORDING')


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
        self._snapshot()

    def _snapshot(self):
        # One atomic reference replacement; status never waits for IPC while
        # holding the capture lock used by the high-rate arm sender.
        self._status = {'active': self.id is not None, 'direction': self.direction,
                        'error': self.error, 'hold_seconds': .3}

    def public(self):
        value = dict(self._status)
        ros = getattr(self.p, 'ros_transport', None)
        status = ros.wired_status() if ros is not None and callable(getattr(ros, 'wired_status', None)) else {}
        value['stop_pending'] = bool(status.get('base_stop_pending'))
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

    def _allowed(self):
        c = self.capture
        return (c.enabled and c.state in ALLOWED_STATES and not c.switching and not c.worker_busy
                and c.linked_test is None and bool(c.sid) and not c.shutdown.is_set()
                and not self.p.closing.is_set() and self.p.config.get('allow_hardware_execution') is True)

    def tick(self, now=None):
        clock = time.monotonic if now is None else lambda: now
        c = self.capture
        # Capture state is copied quickly; no IPC waits hold its arm-stream lock.
        with c.lock:
            allowed = self._allowed()
            token, sid = c.token, c.sid
            stored = copy.deepcopy(c.config.get('base_motion'))
        def current():
            return c.token == token and c.sid == sid and self._allowed()
        with self.lock:
            try:
                if not allowed or not current():
                    self.stop()
                    return
                config = motion_config(stored)
                if not any(config[name] for name in MOTIONS):
                    self.stop()
                    return
                if self.token != token:
                    self.stop()
                    self.token = token
                    self.error = None
                failure = None
                with c.leader.lock:
                    samples = copy.deepcopy(c.leader.handheld)
                    sampled_at = clock()  # after waiting for the reader lock
                    for side in ('left', 'right'):
                        if not c.leader.arms.get(side, {}).get('connected'):
                            failure = 'USB连接中断'
                            break
                        at = samples.get(side, {}).get('received_monotonic', -float('inf'))
                        if type(at) not in (int, float) or not 0 <= sampled_at-at <= INPUT_MAX_AGE:
                            failure = '手柄反馈中断'
                            break
                if failure:
                    self.stop(failure)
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
                        generation = ros.ensure_wired(device_id(self.p), commands=True, timeout=.2)
                        if not current():
                            self.stop()
                            return
                        self.generation, self.id = generation, uuid.uuid4().hex
                        self.seq, self.last_input_seq = 0, -1
                        ros.wired_exchange('base_begin', {'id': self.id, 'arm_id': sid,
                            'publish_hz': config['publish_hz'], 'sent_at': clock()}, generation=generation, timeout=.2)
                    if not current():
                        self.stop()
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
        self.stop()

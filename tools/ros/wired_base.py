"""Independent OEM /cmd_vel lease. No ROS imports and no CAN access."""
import math
import time

INPUT_MAX_AGE = .2
PACKET_MAX_AGE = .15
LEASE_SECONDS = .3


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('底盘命令必须为有限数值')
    return float(value)


class BaseVelocityLease:
    def __init__(self):
        self.id = self.arm_id = None
        self.standalone = False
        self.control_id = None
        self.command = None
        self.last_seq = self.input_seq = -1
        self.updated_at = self.input_at = self.published_at = None
        self.period = .1
        self.published = False

    def begin(self, packet, now, arm_id):
        if self.id is not None:
            raise ValueError('已有底盘按键控制会话')
        standalone=packet.get('mode')=='standalone'
        if packet.get('mode') not in (None,'standalone'):
            raise ValueError('未知底盘控制模式')
        if not isinstance(packet.get('id'), str) or not packet['id']:
            raise ValueError('无效底盘控制标识')
        if standalone:
            if not isinstance(packet.get('control_id'),str) or not packet['control_id']:
                raise ValueError('独立底盘控制必须显式启用')
        elif packet.get('arm_id') != arm_id or not arm_id:
            raise ValueError('底盘控制必须绑定当前示教会话')
        if not 0 <= now-number(packet.get('sent_at')) <= PACKET_MAX_AGE:
            raise ValueError('底盘接管请求已过期')
        hz = number(packet.get('publish_hz'))
        if not 5 <= hz <= 20:
            raise ValueError('底盘发送频率超限')
        self.__init__()
        self.id, self.arm_id = packet['id'], arm_id
        self.standalone=standalone
        self.control_id=packet.get('control_id')
        self.period = 1/hz
        self.updated_at = now

    def submit(self, packet, now):
        if self.id is None or packet.get('id') != self.id:
            raise ValueError('底盘会话已结束，请松键后重按')
        if now-self.updated_at > LEASE_SECONDS:
            raise ValueError('底盘续租超时，请松键后重按')
        if type(packet.get('seq')) is not int or packet['seq'] <= self.last_seq:
            raise ValueError('底盘命令序号重复或过期')
        if type(packet.get('input_seq')) is not int or packet['input_seq'] <= self.input_seq:
            raise ValueError('底盘按键反馈未更新')
        sent_at, input_at = number(packet.get('sent_at')), number(packet.get('input_at'))
        if not 0 <= now-sent_at <= PACKET_MAX_AGE or not 0 <= now-input_at <= INPUT_MAX_AGE:
            raise ValueError('底盘按键输入已过期')
        linear, angular = number(packet.get('linear_x')), number(packet.get('angular_z'))
        if abs(linear) > .2 or abs(angular) > .5 or (linear != 0 and angular != 0) or (linear == 0 and angular == 0):
            raise ValueError('底盘速度超限或方向冲突')
        self.command = linear, angular
        self.last_seq, self.input_seq = packet['seq'], packet['input_seq']
        self.updated_at, self.input_at = now, input_at

    def target(self, now, arm_id):
        if self.id is None:
            return None
        if not self.standalone and (arm_id != self.arm_id or not arm_id):
            raise ValueError('示教会话已停止')
        if now-self.updated_at > LEASE_SECONDS or self.input_at is not None and now-self.input_at > INPUT_MAX_AGE:
            raise ValueError('底盘按键断流，请松键后重按')
        if self.command is None or self.published_at is not None and now-self.published_at < self.period-1e-9:
            return None
        self.published_at = now
        self.published = True  # A publish attempt may reach ROS before an exception.
        return self.command

    def stop(self):
        moved = self.published
        self.__init__()
        return moved


class BasePublisher:
    """Own rate, freshness checks and stop bursts in the ROS worker process."""
    def __init__(self, node, message_type, *, qos=1):
        self.node, self.message_type = node, message_type
        self.publisher = node.create_publisher(message_type, '/cmd_vel', qos)
        self.lease = BaseVelocityLease()
        self.zero_remaining = 0
        self.zero_at = 0.
        self.stop_pending = False
        self.error = None
    def status(self, now=None, *, force=False):
        # Like a keyboard teleop publisher: no source arbitration or GID
        # assumptions. Subscriber presence is telemetry, not an enable gate.
        subscribed = self.publisher.get_subscription_count() > 0
        return {'base_ready':True, 'base_subscriber_ready':subscribed,
                'base_competing_publishers':[], 'base_idle_publishers':[],
                'base_active_id':self.lease.id, 'base_error':self.error,
                'base_stop_pending':self.stop_pending and self.zero_remaining>0}

    def publish(self, linear=0., angular=0.):
        message = self.message_type()
        message.linear.x, message.angular.z = linear, angular
        self.publisher.publish(message)

    def stop(self, now, *, reason=None):
        if reason:
            self.error = reason
        if self.lease.stop():
            self.stop_pending = True
            self.zero_remaining, self.zero_at = 3, now
            self.flush_zero(now)

    def flush_zero(self, now):
        if not self.stop_pending:
            return
        if self.zero_remaining and now >= self.zero_at:
            self.publish()
            self.zero_remaining -= 1
            self.zero_at = now+.1
            if not self.zero_remaining:
                self.stop_pending = False

    def handle(self, packet, now, arm_id):
        kind = packet['kind']
        if kind == 'base_stop':
            if self.lease.id == packet.get('id'):
                self.stop(now)
            return
        if kind not in ('base_begin', 'base_target'):
            raise ValueError('未知底盘操作')
        if kind == 'base_begin':
            self.flush_zero(now)
            if self.stop_pending and self.zero_remaining:
                raise ValueError('底盘停止补发尚未完成，请松键后重试')
            self.lease.begin(packet, now, arm_id)
            self.zero_remaining = 0
            self.stop_pending = False
            self.error = None
        else:
            if not self.lease.standalone and arm_id != self.lease.arm_id:
                raise ValueError('示教会话已停止')
            self.lease.submit(packet, now)

    def tick(self, now, arm_id):
        if self.lease.id:
            try:
                command = self.lease.target(now, arm_id)
                if command is not None:
                    self.publish(*command)
            except (ValueError, RuntimeError) as exc:
                try:self.stop(now, reason=str(exc))
                except RuntimeError as stop_exc:self.error='底盘零速发布失败：'+str(stop_exc)
        try:self.flush_zero(now)
        except RuntimeError as exc:self.error='底盘零速发布失败：'+str(exc)

    def close(self, now):
        self.stop(now)
        # Shutdown may not spin another timer; send the remaining zero burst now.
        while self.zero_remaining:
            self.publish()
            self.zero_remaining -= 1
        if not self.zero_remaining:
            self.stop_pending = False

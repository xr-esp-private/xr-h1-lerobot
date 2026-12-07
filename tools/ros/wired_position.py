"""Guard the direct position lease in the process that owns the ROS publishers."""

import math
from collections import deque


def split_wired_position(payload):
    """Split the 14-axis logical target into official left/right 7-axis topics."""
    if not isinstance(payload, dict):
        raise ValueError('wired payload required')
    positions = payload.get('position_rad')
    if not isinstance(positions, list) or len(positions) != 14:
        raise ValueError('wired 14-axis position required')
    if any(isinstance(q, bool) or not isinstance(q, (int, float)) for q in positions):
        raise ValueError('wired position must be numeric')
    if not all(-100.0 < float(q) < 100.0 for q in positions):
        raise ValueError('wired position out of protocol range')
    return [float(q) for q in positions[:7]], [float(q) for q in positions[7:]]

SIDES = ("left", "right")
FEEDBACK_MAX_AGE = .2
TARGET_MAX_AGE = .15
# Verified against the running OEM ELF (SHA256 2490140b5550...): streamingLoop
# rejects changes from its PREVIOUS SUCCESSFUL COMMAND, not measured feedback.
# Keep consecutive published targets within that 0.10rad step contract.
MAX_COMMAND_STEP_RAD = .075
COMMAND_PERIOD_S = .01
# One verified 100Hz OEM cycle plus the worker's 2ms scheduling quantum.
# Include the predecessor at the window boundary: ROS may coalesce two of
# our publications before the OEM consumes its next latest target.
CONSUMER_GUARD_S = .012
MAX_CONSUMED_STEP_RAD = .095

COMMAND_QUIET_S = .75
POSITION_TOPICS = tuple(f"/{side}_arm/joint_position_command" for side in SIDES)
STREAM_TOPICS = ("/record_data", *POSITION_TOPICS)
IDLE_COMPATIBLE = frozenset(("/arm_moveit_bridge", "/xr_body_gateway"))


class CommandActivity:
    """Observe external input separately from the ROS graph's idle endpoints."""

    def __init__(self, own_node, now):
        self.own_node = own_node
        self.started = now
        self.endpoints = {}
        self.recent = {}
        self.actions = {}
        self.unknown_streams = set()
        self.registered = set()

    def refresh(self, endpoints, now):
        self.endpoints = endpoints
        self.trim(now)
        self.registered = {name for topic in STREAM_TOPICS
                           for name in endpoints.get(topic, {}).values() if name != self.own_node}
        self.unknown_streams = self.registered - IDLE_COMPATIBLE

    def trim(self, now):
        self.recent = {source: at for source, at in self.recent.items() if now-at < COMMAND_QUIET_S}

    def observe(self, topic, gid, now):
        source = self.endpoints.get(topic, {}).get(gid)
        if source == self.own_node:
            return None
        source = source or topic
        self.recent[source] = now
        return source

    def action(self, side, active):
        self.actions[side] = active

    def blockers(self, now):
        self.trim(now)
        sources = self.unknown_streams | self.recent.keys()
        if any(self.actions.values()):
            sources = sources | {"/arm_moveit_bridge"}
        return sorted(sources)

    def monitoring(self, now):
        return now-self.started >= COMMAND_QUIET_S and bool(self.endpoints)

    def idle_publishers(self, now):
        return sorted(self.registered - set(self.blockers(now)))


def arm_feedback(side, names, values):
    expected = [f"joint{i}-{side[0]}" for i in range(1, 8)]
    if len(names) != 7 or set(names) != set(expected) or len(values) != 7:
        raise ValueError("原厂关节名称或轴数不匹配")
    ordered = [values[names.index(name)] for name in expected]
    return split_wired_position({"position_rad": ordered + [0.] * 7})[0]


class PositionLease:
    def __init__(self):
        self.id = None
        self.pending = None
        self.last_seq = 0
        self.last_target_at = 0.
        self.command = None
        self.command_at = None
        self.command_history = deque()
        self.limits = ()
        self.position_publish_attempted = False
        self.last_diagnostics = None

    def begin(self, packet, actual, now):
        if self.id is not None or not isinstance(packet.get("id"), str):
            raise ValueError("已有直连会话或会话 ID 无效")
        left, right = split_wired_position(packet)
        raw_limits = packet.get("limits", ())
        if len(raw_limits) != 14:
            raise ValueError("缺少整机 14 轴软限位")
        minimum = split_wired_position({"position_rad": [row[0] for row in raw_limits]})
        maximum = split_wired_position({"position_rad": [row[1] for row in raw_limits]})
        limits = list(zip(minimum[0] + minimum[1], maximum[0] + maximum[1]))
        if any(not -100 < a < b < 100 or not a <= q <= b for q, (a, b) in zip(actual, limits)):
            raise ValueError("整机实际角超出绑定软限位")
        if max(abs(a - b) for a, b in zip(actual, left + right)) > .05:
            raise ValueError("整机起始姿态已变化")
        self.id = packet["id"]
        self.limits = limits
        self.command = actual[:]
        self.command_at = now
        self.command_history.append((now,actual[:]))
        self.last_target_at = now

    def submit(self, packet, now):
        if self.id is None or packet.get("id") != self.id:
            raise ValueError("直连会话已结束，请人工重新接管")
        sequence = packet.get("seq")
        if type(sequence) is not int or sequence <= self.last_seq:
            raise ValueError("直连目标序号已过期")
        if now-self.last_target_at > TARGET_MAX_AGE:
            raise ValueError("示教目标断流，请人工重新接管")
        gripper=packet.get("gripper",[-1.,-1.])
        if (not isinstance(gripper,list) or len(gripper)!=2
            or any(type(v) not in (int,float) or not (v==-1. or 0<=v<=1.) for v in gripper)):
            raise ValueError("夹爪开度不合法")
        packet={**packet,"gripper":gripper}
        age = now-packet["sent_at"]
        if not 0 <= age <= TARGET_MAX_AGE:
            raise ValueError("直连目标已过期")
        left, right = split_wired_position(packet)
        if any(not a <= q <= b for q, (a, b) in zip(left + right, self.limits)):
            raise ValueError("直连目标超过整机软限位")
        velocities = packet.get("velocity_rad_s")
        if velocities is not None and (
                not isinstance(velocities, list) or len(velocities) != 14
                or any(isinstance(v, bool) or type(v) not in (int, float) or not math.isfinite(v)
                       for v in velocities)):
            raise ValueError("示教速度不合法")
        replaced = self.pending
        self.pending = (packet, left + right, None if velocities is None else [float(v) for v in velocities])
        self.last_seq = sequence
        self.last_target_at = packet["sent_at"]
        return replaced

    def target(self, now, actual):
        if self.id is None:
            return None
        if now-self.last_target_at > TARGET_MAX_AGE:
            raise ValueError("示教目标断流，请人工重新接管")
        if self.pending is None:
            return None
        packet, goal, _velocities = self.pending
        self.pending = None
        command = []
        elapsed = max(0., now-self.command_at)
        # Sampling/IPC jitter can deliver two fresh targets inside one OEM
        # cycle. Bound their cumulative step too, using elapsed publication
        # time, never the leader's delayed velocity estimate or slave feedback.
        step = MAX_COMMAND_STEP_RAD * min(1., elapsed/COMMAND_PERIOD_S)
        cutoff = now-CONSUMER_GUARD_S
        while len(self.command_history)>1 and self.command_history[1][0]<=cutoff:
            self.command_history.popleft()
        for index,(desired, previous, (lo, hi)) in enumerate(zip(goal, self.command, self.limits)):
            # Follow the latest taught angle, bounding command discontinuities
            # only. Feedback remains authoritative for health and tracking
            # diagnostics; anchoring each target to it adds a lag-dependent
            # ceiling and can create a 2*window jump on reversal.
            possible_previous = [positions[index] for _,positions in self.command_history]
            lower = max(previous-step, lo, max(possible_previous)-MAX_CONSUMED_STEP_RAD)
            upper = min(previous+step, hi, min(possible_previous)+MAX_CONSUMED_STEP_RAD)
            if lower > upper:
                raise ValueError("整机跟踪偏差超出位置流范围")
            command.append(max(lower, min(upper, desired)))
        self.last_diagnostics = {
            'requested_position_rad': goal[:], 'feedback_position_rad': actual[:],
            'tracking_error_rad_max': max(abs(q-a) for q,a in zip(goal,actual)),
            'clipped_joint_indices': [i for i,(q,c) in enumerate(zip(goal,command)) if abs(q-c)>1e-9],
            'clipping_error_rad_max': max(abs(q-c) for q,c in zip(goal,command)),
            'ipc_age_s': now-packet['sent_at'], 'velocity_feedforward': False,
            'command_interval_s':elapsed, 'command_step_limit_rad':step,
            'consumer_guard_s':CONSUMER_GUARD_S,
        }
        self.command = command
        self.command_at = now
        self.command_history.append((now,command[:]))
        return packet, command

    def stop(self):
        pending = self.pending
        self.__init__()
        return pending

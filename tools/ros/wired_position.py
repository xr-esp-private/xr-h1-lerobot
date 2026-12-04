"""Guard the direct position lease in the process that owns the ROS publishers."""

from teleop_wire import split_wired_position

SIDES = ("left", "right")
FEEDBACK_MAX_AGE = .2
TARGET_MAX_AGE = .15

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
        self.limits = ()
        self.position_publish_attempted = False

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
        replaced = self.pending
        self.pending = (packet, left + right)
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
        packet, goal = self.pending
        self.pending = None
        command = []
        for old, desired, q, (lo, hi) in zip(self.command, goal, actual, self.limits):
            # Both the requested rate and the OEM positional acceptance window
            # must be met. An empty intersection requires stopping.
            lower = max(old-.05, q-.075, lo)
            upper = min(old+.05, q+.075, hi)
            if lower > upper:
                raise ValueError("整机跟踪偏差超出位置流范围")
            command.append(max(lower, min(upper, desired)))
        self.command = command
        return packet, command

    def stop(self):
        pending = self.pending
        self.__init__()
        return pending

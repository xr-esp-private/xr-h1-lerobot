"""Stored button bindings and fresh, release-to-arm held-motion input."""
import math

MOTIONS = ('forward', 'backward', 'turn_left', 'turn_right')
MOTION_NAMES = dict(zip(MOTIONS, ('前进', '后退', '左转', '右转')))
HOLD_SECONDS = .3
INPUT_MAX_AGE = .2

# Factory handheld directions, verified from both saved arms on 3.32.
DEFAULT_BUTTON_CALIBRATION = {side:{'up':3,'down':1,'left':4,'right':2,'center':0}
                              for side in ('left','right')}


def binding(value, name, *, legacy_side=None):
    if not isinstance(value, dict):
        raise ValueError('请指定'+name+'的手柄侧和按键')
    side = value.get('side', legacy_side)
    if (side not in ('left', 'right') or type(value.get('bit')) is not int
            or not 0 <= value['bit'] < 5 or type(value.get('active_high', True)) is not bool):
        raise ValueError('请指定有效的'+name+'手柄按键')
    return {'side': side, 'bit': value['bit'], 'active_high': value.get('active_high', True)}


def motion_config(value=None):
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ValueError('底盘按键配置错误')
    result = {key: binding(value[key], MOTION_NAMES[key]) if value.get(key) is not None else None
              for key in MOTIONS}
    for key, default, maximum in (('linear_speed_m_s', .1, .2),
                                  ('angular_speed_rad_s', .4, .5), ('publish_hz', 10., 20.)):
        number = value.get(key, default)
        minimum = 5. if key == 'publish_hz' else .01
        if type(number) not in (int, float) or not math.isfinite(number) or not minimum <= number <= maximum:
            raise ValueError({'linear_speed_m_s':'前后速度允许 0.01–0.2 m/s',
                              'angular_speed_rad_s':'转向速度允许 0.01–0.5 rad/s',
                              'publish_hz':'持续发送频率允许 5–20 Hz'}[key])
        result[key] = float(number)
    return result


def unique_bindings(buttons, toggle, motion):
    used = {(b['side'], b['bit']) for b in buttons.values()}
    if len(used) != len(buttons):
        raise ValueError('记录姿态、开始和结束不能使用同一按键')
    if toggle:
        key = toggle['side'], toggle['bit']
        if key in used:
            raise ValueError('单条示教切换键不能与开始/结束/记录键相同')
        used.add(key)
    for name in MOTIONS:
        if not motion[name]:
            continue
        key = motion[name]['side'], motion[name]['bit']
        if key in used:
            raise ValueError(MOTION_NAMES[name]+'不能与其他功能使用相同按键')
        used.add(key)


class HeldMotion:
    """Never resume on reconnection, repeated samples or conflicting buttons."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.armed = False
        self.direction = None
        self.since = None
        self.last_seq = getattr(self, 'last_seq', {})

    def feed(self, config, samples, now):
        required = {config[name]['side'] for name in MOTIONS if config.get(name)}
        if not required:
            self.reset()
            return None
        for side in required:
            sample = samples.get(side, {})
            at, seq, buttons = sample.get('received_monotonic'), sample.get('seq'), sample.get('buttons')
            if (type(at) not in (int, float) or not 0 <= now-at <= INPUT_MAX_AGE
                    or type(seq) is not int or not isinstance(buttons, list) or len(buttons) != 5
                    or any(type(v) is not bool for v in buttons)):
                self.reset()
                return None
        # Every bound side must produce a new frame before an idle/release baseline
        # can arm motion. A cached "released" sample cannot clear a fault latch.
        fresh = all(samples[side]['seq'] != self.last_seq.get(side) for side in required)
        pressed = [name for name in MOTIONS if config.get(name) and
                   samples[config[name]['side']]['buttons'][config[name]['bit']] == config[name]['active_high']]
        if len(pressed) > 1:
            self.reset()
            return None
        if not pressed:
            if fresh:
                self.last_seq = {side: samples[side]['seq'] for side in required}
                self.armed = True
            self.direction = self.since = None
            return None
        if not fresh:
            if self.direction != pressed[0]:
                self.reset()
                return None
            return self.direction if self.armed and self.direction and now-self.since >= HOLD_SECONDS else None
        self.last_seq = {side: samples[side]['seq'] for side in required}
        if len(pressed) != 1 or not self.armed:
            self.armed = False
            self.direction = self.since = None
            return None
        if self.direction != pressed[0]:
            # A direction change needs an all-released baseline too.
            if self.direction is not None:
                self.reset()
                return None
            self.direction, self.since = pressed[0], now
        if now-self.since < HOLD_SECONDS:
            return None
        return self.direction

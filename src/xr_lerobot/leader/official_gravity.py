"""Handheld J1–J6 compensation from the pinned 3.204 arm_record_node.

Reference: SHA256 28ceedb4a496a64d5e2ef9325ba316004d72d85fbf3cc704bdc95f6ec87b2c81.
The node constructs models 11/21 at 100 Hz. Their final effort uses filtered
position and velocity; the computed inertia term has zero weight. Model J7
has zero gravity, friction and dither coefficients and no motor on our USB.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .gravity import _add, _cross, _dot, _mat_mul, _mat_vec, _rot_rpy

PERIOD_S = 0.01
_BIQUAD = (
    0.06745508395870334, 0.13491016791740668, 0.06745508395870334,
    -1.1429772843080921, 0.41279762014290533,
)
_GRAVITY_EFFORT = (0., 0., 9.8)
_DITHER_STEP = math.tau / 5


@dataclass(frozen=True)
class _Arm:
    twist_signs: tuple[int, ...]
    angle_offsets: tuple[int, ...]
    # Each link's identified first moments (kg·m) and friction coefficients.
    # The selected columns for mass and the third first moment are all zero.
    link_coefficients: tuple[tuple[float, float, float, float], ...]
    gravity_gain: tuple[float, ...]
    friction_gain: tuple[float, ...]
    dither_nm: tuple[float, ...]


_ARMS = {
    "left": _Arm(
        (1, 1, 1, -1, 1, 1), (-1, 1, -1, 0, 0, 0),
        (
            (-.0039858, -.0054771, .010513, .49215),
            (.025474, -.30163, .084221, .47917),
            (.0079884, -.01096, -.013257, .0635),
            (-.00040055, -.13269, .094284, .083459),
            (-.0046291, .01102, .0070079, .076885),
            (-.0010879, .038092, .0035382, .044419),
        ),
        (.8, 1., 1., 1., 1., .8), (1.1, -.1, -1.5, -.8, 1., -1.5),
        (0., 0., .025, .05, 0., 0.),
    ),
    "right": _Arm(
        (1, -1, -1, -1, 1, 1), (-1, -1, -1, 0, 0, 0),
        (
            (-.014375, -.013607, .013076, .28863),
            (.018918, .19557, -.098638, .55611),
            (.0051608, -.001236, -.01179, .056214),
            (.007621, -.069816, .021215, .057496),
            (-.0057227, .0028896, -.0030545, .044387),
            (.0027857, .016786, .0077284, .038155),
        ),
        (1.4, 1.3, 1.7, 1.9, 1., 1.7), (1.1, -.1, -2., -1.7, 1., -1.8),
        (0., 0., .1, 0., 0., 0.),
    ),
}


class _LowPass:
    def __init__(self, initial: float):
        self.x1 = self.x2 = self.y1 = self.y2 = initial

    def step(self, value: float) -> float:
        b0, b1, b2, a1, a2 = _BIQUAD
        result = b0 * value + b1 * self.x1 + b2 * self.x2 - a1 * self.y1 - a2 * self.y2
        self.x2, self.x1 = self.x1, value
        self.y2, self.y1 = self.y1, result
        return result


class OfficialGravity:
    """One arm's compensation state. Step once per 10 ms of control time."""

    def __init__(self, side: str):
        self.arm = _ARMS[side]
        self.twists = tuple(_rot_rpy(sign * math.pi / 2, 0, 0) for sign in self.arm.twist_signs)
        self.position_filters: list[_LowPass] = []
        self.velocity_filters = [_LowPass(0.) for _ in range(6)]
        self.previous: Sequence[float] = ()
        self.phase = 0.

    def step(self, raw_positions: Sequence[float]) -> list[float]:
        if len(raw_positions) != 6 or any(not math.isfinite(q) for q in raw_positions):
            raise ValueError("零重力需要六轴有限的实测关节角")
        if not self.position_filters:
            self.position_filters = [_LowPass(q) for q in raw_positions]
            self.previous = raw_positions
        positions = [f.step(q) for f, q in zip(self.position_filters, raw_positions)]
        velocity = [
            max(-3., min(3., f.step((q - prev) / PERIOD_S)))
            for f, q, prev in zip(self.velocity_filters, positions, self.previous)
        ]
        self.previous = positions
        gravity = self._gravity(positions)
        dither = math.sin(self.phase)
        self.phase += _DITHER_STEP
        if self.phase > math.tau:
            self.phase -= math.tau

        torque = []
        for j, (g, v) in enumerate(zip(gravity, velocity)):
            _, _, viscous, coulomb = self.arm.link_coefficients[j]
            sign = math.copysign(1 / (1 + math.exp(8 - 32 * abs(v))), v) if abs(v) > .005 else 0.
            friction = viscous * v + coulomb * sign
            effort = .95 * (self.arm.gravity_gain[j] * g) + .5 * (self.arm.friction_gain[j] * friction)
            if abs(v) < .002:
                effort += self.arm.dither_nm[j] * dither
            torque.append(max(-10., min(10., effort)))
        return torque

    def static_effort(self, positions: Sequence[float]) -> list[float]:
        """Weight compensation at a fixed position, without friction or dither."""
        return [.95 * gain * gravity for gain, gravity in zip(self.arm.gravity_gain, self._gravity(positions))]

    def _gravity(self, positions: Sequence[float]) -> list[float]:
        # Modified DH: Rx(twist) * Rz(raw angle + offset).
        # Backward accumulation of first moments suffices: all selected
        # mass columns are zero, so shifting the moment origins adds no force.
        rotation = _rot_rpy(0, 0, 0)
        axes, moments = [], []
        for q, twist, offset, coeff in zip(
            positions, self.twists, self.arm.angle_offsets, self.arm.link_coefficients
        ):
            rotation = _mat_mul(_mat_mul(rotation, twist), _rot_rpy(0, 0, q + offset * math.pi / 2))
            axes.append(_mat_vec(rotation, (0., 0., 1.)))
            moments.append(_mat_vec(rotation, (coeff[0], coeff[1], 0.)))
        first_moment = (0., 0., 0.)
        torque = []
        for axis, moment in zip(reversed(axes), reversed(moments)):
            first_moment = _add(first_moment, moment)
            torque.append(_dot(axis, _cross(first_moment, _GRAVITY_EFFORT)))
        return torque[::-1]

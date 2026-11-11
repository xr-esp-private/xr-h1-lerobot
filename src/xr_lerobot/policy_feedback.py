"""Feedback timing at the open-to-close transition; never rewrites model angles."""
import math
from .follow_driver import vector
from .policy_schema import ObservationNotReady


def closing_sides(previous, proposed, active_side):
    if previous is None or proposed is None:return []
    return [side for side in range(2) if active_side in ('both',('left','right')[side])
            and previous[side]>=.9 and 0<=proposed[side]<.9]


class ApproachSettling:
    def __init__(self, goal, sides, tolerances, stable_s=.2):
        self.goal=vector(goal);self.indices=[side*7+j for side in sides for j in range(6)]
        self.tolerances=vector(tolerances)
        if not self.indices or any(not 0<t<=math.radians(10) for t in self.tolerances):
            raise ValueError('闭爪前反馈误差范围无效')
        self.stable_s=stable_s;self.anchor=None;self.since=None

    def sample(self, state, now):
        age=state.get('feedback_age_s')
        if state.get('valid') is not True or not isinstance(age,(int,float)) or not math.isfinite(age) or not 0<=age<=.2:
            self.anchor=None;self.since=None
            raise ObservationNotReady('闭爪前关节反馈缺失或超过200ms：age='+str(age))
        q=vector(state['position_rad'])
        errors=[abs(self.goal[i]-q[i]) for i in self.indices]
        within=all(error<=self.tolerances[i] for i,error in zip(self.indices,errors))
        # A window anchored at its first sample detects continued travel even
        # when each individual encoder increment is small.
        stable=self.anchor is not None and all(abs(q[i]-self.anchor[i])<=math.radians(.2) for i in self.indices)
        if not within or not stable or self.since is None:
            self.anchor=q;self.since=now if within else None
        ready=within and self.since is not None and now-self.since>=self.stable_s
        return ready,{'position_rad':q,'error_rad':[self.goal[i]-q[i] for i in range(14)],
                      'within_training_tolerance':within,'stable_s':0. if self.since is None else now-self.since}

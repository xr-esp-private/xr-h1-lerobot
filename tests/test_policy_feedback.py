import math
import pytest
from xr_lerobot.policy_feedback import ApproachSettling,closing_sides

def state(q,**kw):return {'valid':True,'feedback_age_s':.01,'position_rad':q,**kw}

def test_closing_transition_and_inactive_side():
 assert closing_sides([1,1],[.85,.2],'left')==[0]
 assert closing_sides([.85,1],[.6,1],'left')==[]
 assert closing_sides([1,1],[1,1],'both')==[]

def test_normal_demonstrated_load_error_is_allowed_but_motion_must_settle():
 goal=[0.]*14;goal[0]=math.radians(3)
 check=ApproachSettling(goal,[0],[math.radians(4)]*14)
 q=[0.]*14
 assert not check.sample(state(q),0)[0]
 # Cumulative motion exceeds 0.2 degrees despite small individual increments.
 for i in range(1,5):
  q=q[:];q[3]=math.radians(.08*i)
  assert not check.sample(state(q),i*.06)[0]
 assert check.sample(state(q),.6)[0]

def test_transient_lag_cannot_be_mistaken_for_static_load_error():
 check=ApproachSettling([0.]*14,[0],[math.radians(1)]*14)
 q=[0.]*14;q[3]=math.radians(3)
 assert not check.sample(state(q),0)[0]
 assert not check.sample(state(q),5)[0]
 q[3]=0
 assert not check.sample(state(q),5.1)[0]
 assert check.sample(state(q),5.4)[0]
 for kw in ({'valid':False},{'feedback_age_s':.3},{'feedback_age_s':float('nan')}):
  with pytest.raises(ValueError):check.sample(state(q,**kw),6)

def test_inactive_arm_does_not_block_active_grasp():
 q=[0.]*14;q[8]=1
 check=ApproachSettling([0.]*14,[0],[.02]*14)
 assert not check.sample(state(q),0)[0]
 assert check.sample(state(q),.3)[0]

def test_entering_tolerance_with_a_tiny_encoder_step_starts_stability_window():
 goal=[0.]*14;check=ApproachSettling(goal,[0],[math.radians(1)]*14)
 q=goal[:];q[0]=math.radians(1.01)
 assert not check.sample(state(q),0)[0]
 q[0]=math.radians(.99)
 assert not check.sample(state(q),.1)[0]
 assert check.sample(state(q),.4)[0]

def test_remote_motion_feedback_includes_response_transit(monkeypatch):
 from xr_lerobot.follow_sender import PeerTarget
 target=object.__new__(PeerTarget)
 target.call=lambda path:{'feedback_age_s':.19,'valid':True,'position_rad':[0.]*14}
 times=iter([1.,1.03]);monkeypatch.setattr('xr_lerobot.follow_sender.time.monotonic',lambda:next(times))
 actual=target.motion_state()
 assert actual['feedback_source_age_s']==.19
 assert actual['feedback_age_s']==pytest.approx(.22)
 with pytest.raises(ValueError):ApproachSettling([0.]*14,[0],[.02]*14).sample(actual,1.03)

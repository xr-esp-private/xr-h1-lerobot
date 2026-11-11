import copy
import pytest
from xr_lerobot.policy_schema import latency_action_window

def test_measured_age_selects_future_actions_without_rewriting_model_outputs():
    actions=[[i]*16 for i in range(16)];before=copy.deepcopy(actions)
    window,offset,requested=latency_action_window(actions,8,.51,5.)
    assert offset==requested==3 and window==actions[3:11]
    assert actions==before
    assert latency_action_window(actions,8,0.,5.)[0]==actions[:8]
    assert latency_action_window(actions,8,4.,5.)[1:]==(8,20)
    assert latency_action_window(actions[:8],8,.5,5.)[1]==0

@pytest.mark.parametrize('age,fps,steps',[(-1.,5.,8),(float('nan'),5.,8),(0.,0.,8),(0.,5.,0)])
def test_invalid_latency_window_is_rejected(age,fps,steps):
    with pytest.raises(ValueError):latency_action_window([[0.]*16]*16,steps,age,fps)


@pytest.mark.parametrize('enabled',[False,True])
def test_live_policy_timing_compensation_is_explicitly_optional(enabled):
    import io,json
    from types import SimpleNamespace
    from xr_lerobot.follow_sender import LivePolicy
    policy=LivePolicy.__new__(LivePolicy);policy.policy_fps=5.;policy.compensate_latency=enabled
    policy.job={'spec':{}}
    output=io.StringIO();policy.proc=SimpleNamespace(stdin=output)
    policy.read=lambda timeout:{'actions':[[0.]*14],'actions_postprocessed':True}
    policy.predict({'feedback_age_s':.2,'image_age_s':{'left':.3}},'test')
    payload=json.loads(output.getvalue())
    assert ('latency_compensation' in payload) is enabled
    if enabled:assert payload['latency_compensation']=={'observation_age_s':.3,'fps':5.}

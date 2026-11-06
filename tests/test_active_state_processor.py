import sys,copy
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).parents[1]/'tools'))
torch=pytest.importorskip('torch')
from active_state_processor import ActiveStateProcessorStep,select_active_state
from lerobot.processor import PolicyProcessorPipeline

@pytest.mark.parametrize('side,inactive,active',[('left',list(range(7,14))+[15],list(range(7))+[14]),('right',list(range(7))+[14],list(range(7,14))+[15])])
def test_inactive_channels_cannot_change_active_features_after_reload(tmp_path,side,inactive,active):
    # The step is persisted through the standard LeRobot pipeline, not a hidden runtime offset.
    pre=PolicyProcessorPipeline(steps=[]);select_active_state(pre,side);select_active_state(pre,side)
    assert len(pre.steps)==1
    q=torch.arange(32,dtype=torch.float32).reshape(2,16);original=q.clone();other=q.clone();other[:,inactive]+=10000
    a=pre({'observation.state':q})['observation.state'];b=pre({'observation.state':other})['observation.state']
    assert torch.equal(a,b) and torch.equal(a[:,active],q[:,active])
    assert torch.equal(q,original)
    pre.save_pretrained(tmp_path,config_filename='policy_preprocessor.json')
    loaded=PolicyProcessorPipeline.from_pretrained(tmp_path,config_filename='policy_preprocessor.json')
    assert torch.equal(a,loaded({'observation.state':q})['observation.state'])
    with pytest.raises(ValueError):select_active_state(loaded,'right' if side=='left' else 'left')


def test_both_arms_and_legacy_14_state_keep_valid_contract():
    q=torch.ones(1,14)
    assert torch.equal(ActiveStateProcessorStep('both').observation({'observation.state':q})['observation.state'],q)
    x=ActiveStateProcessorStep('left').observation({'observation.state':q})['observation.state']
    assert x[0,:7].tolist()==[1.]*7 and x[0,7:].tolist()==[0.]*7

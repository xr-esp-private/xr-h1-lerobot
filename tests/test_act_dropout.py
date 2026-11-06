import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).parents[1]/'tools'))
torch=pytest.importorskip('torch')
from act_workflow import configure_training_dropout

def test_act_dropout_override_preserves_weights_and_survives_reload(tmp_path):
    from lerobot.policies.act.configuration_act import ACTConfig
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.configs import FeatureType,PolicyFeature
    cfg=ACTConfig(device='cpu',input_features={'observation.state':PolicyFeature(type=FeatureType.STATE,shape=(16,)),'observation.images.left':PolicyFeature(type=FeatureType.VISUAL,shape=(3,32,32))},output_features={'action':PolicyFeature(type=FeatureType.ACTION,shape=(16,))},chunk_size=4,n_action_steps=4,dim_model=32,n_heads=4,dim_feedforward=64,n_encoder_layers=1,n_decoder_layers=1,use_vae=False,dropout=.1,pretrained_backbone_weights=None)
    policy=ACTPolicy(cfg);before={k:v.clone() for k,v in policy.state_dict().items()}
    assert configure_training_dropout(policy,0.)=={'dropout_before':.1,'dropout_after':0.}
    assert all(torch.equal(v,policy.state_dict()[k]) for k,v in before.items())
    raw={'observation.state':torch.zeros(1,16),'observation.images.left':torch.zeros(1,3,32,32)}
    b=raw|{'observation.images':[raw['observation.images.left']]}
    with torch.no_grad():
        policy.train();training=policy.model(b)[0];policy.eval();inference=policy.model(b)[0]
    assert torch.equal(training,inference)
    policy.save_pretrained(tmp_path);restored=ACTPolicy.from_pretrained(tmp_path,strict=True).eval()
    assert restored.config.dropout==0.
    with torch.no_grad():assert torch.equal(inference,restored.model(b)[0])
    for invalid in [True,-.1,1.,float('nan')]:
        with pytest.raises(ValueError):configure_training_dropout(policy,invalid)

import importlib.util
import json
from pathlib import Path
import pytest

spec=importlib.util.spec_from_file_location('act_workflow',Path(__file__).parents[1]/'tools/act_workflow.py')
workflow=importlib.util.module_from_spec(spec);spec.loader.exec_module(workflow)


def test_validation_holds_out_entire_recording_not_neighbour_window(tmp_path):
    root=tmp_path/'lerobot';root.mkdir()
    sources=['first']*70+['second']*3+['third']*7
    (tmp_path/'manifest.json').write_text(json.dumps({'exported_windows':[{'episode_id':s} for s in sources]}))
    split=workflow.split_episodes(root,len(sources))
    train=split['train_episodes'];validation=split['evaluation_episodes']
    assert set(train).isdisjoint(validation) and sorted(train+validation)==list(range(80))
    assert set(sources[i] for i in train).isdisjoint(sources[i] for i in validation)
    assert workflow.split_episodes(root,80)==split
    with pytest.raises(ValueError,match='数量'):workflow.split_episodes(root,79)


def test_no_silent_source_leak_for_legacy_bundle(tmp_path):
    root=tmp_path/'lerobot';root.mkdir()
    (tmp_path/'manifest.json').write_text(json.dumps({'source_kind':'h1-demonstration-bundle'}))
    with pytest.raises(ValueError,match='来源'):workflow.split_episodes(root,10)
    (tmp_path/'manifest.json').write_text('{}')
    assert workflow.split_episodes(root,3)['method']=='episode'
    with pytest.raises(ValueError):workflow.split_episodes(root,1)


def test_smoke_profile_does_not_replace_real_act_defaults():
    assert workflow.profile('act-smoke')['pretrained_backbone_weights'] is None
    production=workflow.profile('act')
    assert production['chunk_size']>production['n_action_steps']
    assert production['dropout']==0.
    assert 'normalization_mapping' not in production and 'dim_model' not in production

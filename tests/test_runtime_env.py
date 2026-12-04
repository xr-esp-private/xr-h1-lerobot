import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
REVISION = '7e241bd630a3719a56157a497ce5d08f244784f1'


def worker():
    spec = importlib.util.spec_from_file_location('official_ml_worker', ROOT / 'tools/official_ml_worker.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pypi_lerobot_061_does_not_need_a_git_commit():
    info = worker().lerobot_identity('0.6.1', {'url': 'https://pypi.org/simple/lerobot/'})
    assert info == {'lerobot': '0.6.1', 'lerobot_revision': '0.6.1'}


def test_matching_git_checkout_keeps_its_commit():
    info = worker().lerobot_identity('0.6.1', {'vcs_info': {'commit_id': REVISION}})
    assert info['lerobot_revision'] == REVISION


def test_other_git_checkout_is_refused():
    with pytest.raises(ValueError, match='revision_unverified'):
        worker().lerobot_identity('0.6.1', {'vcs_info': {'commit_id': 'abc'}})


def test_other_lerobot_version_is_refused():
    with pytest.raises(ValueError, match='version_mismatch'):
        worker().lerobot_identity('0.5.2', {})

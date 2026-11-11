import threading
from xr_lerobot.policy_replanning import LatestPrediction


def test_stopping_inflight_prediction_discards_its_result_and_joins():
    stop=threading.Event();closing=threading.Event();entered=threading.Event()
    def predict():
        entered.set()
        assert stop.wait(2.)
        return 'late'
    worker=LatestPrediction(predict,stop,closing)
    assert entered.wait(1.)
    stop.set();worker.close()
    assert not worker.thread.is_alive()
    assert worker.take(timeout=0) is None


def test_prediction_failure_is_visible_to_executor():
    stop=threading.Event();closing=threading.Event()
    def predict():raise ValueError('lost observations')
    worker=LatestPrediction(predict,stop,closing)
    worker.thread.join(1.)
    import pytest
    with pytest.raises(ValueError,match='lost observations'):worker.take()
    worker.close()

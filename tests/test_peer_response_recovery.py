import json

import httpx
import pytest

from xr_lerobot.follow_sender import PeerTarget


@pytest.mark.parametrize('error_type', [httpx.RemoteProtocolError, httpx.ReadError])
@pytest.mark.parametrize('suffix,body', [('state', None), ('recording', {'action': 'start', 'event_id': 'record-1'}), ('capture-control', {'action': 'resume', 'event_id': 'resume-1'})])
def test_response_loss_recovers_reads_and_deduplicated_capture(monkeypatch, error_type, suffix, body):
    monkeypatch.setattr('xr_lerobot.follow_sender.time.sleep', lambda _: None)
    requests=[];applied=set()
    def handler(req):
        requests.append(req)
        if body is not None:
            data=json.loads(req.content)
            applied.add(data['event_id'])
        if len(requests)==1:
            raise error_type('Server disconnected without sending a response.',request=req)
        return httpx.Response(200,json={'id':'session','capture_generation':1})
    target=PeerTarget.__new__(PeerTarget)
    with httpx.Client(base_url='https://collector:8094',transport=httpx.MockTransport(handler)) as client:
        target.client=client
        assert target.call('follow-sessions/session/'+suffix,body)['id']=='session'
    assert len(requests)==2
    assert requests[0].content==requests[1].content
    assert applied==({body['event_id']} if body is not None else set())


@pytest.mark.parametrize('path,body', [('robot-park',{'confirm':True}), ('follow-sessions/session/targets',{'event_id':'not-a-dedup-endpoint'}), ('follow-sessions/session/capture-control',{'action':'resume'})])
def test_ambiguous_motion_post_is_not_replayed(monkeypatch,path,body):
    requests=[]
    def handler(req):
        requests.append(req)
        raise httpx.RemoteProtocolError('lost response',request=req)
    target=PeerTarget.__new__(PeerTarget)
    with httpx.Client(base_url='https://collector:8094',transport=httpx.MockTransport(handler)) as client:
        target.client=client
        with pytest.raises(ValueError,match='未自动重复下发'):
            target.call(path,body)
    assert len(requests)==1


def test_response_recovery_is_bounded(monkeypatch):
    monkeypatch.setattr('xr_lerobot.follow_sender.time.sleep',lambda _:None)
    requests=[]
    def handler(req):
        requests.append(req)
        raise httpx.RemoteProtocolError('lost response',request=req)
    target=PeerTarget.__new__(PeerTarget)
    with httpx.Client(base_url='https://collector:8094',transport=httpx.MockTransport(handler)) as client:
        target.client=client
        with pytest.raises(ValueError,match='已重试3次'):
            target.call('follow-sessions/session')
    assert len(requests)==3

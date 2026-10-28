import time
import pytest
from xr_lerobot.core import Platform
from xr_lerobot.leader.handheld import decode,HANDHELD_LAYOUT,REQUEST
from xr_lerobot.leader.transport import Parser,SerialTransport
from xr_lerobot.leader.reader import Leader
from xr_lerobot.leader.native import Core
from xr_lerobot.leader.calibration import NAMES


def hand(adc=2000,joy=1600,buttons=0):
    return adc.to_bytes(2,'big')+joy.to_bytes(2,'big')+bytes([buttons,1,0,0])

def motor(j):return bytes([j,0x80,0,0x7f,0xf7,0xff,30,31])
def frame(cid,data,dlc=8):return b'\xaa\x11'+bytes([dlc])+cid.to_bytes(4,'little')+data+b'\x55'

def wait(fn):
    end=time.monotonic()+3
    while time.monotonic()<end:
        if fn():return
        time.sleep(.01)
    assert fn()

@pytest.mark.parametrize('adc,angle',[(0,-2),(2000,0),(4000,2),(4064,2)])
def test_vendor_adc_formula_and_raw_inputs(adc,angle):
    r=decode(hand(adc,2600,0b10101))
    assert r['adc1_raw']==adc and r['joy_raw']==2600
    assert r['buttons']==[True,False,True,False,True]
    assert r['j7_input_rad']==pytest.approx(angle)

@pytest.mark.parametrize('data',[b'',b'1234567',REQUEST,hand(4096),hand(2000,4096),b'\x00\x00\xff\xff\x7f\x7f\x00\x00'])
def test_invalid_frames_and_control_echo_are_rejected(data):assert decode(data) is None


def test_parser_accepts_handheld_only_as_eight_byte_feedback():
    p=Parser();data=frame(8,hand())
    assert p.feed(data[:9])==[]
    assert p.feed(data[9:])==[(8,hand())]
    assert p.feed(frame(8,REQUEST)+frame(8,hand(),7))==[]
    assert p.feed(frame(0x11,motor(1)))==[(0x11,motor(1))]


def test_fixed_handheld_request_requires_explicit_layout():
    class Serial:
        def __init__(self):self.frames=[]
        def write(self,data):self.frames.append(bytes(data));return len(data)
    t=SerialTransport.__new__(SerialTransport);t.serial=Serial();t.confirmed=True;t.handheld_enabled=False
    with pytest.raises(ValueError):t.query_handheld()
    t.handheld_enabled=True;t.confirmed=False
    with pytest.raises(ValueError):t.query_handheld()
    assert t.serial.frames==[]
    t.confirmed=True;t.query_handheld()
    f=t.serial.frames[0]
    assert len(f)==30 and int.from_bytes(f[13:17],'little')==8 and f[21:29]==REQUEST
    assert f[21:29]!=b'\xff'*7+b'\xfc'

class InputTransport:
    instances=[]
    def __init__(self,device,baud,core,confirmed):
        self.confirmed=confirmed;self.frames=[];self.last=0;self.hand_live=True;self.adc=2000;self.joy=1600;self.jitter=False;self.tick=0
        self.instances.append(self)
    def receive(self):
        now=time.monotonic()
        if now-self.last<.02:return []
        self.last=now;self.tick+=1
        adc=self.adc+(2 if self.tick%2 else -2) if self.jitter else self.adc
        return [(0x10+j,motor(j)) for j in range(1,7)]+([(8,hand(adc,self.joy))] if self.hand_live else [])
    def query(self,j):self.frames.append(('motor_status',j))
    def query_handheld(self):self.frames.append(('handheld_status',8))
    def disable(self,j):raise AssertionError('No disable allowed in official input tests')
    def close(self):pass

@pytest.fixture
def leader(tmp_path):
    p=Platform(tmp_path,{'role':'trainer','name':'test','host':'192.168.5.41','port':8092,'min_free_bytes':0,'leader_layout':HANDHELD_LAYOUT})
    m=Leader(p,InputTransport,Core)
    yield m
    m.disconnect(closing=True)


def both(m,passive=False):
    for side in ('left','right'):m.connect(side,side+'-usb',protocol_confirmed=True,query_only=True,passive_only=passive)
    wait(lambda:m.state()['raw_ready'])


def test_six_motor_plus_adc_is_fourteen_dimensions_with_true_sources(leader):
    both(leader);s=leader.state()
    assert len(s['position_rad'])==14 and s['joint_names']==NAMES
    assert s['joints'][6]['source_kind']=='handheld_adc' and s['joints'][6]['status'] is None
    assert s['joints'][6]['raw_rad']==0 and s['handheld']['left']['adc1_raw']==2000
    assert all(j['source_kind']=='damiao_motor' for j in s['joints'][:6])
    time.sleep(.08)
    for a in leader.arms.values():
        assert ('handheld_status',8) in a['transport'].frames
        assert all(i!=7 for kind,i in a['transport'].frames)
    leader.arms['left']['transport'].hand_live=False;time.sleep(.25)
    s=leader.state();assert not s['raw_ready'] and not s['joints'][6]['raw_valid']
    assert all(j['raw_valid'] for j in s['joints'][:6])
    assert not s['handheld']['left']['fresh']


def test_passive_does_not_poll_even_after_handheld_and_motor_feedback(leader):
    both(leader,passive=True);time.sleep(.08)
    assert all(not a['transport'].frames for a in leader.arms.values())


def test_legacy_calibration_cannot_silently_control_new_adc_source(leader):
    both(leader)
    leader.calibration.active={'id':'old','devices':{'left':'left-usb','right':'right-usb'},'method':'zero-direction/v1',
        'joints':{n:{'motor_reference_rad':0,'joint_reference_rad':0,'direction':1,'joint_rad_per_motor_rad':1} for n in NAMES}}
    assert not leader.state()['valid']
    leader.calibration.active['source_layout']=HANDHELD_LAYOUT
    assert leader.state()['valid']


def test_recording_preserves_raw_handheld_without_fake_action(leader):
    both(leader)
    job=leader.start_recording({'task':'official input fixture','duration_s':1},None)
    wait(lambda:leader.p.db.get('job',job['id'])['state'] in ('SUCCEEDED','FAILED'))
    import json
    rows=(leader.p.var/'datasets'/job['id']/'leader.jsonl').read_text().splitlines()
    assert rows
    for line in rows:
        r=json.loads(line);assert r['action'] is None
        assert r['leader']['handheld']['left']['adc1_raw']==2000
        assert r['leader']['joints'][6]['source_kind']=='handheld_adc'


def test_adc_quantization_noise_does_not_block_stillness(leader):
    both(leader)
    for a in leader.arms.values():a['transport'].jitter=True
    wait(lambda:all(j['capture_ready'] for j in leader.state()['joints']))
    assert leader.state()['alignment_readiness']['left_joint_1']['ready']
    leader.arms['left']['transport'].adc=2300
    wait(lambda:not leader.state()['joints'][6]['capture_ready'])


def test_zero_joy_is_fresh_data_not_missing_and_change_is_observed(leader):
    both(leader)
    leader.arms['right']['transport'].joy=0
    time.sleep(1.1)
    s=leader.state();right=s['handheld']['right']
    assert right['fresh'] and right['joy_raw']==0
    # Earlier samples can still be in the 2-second diagnostic window.
    time.sleep(1.)
    right=leader.state()['handheld']['right']
    assert right['joy_min']==right['joy_max']==0 and right['joy_changed'] is False
    leader.arms['right']['transport'].joy=1234
    wait(lambda:leader.state()['handheld']['right']['joy_changed'] is True)
    s=leader.state()
    assert s['coordinates']['input_space']=='vendor_input'
    assert s['coordinates']['requires_calibration_for_input_recording'] is False
    assert s['raw_ready'] and not s['valid']


def test_direction_hold_uses_measured_position_not_other_axes_or_velocity_flags(leader):
    both(leader)
    wait(lambda:leader.state()['joints'][0]['direction_capture_ready'])
    # Encoder velocity may report noise while angle is stable. Keep zero capture
    # strict, but direction holding uses only this axis' positional time window.
    with leader.lock:
        from collections import deque
        now=time.monotonic()
        leader.history[NAMES[0]]=deque([(now-1.1+i*.02,0.,.06) for i in range(56)],maxlen=500)
        s=leader.state()
        assert s['joints'][0]['direction_capture_ready'] is True
        assert s['joints'][0]['capture_ready'] is False
        assert s['alignment_readiness'][NAMES[0]]['ready'] is True


def test_disabled_j7_does_not_block_twelve_axis_logical_mapping_or_zero_capture(leader):
    from xr_lerobot.leader.mapping import preview
    both(leader)
    leader.mapping={'id':'hold-j7','joints':[{'source':n,'target':n,'mode':'hold' if n.endswith('_7') else 'mapped'} for n in NAMES]}
    leader.p.db.put('leader','mapping',leader.mapping)
    required=[n for n in NAMES if not n.endswith('_7')]
    for arm in leader.arms.values():arm['transport'].hand_live=False
    time.sleep(.25)
    wait(lambda:all(j['capture_ready'] for j in leader.state()['joints'] if j['name'] in required))
    leader.capture(required,'zero')
    for n in required:
        side=n.split('_')[0]
        leader.calibration.draft['joints'][n].update(verified_direction=1,direction_evidence={'name':n,'direction':1,'physical_motion_confirmed':True,'source_layout':HANDHELD_LAYOUT,'device_ids':{side:side+'-usb'}})
    leader.calibration.apply_zero_direction(True,True)
    s=leader.state();assert s['valid'] and s['control_raw_ready'] and not s['raw_ready']
    assert s['controlled_joint_names']==required
    mapped=preview(s,leader.mapping)
    assert mapped['position_rad'][6] is None and mapped['requires_follower_positions']
    job=leader.start_recording({'task':'12-axis no ADC','duration_s':1},None)
    wait(lambda:not leader.recording)
    assert leader.p.db.get('job',job['id'])['state']=='SUCCEEDED'
    import json
    m=json.loads((leader.p.var/'datasets'/job['id']/'manifest.json').read_text())
    assert m['held_joint_names']==['left_joint_7','right_joint_7']
    # Re-enabling J7 cannot silently use an absent zero/direction record.
    for row in leader.mapping['joints']:row['mode']='mapped'
    assert not leader.state()['valid']

"""Run the real ROS worker tick with deterministic IPC/clock/publishers, no ROS graph."""
import ast
import json
from pathlib import Path
import textwrap
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]


def worker_tick(monkeypatch, base=None):
    monkeypatch.syspath_prepend(str(ROOT/'tools/ros'))
    from wired_position import PositionLease
    source=(ROOT/'tools/ros/teleop_ros_worker.py').read_text()
    main=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='main')
    tick=next(n for n in main.body if isinstance(n,ast.FunctionDef) and n.name=='tick')
    tick_source=textwrap.dedent(''.join(source.splitlines(True)[tick.lineno-1:tick.end_lineno]))
    clock=[0.];incoming=[];published=[];answers=[];stopped=[]
    class IPC:
        def recv(self,size):
            if not incoming:raise BlockingIOError()
            return json.dumps(incoming.pop(0)).encode()
    lease=PositionLease()
    lease.begin({'id':'s','position_rad':[0.]*14,'limits':[(-1.,1.)]*14},[0.]*14,0.)
    def stop(reason=None):stopped.append(reason);lease.stop()
    namespace={'time':SimpleNamespace(monotonic=lambda:clock[0]),'json':json,'ipc':IPC(),
        'lease':lease,'SIDES':('left','right'),'command_monitor_healthy':True,'poll_commands':lambda:None,
        'actual_position':lambda now:[0.]*14,'feedback':{s:([0.]*7,0.) for s in ('left','right')},
        'direct_publishers':{s:SimpleNamespace(publish=lambda msg:published.append((clock[0],msg.data))) for s in ('left','right')},
        'Float64MultiArray':lambda **kw:SimpleNamespace(**kw),'Int32':lambda **kw:SimpleNamespace(**kw),
        'grip_pub':SimpleNamespace(publish=lambda msg:None),'graph':{},
        'answer':lambda packet,**kw:answers.append((packet,kw,clock[0])),
        'stop_direct':stop,'node':SimpleNamespace(get_logger=lambda:SimpleNamespace(error=lambda msg:None)),
        'rclpy':SimpleNamespace(shutdown=lambda:None),
        'base':base or SimpleNamespace(tick=lambda *a:None,close=lambda *a:None)}
    factory='def make_tick():\n    last_publish_at=None\n    published_targets=0\n    last_conflict=None\n    direct_next=0.\n'+textwrap.indent(tick_source,'    ')+'\n    return tick\n'
    exec(compile(factory,'<real-worker-tick>','exec'),namespace)
    return namespace['make_tick'](),clock,incoming,published,answers,stopped


def target(seq,at):return {'kind':'wired_target','id':'s','seq':seq,'sent_at':at,'position_rad':[at]*14}


def test_fresh_target_does_not_wait_for_an_independent_publish_slot(monkeypatch):
    tick,clock,incoming,published,answers,stopped=worker_tick(monkeypatch)
    # Producer cycles start at 0 and .010; sampling costs differ (8ms vs 1ms).
    clock[0]=.008;incoming.append(target(1,.008));tick()
    clock[0]=.012;incoming.append(target(2,.011));tick()
    assert [a[0]['seq'] for a in answers if a[1].get('delivery')=='published']==[1,2]
    assert [at for at,_ in published]==[.008,.008,.012,.012]
    clock[0]=.020;tick()
    assert len(published)==4  # silence never repeats/renews a target
    clock[0]=.170;tick()
    assert len(published)==4 and len(stopped)==1 and '断流' in stopped[0]


def test_ipc_burst_publishes_only_the_latest_fresh_target(monkeypatch):
    tick,clock,incoming,published,answers,_=worker_tick(monkeypatch)
    clock[0]=.01;incoming.extend([target(1,.008),target(2,.009)]);tick()
    assert len(published)==2
    assert [(a[0]['seq'],a[1]['ok']) for a in answers]==[(1,False),(2,True)]
    assert answers[-1][1]['diagnostics']['velocity_feedforward'] is False

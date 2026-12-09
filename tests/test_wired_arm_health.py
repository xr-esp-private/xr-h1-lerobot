"""Arm health parsing in the ROS worker, run as source with no ROS graph."""
import ast
import textwrap
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def health_callback():
    source = (ROOT / 'tools/ros/teleop_ros_worker.py').read_text()
    main = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == 'main')
    node = next(n for n in main.body if isinstance(n, ast.FunctionDef) and n.name == 'health_callback')
    chunk = textwrap.dedent(''.join(source.splitlines(True)[node.lineno - 1:node.end_lineno]))
    clock = [5.]
    namespace = {'health': {}, 'time': SimpleNamespace(monotonic=lambda: clock[0])}
    exec(chunk, namespace)
    return namespace['health_callback'], namespace['health'], clock


def status(name, *, level=0, required='0xff', online='0xff', can='true', codes='0x01,0x01,0x01,0x01,0x01,0x01,0x01'):
    values = [SimpleNamespace(key=k, value=v) for k, v in
              (('required_mask', required), ('online_mask', online), ('can_bus_ok', can), ('joint_err_codes', codes))]
    return SimpleNamespace(name=name, level=level, values=values)


def msg(*statuses):
    return SimpleNamespace(status=list(statuses))


def test_hex_one_error_codes_are_healthy():
    # 2026-12-09 现场：原厂 joint_err_codes 报 0x01（=1），旧实现要求 codes==[1]*7
    # 并把 0x01 解析成 1 后仍判不健康——实际是"无错误"的另一种写法。
    callback, health, _ = health_callback()
    callback(msg(status('left_arm'), status('right_arm')))
    assert health['left'][0] is True and health['right'][0] is True


def test_real_faults_are_still_rejected():
    callback, health, clock = health_callback()
    for bad in (status('left_arm', codes='0x01,0x02,0x01,0x01,0x01,0x01,0x01'),
                status('left_arm', online='0x7f'),
                status('left_arm', required='0x7f'),
                status('left_arm', can='false'),
                status('left_arm', level=2),
                status('left_arm', codes='')):
        health.clear()
        callback(msg(bad, status('right_arm')))
        assert health['left'][0] is False, bad
    assert health['right'][0] is True
    # A missing field must not raise; it degrades to unhealthy.
    broken = SimpleNamespace(name='left_arm', level=0, values=[SimpleNamespace(key='required_mask', value='0xff')])
    health.clear()
    callback(msg(broken))
    assert health['left'][0] is False


def test_stale_health_expires():
    callback, health, clock = health_callback()
    callback(msg(status('left_arm'), status('right_arm')))
    clock[0] += 3.
    assert health['left'][0] and clock[0] - health['left'][1] > 2.5

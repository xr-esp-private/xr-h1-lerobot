"""Real official-library ROS integration on an isolated localhost-only domain.

Uses VR input topics to avoid starting any USB/CAN program. All data/model/job
artifacts are synthetic acceptance fixtures under var/checks. No robot or remote
network endpoint participates. Run from .venv-agent, not a production service.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import shlex
import subprocess
import sys
import time
import uuid

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / 'src'))


def publisher(folder):
    assert os.environ['ROS_DOMAIN_ID'] == '83'
    assert os.environ['RMW_IMPLEMENTATION'] == 'rmw_cyclonedds_cpp'
    assert os.environ['ROS_LOCALHOST_ONLY'] == '1'
    import rclpy
    import cv2
    import numpy as np
    from sensor_msgs.msg import JointState, CompressedImage
    from std_msgs.msg import UInt8, Float32, Int32, Float64MultiArray, Empty
    from onero_h1_lerobot.config import DEFAULT_LEFT_ARM_JOINTS, DEFAULT_RIGHT_ARM_JOINTS
    from official_session_runtime import write_json
    rclpy.init()
    node = rclpy.create_node('xr_official_synthetic_acceptance')
    stats = {'ticks': 0, 'mode20': 0, 'record_data': 0, 'left_stop': 0, 'right_stop': 0}
    def receive(key, message):
        if key == 'mode20' and message.data != 20:
            return
        stats[key] += 1
    subscriptions = [node.create_subscription(Int32, '/joystick_info', lambda m: receive('mode20', m), 10),
        node.create_subscription(Float64MultiArray, '/record_data', lambda m: receive('record_data', m), 100),
        node.create_subscription(Empty, '/left_arm/stop', lambda m: receive('left_stop', m), 10),
        node.create_subscription(Empty, '/right_arm/stop', lambda m: receive('right_stop', m), 10)]
    arm_pubs = [node.create_publisher(JointState, '/' + side + '_joint_states', 20) for side in ('left', 'right')]
    gripper_pubs = [node.create_publisher(UInt8, '/' + side + '_gripper_state', 10) for side in ('left', 'right')]
    action_grips = [node.create_publisher(Float32, '/vr/' + side + '_gripper/open_ratio', 10) for side in ('left', 'right')]
    camera = node.create_publisher(CompressedImage, '/head/camera/rgb', 10)
    image = np.zeros((480, 640, 3), dtype=np.uint8); image[:, 200:260, 1] = 180
    success, encoded = cv2.imencode('.jpg', image); assert success
    encoded = encoded.tobytes()
    def tick():
        stats['ticks'] += 1
        for index, names in enumerate((DEFAULT_LEFT_ARM_JOINTS, DEFAULT_RIGHT_ARM_JOINTS)):
            joints = JointState(); joints.header.stamp = node.get_clock().now().to_msg()
            joints.name = list(names); joints.position = [.05 + i * .01 for i in range(7)]
            joints.velocity = [0.] * 7
            arm_pubs[index].publish(joints)
            state = UInt8(); state.data = (102, 153)[index]; gripper_pubs[index].publish(state)
            action = Float32(); action.data = (.4, .6)[index]; action_grips[index].publish(action)
        frame = CompressedImage(); frame.header.stamp = node.get_clock().now().to_msg()
        frame.format = 'jpeg'; frame.data = encoded; camera.publish(frame)
        if stats['ticks'] % 3 == 0:
            write_json(folder / 'publisher-state.json', stats)
    timer = node.create_timer(1 / 30, tick)
    try:
        while not (folder / 'publisher-stop').exists():
            rclpy.spin_once(node, timeout_sec=.05)
    finally:
        write_json(folder / 'publisher-state.json', stats)
        node.destroy_timer(timer); node.destroy_node(); rclpy.shutdown()


def main():
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    from xr_lerobot.core import Platform, atomic_json
    from xr_lerobot.official_workflow import shutdown_sessions
    folder = SOURCE / 'var/checks/official-training-061' / ('ros-' + uuid.uuid4().hex[:12])
    folder.mkdir()
    profile = folder / 'localhost-dds.xml'
    profile.write_text('''<CycloneDDS><Domain><General><Interfaces><NetworkInterface address="127.0.0.1"/></Interfaces><AllowMulticast>false</AllowMulticast></General><Discovery><ParticipantIndex>auto</ParticipantIndex><MaxAutoParticipantIndex>12</MaxAutoParticipantIndex><Peers><Peer Address="127.0.0.1"/></Peers></Discovery></Domain></CycloneDDS>''')
    isolated = folder / 'isolated-ros.bash'
    isolated.write_text('''source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=83
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_LOCALHOST_ONLY=1
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export ROS_STATIC_PEERS=''
unset ROS_DISCOVERY_SERVER FASTDDS_DEFAULT_PROFILES_FILE FASTRTPS_DEFAULT_PROFILES_FILE RMW_FASTRTPS_USE_QOS_FROM_XML
''' + 'export CYCLONEDDS_URI=' + shlex.quote(profile.as_uri()) + '\n')
    p = Platform(folder, {'role': 'trainer', 'name': 'isolated ROS acceptance', 'host': '127.0.0.1',
                          'port': 8092, 'min_free_bytes': 0})
    p.root = SOURCE
    python = str(SOURCE / '.venv-official/bin/python')
    # VR does not launch this sentinel. An unexpected launcher invocation fails
    # immediately, rather than finding any device or production arm executable.
    sentinel = Path('/usr/bin/false')
    p.config['official_runtime'] = {'python': python, 'ros_setup': str(isolated), 'ros_domain_id': 83,
        'rmw_implementation': 'rmw_cyclonedds_cpp', 'arm_node_executable': str(sentinel),
        'arm_node_sha256': hashlib.sha256(sentinel.read_bytes()).hexdigest()}
    p.config['official_ml'] = {'python': python, 'device': 'cpu'}
    client = TestClient(create_app(p, discovery=False), base_url='http://testserver:8092')
    argv = ['/bin/bash', '--noprofile', '--norc', '-c', 'set -e; source "$1"; shift; exec "$@"',
            'xr-isolated-publisher', str(isolated), python, str(Path(__file__)), '--publisher', str(folder)]
    def wait(predicate, seconds=90, sid=None):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if sid:
                response = client.post(f'/api/v1/official/sessions/{sid}/heartbeat')
                if response.status_code != 200:
                    job = p.db.get('job', sid)
                    if job['state'] in ('FAILED', 'INTERRUPTED', 'CANCELLED'):
                        raise RuntimeError(json.dumps(job, ensure_ascii=False))
            value = predicate()
            if value:
                return value
            time.sleep(.2)
        raise TimeoutError('isolated ROS acceptance timeout: ' + str(folder))
    def wait_job(jid):
        value = p.db.get('job', jid)
        if value['state'] in ('FAILED', 'CANCELLED', 'INTERRUPTED'):
            raise RuntimeError(json.dumps(value, ensure_ascii=False))
        return value if value['state'] == 'SUCCEEDED' else None
    with (folder / 'publisher.log').open('w') as log:
        proc = subprocess.Popen(argv, cwd=SOURCE, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            wait(lambda: (folder / 'publisher-state.json').is_file(), 15)
            response = client.post('/api/v1/official/sessions', json={'task': 'synthetic isolated ROS recording',
                'fps': 10, 'duration_s': 2, 'cameras': ['head'], 'teleop_type': 'vr', 'confirm_motion': True})
            response.raise_for_status(); sid = response.json()['id']
            wait(lambda: p.db.get('job', sid)['state'] == 'TELEOP', sid=sid)
            response = client.post(f'/api/v1/official/sessions/{sid}/episodes')
            response.raise_for_status(); eid = response.json()['id']
            manifest_path = p.var / 'datasets' / eid / 'manifest.json'
            wait(lambda: manifest_path.is_file(), sid=sid)
            client.post(f'/api/v1/official/sessions/{sid}/stop').raise_for_status()
            wait(lambda: wait_job(sid))
            manifest = json.loads(manifest_path.read_text())
            assert manifest['samples'] == 20 and manifest['quality']['videos'] == {'head': 20}
            assert manifest['owner_device_id'] == p.device_id
            assert not (p.var / 'jobs' / sid / 'owned-processes.jsonl').exists()
            response = client.post('/api/v1/training-jobs', json={'dataset_id': eid, 'preset': 'act-smoke', 'steps': 2, 'batch_size': 1})
            response.raise_for_status(); training = wait(lambda: wait_job(response.json()['id']), seconds=180)
            mid = training['model_id']
            # No command-producing node remains after recording is stopped.
            time.sleep(.3)
            before = json.loads((folder / 'publisher-state.json').read_text())
            response = client.post('/api/v1/official/policy-jobs', json={'model_id': mid, 'mode': 'observe', 'duration_s': 2})
            response.raise_for_status(); pid = response.json()['id']
            wait(lambda: wait_job(pid), sid=pid)
            time.sleep(.3)
            after = json.loads((folder / 'publisher-state.json').read_text())
            for key in ('mode20', 'record_data', 'left_stop', 'right_stop'):
                assert after[key] == before[key], (key, before, after)
            assert before['record_data'] > 20 and before['mode20'] >= 1
            assert not p.db.get('job', pid)['result']['motion_sent']
            report = {'ok': True, 'folder': str(folder), 'recording_session': sid, 'dataset_id': eid,
                      'training_job': training['id'], 'model_id': mid, 'observe_job': pid,
                      'samples': manifest['samples'], 'quality': manifest['quality'],
                      'before_observe': before, 'after_observe': after,
                      'scope': 'localhost ROS domain83 synthetic VR sources; official driver/native data/train/observe; no USB/CAN or robot'}
            atomic_json(folder / 'acceptance.json', report)
            atomic_json(folder.parent / 'latest-ros-acceptance.json', {'ok': True, 'folder': str(folder)})
            print(json.dumps({'ok': True, 'folder': str(folder)}), flush=True)
        finally:
            p.closing.set()
            shutdown_sessions(p)
            (folder / 'publisher-stop').touch()
            try: proc.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL); proc.wait(3)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--publisher':
        publisher(Path(sys.argv[2]))
    else:
        main()

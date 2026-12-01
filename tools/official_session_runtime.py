"""Process-local official session lifecycle, imported only by the isolated worker.

No ROS imports at module load. Commands are durable, sequential local JSON files;
the 100 Hz official teleop loop never waits for video encoding or HTTP polling.
"""
import hashlib
import json
import os
from pathlib import Path
import threading
import time


class SessionStopped(Exception):
    pass


def write_json(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    tmp.replace(path)


class Control:
    def __init__(self, folder, clock=time.monotonic):
        self.folder = Path(folder)
        self.clock = clock
        self.stopped = threading.Event()
        self.reason = None
        self.lock = threading.RLock()
        self.last_heartbeat = clock()
        self.heartbeat_value = None
        self.motion_sent = False

    def check(self):
        with self.lock:
            if (self.folder / 'stop.json').exists():
                self.stop('requested')
            try:
                heartbeat = (self.folder / 'heartbeat.json').read_bytes()
            except FileNotFoundError:
                heartbeat = None
            if heartbeat is not None and heartbeat != self.heartbeat_value:
                self.heartbeat_value = heartbeat
                self.last_heartbeat = self.clock()
            if self.clock() - self.last_heartbeat > 3:
                self.stop('supervisor_heartbeat_expired')
            if self.stopped.is_set():
                raise SessionStopped(self.reason)

    def stop(self, reason):
        with self.lock:
            if self.reason is None:
                self.reason = reason
            self.stopped.set()


class GatedPublisher:
    """Check at the actual publish boundary, including delayed mode-20 retries."""
    def __init__(self, publisher, control):
        self.publisher, self.control = publisher, control

    def publish(self, message):
        with self.control.lock:
            self.control.check()
            self.publisher.publish(message)
            self.control.motion_sent = True

    def __getattr__(self, name):
        return getattr(self.publisher, name)


def pin_executable(path, expected_sha):
    path = Path(path)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('official_arm_executable_missing')
    with path.open('rb') as handle:
        actual = hashlib.file_digest(handle, 'sha256').hexdigest()
    if actual != expected_sha:
        raise ValueError('official_arm_executable_hash_mismatch')
    return str(path)


def install_owned_launcher(robot_module, arm_module, control, executable, expected_sha):
    """Contain all owned descendants in the worker's process group.

    Patch this pinned adapter module only, not Python's global subprocess module.
    Never attach to an existing leader: its remaps/ownership cannot be proved.
    """
    original_subprocess = arm_module.subprocess

    class OwnedSubprocess:
        def __getattr__(self, name):
            return getattr(original_subprocess, name)

        def Popen(self, *args, **kwargs):
            control.check()
            kwargs['start_new_session'] = False
            process = original_subprocess.Popen(*args, **kwargs)
            try:
                proc = Path('/proc') / str(process.pid)
                stat = (proc / 'stat').read_text().split(') ', 1)[1].split()
                identity = {'pid': process.pid, 'start_ticks': stat[19], 'group': os.getpgrp(),
                            'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()}
                with (control.folder / 'owned-processes.jsonl').open('a') as handle:
                    handle.write(json.dumps(identity) + '\n')
                    handle.flush()
                    os.fsync(handle.fileno())
            except BaseException:
                # If ownership cannot be persisted, do not leave an untracked
                # leader running, even when startup itself succeeded.
                process.terminate()
                try: process.wait(3)
                except original_subprocess.TimeoutExpired:
                    process.kill(); process.wait(3)
                raise
            return process

    arm_module.subprocess = OwnedSubprocess()
    original_launcher = arm_module.ArmNodeLauncher

    class OwnedLauncher(original_launcher):
        def start(self):
            control.check()
            pin_executable(executable, expected_sha)
            self._executable = executable
            if self.is_running():
                raise RuntimeError('official_external_arm_process_running')
            if not super().start():
                raise RuntimeError('official_arm_process_not_started')
            control.check()
            return True

    robot_module.ArmNodeLauncher = OwnedLauncher


def install_publish_gates(robot_module, control):
    original = robot_module.H1RosClient

    class Client(original):
        def _create_publishers(self):
            super()._create_publishers()
            from std_msgs.msg import Empty
            self._xr_stop_publishers = [self.node.create_publisher(Empty, '/' + side + '_arm/stop', 1)
                                        for side in ('left', 'right')]
            for name in ('_pub_teleop_mode', '_pub_record_data', '_pub_left_arm', '_pub_right_arm',
                         '_pub_gripper', '_pub_lift', '_pub_head', '_pub_base'):
                publisher = getattr(self, name, None)
                if publisher is not None:
                    setattr(self, name, GatedPublisher(publisher, control))

        def request_stop(self):
            from std_msgs.msg import Empty
            submitted = []
            for side, publisher in zip(('left', 'right'), getattr(self, '_xr_stop_publishers', [])):
                publisher.publish(Empty())
                submitted.append(side)
            # Submission is not physical standstill feedback.
            return {'submitted_sides': submitted, 'standstill_verified': False}

    robot_module.H1RosClient = Client


class Recorder:
    def __init__(self, folder, robot, teleop, dataset_tools, control):
        self.folder, self.robot, self.teleop = Path(folder), robot, teleop
        self.dataset_class, self.frame, self.features = dataset_tools[:3]
        self.validate = dataset_tools[3] if len(dataset_tools) > 3 else None
        self.control = control
        self.thread = None
        self.stop = threading.Event()
        self.last_sent = None
        self.sent_lock = threading.Lock()
        self.error = None
        self.command_id = None

    def start(self, command):
        if self.thread and self.thread.is_alive():
            raise ValueError('official_episode_busy')
        self.control.check()
        self.stop.clear()
        self.error = None
        self.command_id = command['id']
        self.thread = threading.Thread(target=self._record, args=(command,), name='official-recorder')
        self.thread.start()

    def ack(self, command, **value):
        write_json(self.folder / 'acks' / (command['id'] + '.json'), {'id': command['id'], **value})

    def _record(self, command):
        dataset = None
        count = 0
        try:
            spec = command['spec']
            root = Path(command['dataset_path'])
            allowed = Path(command['data_root']).resolve()
            if root.exists() or not root.resolve().is_relative_to(allowed):
                raise ValueError('official_episode_path_invalid')
            features = {**self.features(self.robot.observation_features, 'observation'),
                        **self.features(self.teleop.action_features, 'action')}
            dataset = self.dataset_class.create(repo_id='xr/' + command['id'], root=str(root),
                                                fps=spec['fps'], features=features,
                                                robot_type=self.robot.name, use_videos=bool(spec['cameras']))
            self.ack(command, state='RECORDING', frames=0)
            period = 1 / spec['fps']
            deadline = time.monotonic()
            for _ in range(spec['duration_s'] * spec['fps']):
                if self.stop.is_set() or self.control.stopped.is_set():
                    break
                obs = self.robot.get_observation()
                with self.sent_lock:
                    sent = self.last_sent
                if sent is None or time.monotonic() - sent[0] > 1:
                    raise RuntimeError('official_sent_action_unavailable')
                observation = self.frame(dataset.features, obs, prefix='observation')
                action = self.frame(dataset.features, sent[1], prefix='action')
                dataset.add_frame({**observation, **action, 'task': spec['task']})
                if self.validate is not None:
                    trace = {'frame_index': count, 'recorded_monotonic': time.monotonic(),
                             'sent_action_monotonic': sent[0],
                             'observation_receipts': getattr(self.robot, 'xr_observation_receipts', lambda: {})(),
                             'ros_header_time': None}
                    with (root / 'source-receipts.jsonl').open('a') as handle:
                        handle.write(json.dumps(trace) + '\n')
                count += 1
                if count % spec['fps'] == 0:
                    self.ack(command, state='RECORDING', frames=count)
                deadline += period
                self.stop.wait(max(0, deadline - time.monotonic()))
            self.ack(command, state='FINALIZING', frames=count)
            if not count:
                raise ValueError('official_episode_empty')
            dataset.save_episode()
            dataset.finalize()
            dataset = None
            quality = self.validate(root, count, spec['cameras']) if self.validate else None
            if quality is not None:
                write_json(root / 'quality.json', quality)
            self.ack(command, state='RECORDED', frames=count, dataset_path=str(root), quality=quality)
        except Exception as exc:
            self.error = str(exc)
            self.control.stop('recording_failed')
            self.ack(command, state='FAILED', frames=count, error=str(exc))
        finally:
            if dataset is not None:
                # Flush/release resources but never label failed data trainable.
                try: dataset.finalize()
                except Exception: pass

    def finish(self):
        self.stop.set()
        if self.thread:
            self.thread.join(30)
            if self.thread.is_alive():
                raise TimeoutError('official_episode_finalize_timeout')


def run_session(request, folder, factory, control=None):
    """Factory injection supports process/lifecycle tests without ROS or motion."""
    folder = Path(folder)
    control = control or Control(folder)
    robot = teleop = recorder = None
    result = {'ok': False, 'stop': {'submitted_sides': [], 'standstill_verified': False}}
    seen = set()
    try:
        control.check()
        robot, teleop, tools = factory(request, control)
        write_json(folder / 'status.json', {'state': 'CONNECTING'})
        robot.connect()
        control.check()
        robot.enter_teleop_mode()
        control.check()
        teleop.connect()
        recorder = Recorder(folder, robot, teleop, tools, control)
        write_json(folder / 'status.json', {'state': 'TELEOP', 'standstill_verified': False})
        period = .01
        while True:
            begin = time.monotonic()
            control.check()
            action = teleop.get_action()
            sent = robot.send_action(action)
            with recorder.sent_lock:
                recorder.last_sent = (time.monotonic(), dict(sent))
            if recorder.error:
                raise RuntimeError(recorder.error)
            for path in sorted((folder / 'commands').glob('*.json')):
                if path.name in seen:
                    continue
                command = json.loads(path.read_text(encoding='utf-8'))
                if command['op'] == 'start':
                    if recorder.thread is not None and recorder.thread.is_alive():
                        continue
                    recorder.start(command)
                elif command['op'] == 'finish':
                    # Do not block the control thread on encoding/finalize.
                    if command.get('episode_id') == recorder.command_id:
                        recorder.stop.set()
                else:
                    raise ValueError('official_command_invalid')
                seen.add(path.name)
            control.stopped.wait(max(0, period - (time.monotonic() - begin)))
    except SessionStopped as exc:
        result.update(ok=str(exc) == 'requested', reason=str(exc))
        if not result['ok']:
            result['error'] = str(exc)
    except (Exception, KeyboardInterrupt) as exc:
        result.update(error=str(exc) or type(exc).__name__)
    finally:
        control.stop('session_exit')
        # Stop control before saving videos; stop submission does not assert ACK.
        if robot is not None:
            try:
                client = getattr(robot, 'client', None)
                if client is not None:
                    result['stop'] = client.request_stop()
            except Exception as exc:
                result.update(ok=False, stop_error=str(exc))
        if recorder is not None:
            try: recorder.finish()
            except Exception as exc: result.update(ok=False, recording_error=str(exc))
            if recorder.error: result.update(ok=False, recording_error=recorder.error)
        for name, item in (('teleop', teleop), ('robot', robot)):
            if item is not None:
                try: item.disconnect()
                except Exception as exc: result.update(ok=False, **{name + '_cleanup_error': str(exc)})
        result['motion_sent'] = control.motion_sent
        write_json(folder / 'result.json', result)
    return result

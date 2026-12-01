"""Official ROS observation→native processors→policy→official Robot API."""
import json
from pathlib import Path
import signal
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from official_session_runtime import Control, SessionStopped, install_publish_gates, write_json
from xr_lerobot.official_contract import FEATURE_NAMES


def factory(request, control):
    from official_runtime_probe import probe
    from official_ml_worker import environment, load_policy
    from ml_runtime import select_device, configure
    probe(); environment()
    import torch
    import onero_h1_lerobot.robot as robot_module
    from onero_h1_lerobot.config import OneroH1Config
    from onero_h1_lerobot.cli.record_episode import _import_lerobot_dataset_tools
    policy_spec = request['policy']
    execute = policy_spec['execute']
    if execute:
        install_publish_gates(robot_module, control)
    manifest = json.loads((Path(policy_spec['model_root']) / 'manifest.json').read_text())
    from xr_lerobot.official_training import verify_files, validate_model
    from xr_lerobot.artifacts import digest
    if digest(Path(policy_spec['model_root']) / 'manifest.json') != policy_spec['model_manifest_sha256']:
        raise ValueError('official_policy_model_changed')
    verify_files(Path(policy_spec['model_root']), manifest)
    validate_model(Path(policy_spec['model_root']), manifest)
    cameras = request['spec']['cameras']
    shapes = {name: tuple(manifest['observation_schema']['observation.images.' + name]['shape']) for name in cameras}
    robot = robot_module.OneroH1Robot(OneroH1Config(
        id='xr_policy_' + request['session_id'], use_cameras=bool(cameras), camera_names=tuple(cameras),
        camera_shapes=shapes, fill_missing_images=False, require_ready_observations=True,
        auto_start_arm_node=False, auto_enter_teleop=False,
        send_action=execute, send_gripper_action=execute, teleop_mode_control=execute,
        use_lift=False, use_head=False, use_base_velocity_action=False,
    ))
    device = select_device(policy_spec['device']); configure(device)
    checkpoint = Path(policy_spec['model_root']) / 'checkpoint/pretrained_model'
    policy, pre, post = load_policy(checkpoint, device)
    _, build_frame, _ = _import_lerobot_dataset_tools()
    def predict(observation):
        frame = build_frame(manifest['observation_schema'], observation, prefix='observation')
        batch = {}
        for key, value in frame.items():
            tensor = torch.as_tensor(value)
            if key.startswith('observation.images.'):
                tensor = tensor.permute(2, 0, 1).float().div(255)
            batch[key] = tensor
        batch['task'] = policy_spec['task']
        with torch.inference_mode():
            action = post(policy.select_action(pre(batch))).detach().cpu()
        if tuple(action.shape) != (1, 16) or not torch.isfinite(action).all():
            raise ValueError('official_live_action_invalid')
        return dict(zip(FEATURE_NAMES, action[0].tolist()))
    return robot, predict


def run_policy(request, folder, make=factory, control=None):
    control = control or Control(folder)
    robot = None
    execute = request['policy']['execute']
    result = {'ok': False, 'execution': execute, 'motion_sent': False,
              'stop': {'submitted_sides': [], 'standstill_verified': False}}
    try:
        control.check()
        robot, predict = make(request, control)
        control.check()
        write_json(Path(folder) / 'status.json', {'state': 'CONNECTING'})
        robot.connect()
        control.check()
        if execute:
            robot.enter_teleop_mode()
        control.check()
        write_json(Path(folder) / 'status.json', {'state': 'POLICY', 'execution': execute})
        deadline = time.monotonic() + request['policy']['duration_s']
        period = 1 / request['spec']['fps']
        frames = 0
        while time.monotonic() < deadline:
            begin = time.monotonic()
            control.check()
            observation = robot.get_observation()
            action = predict(observation)
            control.check()
            if execute:
                action = robot.send_action(action)
            frames += 1
            write_json(Path(folder) / 'policy-state.json', {'frames': frames, 'execution': execute,
                'action': action, 'standstill_verified': False})
            control.stopped.wait(max(0, period - (time.monotonic() - begin)))
        result.update(ok=True, frames=frames, reason='duration_complete')
    except SessionStopped as exc:
        result.update(ok=str(exc) == 'requested', reason=str(exc))
    except (Exception, KeyboardInterrupt) as exc:
        result['error'] = str(exc) or type(exc).__name__
    finally:
        control.stop('policy_exit')
        if robot is not None:
            if execute and getattr(robot, 'client', None) is not None:
                try: result['stop'] = robot.client.request_stop()
                except Exception as exc: result.update(ok=False, stop_error=str(exc))
            try: robot.disconnect()
            except Exception as exc: result.update(ok=False, cleanup_error=str(exc))
        result['motion_sent'] = control.motion_sent
        write_json(Path(folder) / 'result.json', result)
    return result


if __name__ == '__main__':
    request_path = Path(sys.argv[1])
    request = json.loads(request_path.read_text())
    control = Control(request_path.parent)
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: control.stop('requested'))
    result = run_policy(request, request_path.parent, control=control)
    raise SystemExit(0 if result['ok'] else 1)

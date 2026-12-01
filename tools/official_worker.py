"""Isolated pinned official teleop/record worker; never imported by FastAPI."""
import json
from pathlib import Path
import signal
import sys
import threading

# Only stdlib contracts are imported from the platform; never import its app.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from official_runtime_probe import probe
from official_session_runtime import (Control, install_owned_launcher, install_publish_gates,
                                      run_session, write_json)


def factory(request, control):
    # Check provenance again at launch, rather than trusting a historic UI probe.
    environment = probe()
    import onero_h1_lerobot.arm_node as arm_module
    import onero_h1_lerobot.robot as robot_module
    from onero_h1_lerobot.config import OneroH1Config
    from onero_h1_lerobot.teleoperator import OneroH1RosJointTeleop, OneroH1RosJointTeleopConfig
    from onero_h1_lerobot.cli.record_episode import _import_lerobot_dataset_tools
    from official_dataset_validate import validate_native

    spec, runtime = request['spec'], request['runtime']
    install_owned_launcher(robot_module, arm_module, control,
                           runtime['arm_node_executable'], runtime['arm_node_sha256'])
    install_publish_gates(robot_module, control)
    class TracedRobot(robot_module.OneroH1Robot):
        def __init__(self, config):
            super().__init__(config)
            self._xr_trace = threading.local()

        def _validate_snapshot(self, snap):
            super()._validate_snapshot(snap)
            self._xr_trace.stamps = dict(snap.get('stamps', {}))

        def xr_observation_receipts(self):
            return dict(getattr(self._xr_trace, 'stamps', {}))

    robot = TracedRobot(OneroH1Config(
        id='xr_' + request['session_id'], camera_names=tuple(spec['cameras']),
        use_cameras=bool(spec['cameras']), fill_missing_images=False,
        require_ready_observations=True, auto_enter_teleop=False,
        send_action=True, send_gripper_action=True,
        auto_start_arm_node=spec['teleop_type'] == 'homogeneous', arm_node_mode='teleop',
        arm_node_executable=runtime['arm_node_executable'],
        use_lift=False, use_head=False, use_base_velocity_action=False,
    ))
    teleop = OneroH1RosJointTeleop(OneroH1RosJointTeleopConfig(
        teleop_type=spec['teleop_type'], use_lift=False, use_head=False,
        use_base_velocity_action=False, require_fresh_action=True,
    ))
    write_json(Path(request['control_root']) / 'environment.json', environment)
    return robot, teleop, (*_import_lerobot_dataset_tools(), validate_native)


def main():
    request_path = Path(sys.argv[1])
    folder = request_path.parent
    request = json.loads(request_path.read_text(encoding='utf-8'))
    control = Control(folder)
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: control.stop('requested'))
    result = run_session(request, folder, factory, control)
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

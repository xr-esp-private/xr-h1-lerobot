"""Collector-local bridge to the existing guarded, cancellable ArmPlan actions."""
import json
import os
from pathlib import Path
import subprocess
import time


class GuardHomeStopUnconfirmed(ValueError):
    pass


def run_guarded_home(p, sides, cancel_file):
    ros = Path('/opt/ros/jazzy/setup.bash')
    workspace = Path(p.config.get('guard_home_ros_setup', p.root.parent/'xr-h1-project/install/setup.bash'))
    worker = p.root/'tools/ros/guard_home_worker.py'
    if not all(path.is_file() for path in (ros, workspace, worker)):
        raise ValueError('整机路径规划环境未安装')
    env = os.environ.copy()
    env['ROS_DOMAIN_ID'] = str(p.config.get('guard_home_ros_domain', 0))
    deadline = time.monotonic() + 350
    with (p.var/'logs/guarded-home.log').open('a') as log:
        process = subprocess.Popen(
            ['/bin/bash', '-c', 'source "$1" && source "$2" && shift 2 && exec /usr/bin/python3 "$@"',
             'guarded-home', str(ros), str(workspace), str(worker), '--cancel-file', str(cancel_file), *sides],
            env=env, stdout=subprocess.PIPE, stderr=log, text=True,
        )
        cancel_deadline = None
        while True:
            now = time.monotonic()
            if p.closing.is_set() or now >= deadline:
                cancel_file.touch(exist_ok=True)
            if cancel_file.exists():
                cancel_deadline = cancel_deadline or now + 20
                if now >= cancel_deadline:
                    process.kill()
                    process.communicate()
                    raise GuardHomeStopUnconfirmed('规划回 HOME 停止未确认，请检查整机')
            try:
                output, _ = process.communicate(timeout=.1)
                break
            except subprocess.TimeoutExpired:
                continue
        try:
            result = json.loads(output.splitlines()[-1])
        except (IndexError, ValueError) as exc:
            raise GuardHomeStopUnconfirmed('未收到规划执行的结束确认') from exc
        if process.returncode != 0 or result.get('stop_unconfirmed'):
            raise GuardHomeStopUnconfirmed(result.get('message') or '未确认整机停止')
        if not result.get('ok'):
            raise ValueError(result.get('message') or '回 HOME 未完成')
        if result.get('completed') != list(sides):
            raise ValueError('整机未确认所有计划完成')
        return result

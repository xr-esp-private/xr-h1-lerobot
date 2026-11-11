"""Request guard-certified HOME trajectories. Never send raw joint commands."""
import argparse
import json
import signal
import time
from pathlib import Path


class StopUnconfirmed(RuntimeError):
    pass


def main():
    import rclpy
    from action_msgs.msg import GoalStatus
    from rclpy.action import ActionClient
    from xr_arm_msgs.action import ArmPlan, ArmPlanRun

    args = argparse.ArgumentParser()
    args.add_argument('--plan-only', action='store_true')
    args.add_argument('--cancel-file', required=True, type=Path)
    args.add_argument('sides', nargs='+', choices=('left', 'right'))
    options = args.parse_args()
    stop_requested = False

    def signal_stop(*_):
        nonlocal stop_requested
        stop_requested = True

    def cancelled():
        return stop_requested or options.cancel_file.exists()

    rclpy.init()
    signal.signal(signal.SIGTERM, signal_stop)
    signal.signal(signal.SIGINT, signal_stop)
    node = rclpy.create_node('xr_guarded_home')
    planner = ActionClient(node, ArmPlan, '/xr/motion/request/arm/plan')
    runner = ActionClient(node, ArmPlanRun, '/xr/motion/request/arm/plan_run')

    def action(client, goal, timeout, *, motion=False):
        available_until = time.monotonic() + 5
        while not client.wait_for_server(timeout_sec=.2):
            if cancelled():raise RuntimeError('回 HOME 已取消')
            if time.monotonic() >= available_until:raise RuntimeError('整机路径规划服务不可用')
        if cancelled():raise RuntimeError('回 HOME 已取消')
        try:
            sent = client.send_goal_async(goal)
            rclpy.spin_until_future_complete(node, sent, timeout_sec=5)
            handle = sent.result() if sent.done() else None
        except Exception as exc:
            if motion:raise StopUnconfirmed('未确认整机执行请求状态') from exc
            raise
        if not sent.done():
            if motion:raise StopUnconfirmed('整机执行请求结果未知')
            raise RuntimeError('路径规划请求超时')
        if handle is None or not handle.accepted:raise RuntimeError('整机拒绝规划或执行请求')
        deadline = time.monotonic() + timeout
        stop_reason = None
        try:
            result = handle.get_result_async()
            while not result.done():
                if cancelled() or time.monotonic() >= deadline:
                    stop_reason = '回 HOME 已取消' if cancelled() else '回 HOME 超时'
                    handle.cancel_goal_async()
                    rclpy.spin_until_future_complete(node, result, timeout_sec=12)
                    break
                rclpy.spin_once(node, timeout_sec=.05)
            if not result.done():raise RuntimeError('未收到动作结束确认')
            reply = result.result()
            terminal = (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED, GoalStatus.STATUS_ABORTED)
            if reply is None or reply.status not in terminal:raise RuntimeError('动作未进入终态')
        except Exception as exc:
            if motion:raise StopUnconfirmed('路径执行停止未确认') from exc
            raise
        if stop_reason:raise RuntimeError(stop_reason)
        return reply.result

    completed = []
    plans = []
    try:
        # The other arm is stationary during each certified plan and execution.
        for side in options.sides:
            goal = ArmPlan.Goal()
            goal.side = side
            goal.style = goal.STYLE_WAYPOINT
            goal.target_kind = goal.TARGET_JOINTS
            goal.target_joint_rads = [0.] * 7
            goal.tool_mode = 'flange'
            goal.wrist_roll_rad = float('nan')
            plan = action(planner, goal, 45)
            if (not plan.planned or not plan.plan_id or plan.goal_verdict != 'OK'
                    or len(plan.path_verdicts) != plan.waypoint_count or any(plan.path_verdicts)):
                raise RuntimeError(side + '臂未找到校验通过的 HOME 路径：' + (plan.reason or plan.message or plan.goal_verdict))
            plans.append({'side':side,'waypoints':plan.waypoint_count,'goal_verdict':plan.goal_verdict})
            if options.plan_only:continue
            execute = ArmPlanRun.Goal()
            execute.plan_ids = [plan.plan_id]
            result = action(runner, execute, 100, motion=True)
            if not result.ok or list(result.sides) != [side]:
                raise RuntimeError(side + '臂回 HOME 失败：' + (result.message or '、'.join(result.reasons)))
            completed.append(side)
        print(json.dumps({'ok': True, 'completed': completed, 'plans': plans}), flush=True)
    except Exception as exc:
        print(json.dumps({'ok': False, 'completed': completed, 'message': str(exc),
                          'stop_unconfirmed': isinstance(exc, StopUnconfirmed)}, ensure_ascii=False), flush=True)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()

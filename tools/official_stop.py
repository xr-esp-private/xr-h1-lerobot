"""Emergency stop only: no robot/leader construction and no mode handshake."""
import json
from pathlib import Path
import sys
import time


def main(output):
    result = {'submitted_sides': [], 'standstill_verified': False}
    node = None
    try:
        import rclpy
        from std_msgs.msg import Empty
        rclpy.init()
        node = rclpy.create_node('xr_official_session_stop')
        pubs = [(side, node.create_publisher(Empty, '/' + side + '_arm/stop', 1))
                for side in ('left', 'right')]
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and any(p.get_subscription_count() == 0 for _, p in pubs):
            rclpy.spin_once(node, timeout_sec=.05)
        for _ in range(3):
            for side, pub in pubs:
                pub.publish(Empty())
                if side not in result['submitted_sides']:
                    result['submitted_sides'].append(side)
            rclpy.spin_once(node, timeout_sec=.05)
        result['subscriber_sides'] = [side for side, p in pubs if p.get_subscription_count() > 0]
    except Exception as exc:
        result['error'] = str(exc)
    finally:
        if node is not None:
            node.destroy_node()
        if 'rclpy' in locals() and rclpy.ok():
            rclpy.shutdown()
    Path(output).write_text(json.dumps(result), encoding='utf-8')
    return 0 if len(result['submitted_sides']) == 2 else 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1]))

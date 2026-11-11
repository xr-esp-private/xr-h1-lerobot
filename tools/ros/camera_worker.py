"""ROS-only camera subprocess: subscribe vendor CompressedImage topics on domain 0.

The platform process never imports rclpy; JPEG frames with the vendor's own
header stamps cross a socketpair. Mirrors tools/ros/teleop_ros_worker.py.
"""
import argparse
import base64
import json
import socket
import threading
import time
import traceback

TOPICS = {"left": "/left/camera/rgb", "right": "/right/camera/rgb", "head": "/head/camera/rgb"}
# Pipeline delay estimate: (recv_mono - stamp) is [clock_offset + delay]; the
# running minimum tracks the clock offset, so the live surplus is the delay.
WINDOW = 240


def main():
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import CompressedImage

    parser = argparse.ArgumentParser()
    parser.add_argument("--fd", type=int, required=True)
    args = parser.parse_args()
    ipc = socket.socket(fileno=args.fd)
    # JPEG应答数百KB,超过unix数据报上限(rmem_max≈208KB):用字节流+长度前缀。
    ipc.setblocking(True)
    ipc.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
    ipc.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)

    state = {name: {"jpeg": None, "seq": 0, "stamp_ns": 0, "recv_ns": 0,
                    "raw_off": [], "delay_ns": None} for name in TOPICS}
    lock = threading.Lock()

    rclpy.init()
    node = Node("xr_lerobot_camera_feed")
    # 订阅只在录制期间开启:3路30Hz压缩流常驻反序列化要吃掉近一个核。
    # IPC线程只置标志,由spin线程内的定时器执行图的创建/销毁(rclpy非线程安全)。
    subscriptions = []
    # cameras=None订阅全部(录制语义)；策略观测只订所需相机，省反序列化CPU
    desired = {"on": False, "cameras": None}

    def on_frame(message, name):
        recv = time.monotonic_ns()
        stamp = int(message.header.stamp.sec) * 1_000_000_000 + int(message.header.stamp.nanosec)
        with lock:
            s = state[name]
            s["jpeg"] = bytes(message.data)
            s["seq"] += 1
            s["stamp_ns"] = stamp
            s["recv_ns"] = recv
            if stamp:
                s["raw_off"].append(recv - stamp)
                if len(s["raw_off"]) > WINDOW:
                    s["raw_off"].pop(0)
                # delay = current surplus over the fastest observed transit
                s["delay_ns"] = s["raw_off"][-1] - min(s["raw_off"])

    def _wanted():
        names = desired.get("cameras")
        return {n: t for n, t in TOPICS.items() if names is None or n in names}

    def apply_subscriptions():
        wanted = _wanted() if desired["on"] else {}
        current = {sub[0] for sub in subscriptions}
        if current != set(wanted):
            while subscriptions:
                node.destroy_subscription(subscriptions.pop()[1])
            for name, topic in wanted.items():
                subscriptions.append((name, node.create_subscription(
                    CompressedImage, topic,
                    lambda m, n=name: on_frame(m, n),
                    qos_profile_sensor_data)))

    node.create_timer(0.1, apply_subscriptions)

    def spin():
        try:
            rclpy.spin(node)
        except Exception:
            traceback.print_exc()
            # A live IPC loop with a dead ROS thread would serve stale frames forever.
            ipc.shutdown(socket.SHUT_RDWR)

    threading.Thread(target=spin, daemon=True).start()

    def send(value):
        payload = json.dumps(value, allow_nan=False).encode()
        try:
            ipc.send(len(payload).to_bytes(4, "big") + payload)
        except OSError:
            raise SystemExit(0)

    send({"kind": "ready"})

    while True:
        chunks = b""
        while not chunks.endswith(b"\n"):
            part = ipc.recv(65536)
            if not part:
                raise SystemExit(0)
            chunks += part
        try:
            packet = json.loads(chunks)
        except ValueError:
            continue
        if packet.get("kind") == "sub":
            desired["on"] = packet.get("on") is True
            cameras = packet.get("cameras")
            if cameras is not None:
                cameras = [c for c in cameras if c in TOPICS] or None
            desired["cameras"] = cameras
            send({"kind": "ack", "on": desired["on"], "cameras": desired["cameras"]})
            continue
        if packet.get("kind") != "frame":
            continue
        name = packet.get("camera")
        if name not in TOPICS:
            send({"kind": "frame", "camera": name, "error": "unknown_camera"})
            continue
        with lock:
            s = state[name]
            jpeg = s["jpeg"]
            reply = {"kind": "frame", "camera": name, "seq": s["seq"],
                     "stamp_ns": s["stamp_ns"], "recv_ns": s["recv_ns"],
                     "delay_ns": s["delay_ns"]}
        if jpeg is None:
            reply["error"] = "no_frame_yet"
        else:
            reply["jpeg_b64"] = base64.b64encode(jpeg).decode()
        send(reply)


if __name__ == "__main__":
    main()

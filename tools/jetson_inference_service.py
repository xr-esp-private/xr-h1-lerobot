#!/usr/bin/env python3
"""Run the headless Jetson inference service. No web server is started."""
import argparse
import json
from pathlib import Path

from xr_lerobot.jetson_inference import load_service_settings, serve


def main():
    parser = argparse.ArgumentParser(description="只接受整机命令的计算板推理服务")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--once", action="store_true", help="服务一次连接后退出，供测试使用")
    args = parser.parse_args()
    settings = load_service_settings(json.loads(args.config.read_text()))
    serve(settings, once=args.once)


if __name__ == "__main__":
    main()

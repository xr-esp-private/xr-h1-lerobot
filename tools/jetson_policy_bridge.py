#!/usr/bin/env python3
"""RK-side stand-in for live_policy_worker.

It speaks the same stdin/stdout lines as the local worker. Observations stay
on this process; the Jetson service performs the model pass and its logs are
written to stderr so the existing run window can show them.
"""
from xr_lerobot.jetson_inference import bridge_main


if __name__ == "__main__":
    bridge_main()

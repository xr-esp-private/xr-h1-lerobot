"""The teaching machine has one interpreter: the official H1 LeRobot venv."""
import os
from pathlib import Path

# Pins already installed by setup_arm_env.sh. Our installer must not move them.
OFFICIAL_TORCH = '2.8.0'
OFFICIAL_TORCHVISION = '0.23.0'
OFFICIAL_LEROBOT = '0.6.1'
# Series bounds, not bare ==2.8.0: the official wheel is 2.8.0+cpu or 2.8.0+cu128.
PROTECTED = (
    f'torch>={OFFICIAL_TORCH},<2.9',
    f'torchvision>={OFFICIAL_TORCHVISION},<0.24',
    f'lerobot=={OFFICIAL_LEROBOT}',
)
# Web packages that the official env does not ship. Lower bounds only, so a
# newer copy already required by LeRobot is left in place.
APP_PACKAGES = (
    'fastapi>=0.115.12',
    'uvicorn>=0.34.2',
    'httpx>=0.28.1',
    'zeroconf>=0.147.0',
    'cryptography>=44.0.3',
    'pydantic>=2.11.4',
    'pyserial>=3.5',
)


def official_venv() -> Path:
    """Directory created by the official installer, usually ~/.venvs/h1-lerobot."""
    configured = os.environ.get('H1_LEROBOT_VENV')
    if configured:
        return Path(configured).expanduser()
    return Path.home() / '.venvs' / 'h1-lerobot'


def official_python() -> Path:
    return official_venv() / 'bin' / 'python'

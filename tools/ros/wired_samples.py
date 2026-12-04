"""Read publisher identity using the installed ROS Jazzy C headers."""

import ctypes
import hashlib
from pathlib import Path
import subprocess
import tempfile


def _library(cache):
    source = Path(__file__).with_suffix(".c")
    ros = Path("/opt/ros/jazzy")
    header = ros / "include/rmw/rmw/types.h"
    key = hashlib.sha256(source.read_bytes() + header.read_bytes()).hexdigest()[:16]
    destination = cache / f"wired-samples-{key}.so"
    if not destination.is_file():
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            output = Path(folder) / destination.name
            headers = [f"-I{path}" for path in sorted((ros / "include").iterdir()) if path.is_dir()]
            subprocess.run(["cc", "-std=c11", "-O2", "-fPIC", "-shared", *headers,
                            str(source), "-o", str(output), f"-L{ros / 'lib'}", "-lrcl", "-lrcutils"],
                           check=True, timeout=15)
            output.replace(destination)
    return ctypes.CDLL(str(destination))


class SampleReader:
    def __init__(self, cache):
        self.lib = _library(Path(cache))
        self.lib.xr_sample_reader_create.restype = ctypes.c_void_p
        self.lib.xr_sample_reader_destroy.argtypes = (ctypes.c_void_p,)
        self.lib.xr_sample_reader_destroy.restype = None
        self.lib.xr_sample_gid_size.restype = ctypes.c_size_t
        self.lib.xr_sample_take.argtypes = (ctypes.c_void_p, ctypes.c_void_p,
                                             ctypes.c_void_p, ctypes.POINTER(ctypes.c_int32))
        self.gid = ctypes.create_string_buffer(self.lib.xr_sample_gid_size())
        self.handle = self.lib.xr_sample_reader_create()
        if not self.handle:
            raise RuntimeError("无法初始化原厂控制话题监测")

    def take(self, subscription, *, integer=False):
        handle = subscription.handle
        with handle:
            value = ctypes.c_int32() if integer else None
            result = self.lib.xr_sample_take(self.handle, handle.pointer, self.gid,
                                             ctypes.byref(value) if integer else None)
        if result < 0:
            raise RuntimeError(f"读取原厂控制话题失败（rcl {result}）")
        return (self.gid.raw, value.value if integer else None) if result else None

    def close(self):
        self.lib.xr_sample_reader_destroy(self.handle)

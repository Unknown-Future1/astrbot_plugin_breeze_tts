"""同步资源查询，由服务调度层在线程池调用。"""

from __future__ import annotations
import os
import subprocess

# 启动显存和物理内存估算（MB）。显存另预留 512 MB。
_MODEL_MEMORY = {
    "f16": (7000, 8100),
    "q8_0": (3420, 4200),
    "q6_k": (2920, 3700),
    "q4_k": (2420, 3200),
    "q3_k": (2100, 2900),
    "q2_k": (1800, 2500),
}
COMMIT_SAFE_MB = 1536


def _model_tag(model_file, model_dir) -> str:
    """取模型文件名（小写）；没填就扫描目录里第一个 gguf。"""
    name = str(model_file or "").lower()
    if name:
        return name
    try:
        files = sorted(f.lower() for f in os.listdir(model_dir) if f.lower().endswith(".gguf"))
        return files[0] if files else ""
    except OSError:
        return ""


def required_memory(model_file, model_dir):
    tag = _model_tag(model_file, model_dir)
    vram, ram = next(
        (sizes for key, sizes in _MODEL_MEMORY.items() if key in tag), _MODEL_MEMORY["q8_0"]
    )
    return vram + 512, ram


def available_memory(gpu):
    vram = _free_vram_mb(gpu)
    ram, commit = _memory_mb()
    return vram, ram, commit


def _memory_mb():
    """一次系统查询同时取物理内存与提交余量。"""
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None, None
        return status.ullAvailPhys // (1024 * 1024), status.ullAvailPageFile // (1024 * 1024)
    except Exception:  # noqa: BLE001
        return None, None


def _free_vram_mb(gpu) -> int | None:
    """读当前显卡剩余显存（MB）：优先 PDH（A/N 通吃），失败再退回 nvidia-smi。"""
    try:
        value = gpu.free_mb()
        if value is not None:
            return value
    except Exception:  # noqa: BLE001
        pass
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.free",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=0x08000000,
        )
        lines = [x.strip() for x in out.stdout.splitlines() if x.strip()]
        return int(lines[0]) if lines else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

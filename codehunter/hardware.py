"""Report the hardware and decoder capabilities the current process can see."""
import json
import os
import platform

import av
from av.codec.hwaccel import hwdevices_available


def process_cpu_count():
    if counter := getattr(os, "process_cpu_count", None):
        return counter()
    if affinity := getattr(os, "sched_getaffinity", None):
        try:
            return len(affinity(0))
        except OSError:
            pass
    return None


def windows_physical_memory():
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.DWORD),
            ("memory_load", wintypes.DWORD),
            ("total_physical", ctypes.c_uint64),
            ("available_physical", ctypes.c_uint64),
            ("total_page_file", ctypes.c_uint64),
            ("available_page_file", ctypes.c_uint64),
            ("total_virtual", ctypes.c_uint64),
            ("available_virtual", ctypes.c_uint64),
            ("available_extended_virtual", ctypes.c_uint64),
        ]

    query = ctypes.WinDLL("Kernel32", use_last_error=True).GlobalMemoryStatusEx
    query.argtypes = [ctypes.POINTER(MemoryStatus)]
    query.restype = wintypes.BOOL
    status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    return status.total_physical if query(ctypes.byref(status)) else None


def physical_memory(system):
    if system == "Windows":
        return windows_physical_memory()
    if query := getattr(os, "sysconf", None):
        try:
            pages, size = query("SC_PHYS_PAGES"), query("SC_PAGE_SIZE")
        except (ValueError, OSError):
            return None
        if pages > 0 and size > 0:
            return pages * size
    return None


def coreml_devices(system):
    if system != "Darwin":
        return None
    try:
        from CoreML import MLModel
    except ImportError:
        return None
    if query := getattr(MLModel, "availableComputeDevices", None):
        return sorted({str(device.className()) for device in query()})
    return None


def inventory():
    """Collect host information without changing the engine or scan settings."""
    system = platform.system()
    return {
        "system": system,
        "architecture": platform.machine(),
        "system_release": platform.release(),
        "python_version": platform.python_version(),
        "logical_cpu_count": os.cpu_count(),
        "process_cpu_count": process_cpu_count(),
        "physical_memory_bytes": physical_memory(system),
        "pyav_version": av.__version__,
        "ffmpeg_library_versions": dict(av.library_versions),
        "compiled_decoder_devices": sorted(set(hwdevices_available())),
        "coreml_compute_devices": coreml_devices(system),
    }


if __name__ == "__main__":
    print(json.dumps(inventory(), indent=2))

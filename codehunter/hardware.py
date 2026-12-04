"""Report the hardware and decoder capabilities the current process can see."""
import argparse
import json
import os
import platform
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import av
from av.codec.hwaccel import hwdevices_available

from .engines import ocr_available, default_registry
from .resources import suggested_budget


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


def command_output(arguments):
    try:
        return subprocess.check_output(arguments, stderr=subprocess.DEVNULL, encoding="utf-8", timeout=5)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None


def host_cpu_name(system):
    if system == "Darwin":
        return (command_output(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]) or "").strip() or None
    if system == "Linux":
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                label, _, value = line.partition(":")
                if label.strip() in {"model name", "Hardware"} and value.strip():
                    return value.strip()
        except OSError:
            pass
    return platform.processor() or None


def gpu_inventory(system):
    if system == "Linux":
        devices = []
        for card in sorted(Path("/sys/class/drm").glob("card[0-9]*")):
            if not card.name[4:].isdigit():
                continue
            try:
                vendor = (card / "device/vendor").read_text().strip()
                device = (card / "device/device").read_text().strip()
            except OSError:
                continue
            devices.append({"adapter": card.name, "vendor_id": vendor, "device_id": device})
        return devices if Path("/sys/class/drm").is_dir() else None
    if system == "Darwin":
        output = command_output(["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"])
        if output is not None:
            rows = json.loads(output).get("SPDisplaysDataType", ())
            return [{"name": row["_name"]} for row in rows if row.get("_name")]
    if system == "Windows":
        output = command_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                 "$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new(); "
                                 "@(Get-CimInstance Win32_VideoController | Select-Object Name) | ConvertTo-Json -Compress"])
        if output:
            rows = json.loads(output)
            if isinstance(rows, dict):
                rows = [rows]
            return [{"name": row["Name"]} for row in rows if row.get("Name")]
    return None


def inventory():
    """Collect host information without changing the engine or scan settings."""
    system = platform.system()
    cpu_count = os.cpu_count()
    available_cpus = process_cpu_count()
    memory = physical_memory(system)
    try:
        gpus = gpu_inventory(system)
    except (ValueError, TypeError):
        gpus = None
    return {
        "system": system,
        "architecture": platform.machine(),
        "system_release": platform.release(),
        "python_version": platform.python_version(),
        "cpu_name": host_cpu_name(system),
        "logical_cpu_count": cpu_count,
        "process_cpu_count": available_cpus,
        "physical_memory_bytes": memory,
        "gpu_adapters": gpus,
        "suggested_workspace_budget": asdict(suggested_budget(available_cpus or cpu_count, memory)),
        "pyav_version": av.__version__,
        "ffmpeg_library_versions": dict(av.library_versions),
        "compiled_decoder_devices": sorted(set(hwdevices_available())),
        "coreml_compute_devices": coreml_devices(system),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", choices=("vision", "paddle"), action="append", default=[])
    parser.add_argument("--paddle-model-root", type=Path,
                        help="Directory containing both installed PaddleOCR model folders.")
    args = parser.parse_args()
    if "paddle" in args.probe and args.paddle_model_root is None:
        parser.error("--probe paddle requires --paddle-model-root with local models.")
    report = inventory()
    registry = default_registry()
    report["ocr_engines"] = {name: {**registry.limits(name), "dependencies_present": ocr_available(name),
                                    "probe": "not_run"}
                             for name in ("vision", "paddle")}
    if args.probe:
        from .ocr_probe import run_probe

        for name in dict.fromkeys(args.probe):
            report["ocr_engines"][name].update(run_probe(name, args.paddle_model_root))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

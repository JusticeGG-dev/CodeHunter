"""Small, read-only host and process-tree resource sampler."""
import ctypes
from dataclasses import asdict, dataclass
import os
import platform
from pathlib import Path
import threading
import time

import psutil


MIB = 1024**2
DRM = Path("/sys/class/drm")


class AnalysisPaused(Exception):
    """Stop at a checkpoint and retain the evidence already written."""


@dataclass(frozen=True)
class ResourceSample:
    tree_rss_bytes: int
    root_rss_bytes: int
    tree_virtual_bytes: int
    processes: int
    tree_cpu_percent: float | None
    ram_total_bytes: int
    ram_available_bytes: int
    swap_used_bytes: int
    swap_growth_bytes: int
    pressure: str
    cpu_percent: float | None = None
    gpu_percent: float | None = None
    temperature_c: float | None = None


@dataclass(frozen=True)
class ResourceLimits:
    max_rss_mib: int
    min_available_mib: int
    max_swap_growth_mib: int
    work_on_warning: bool = False

    def __post_init__(self):
        if any(type(value) is not int or value < 1
               for value in (self.max_rss_mib, self.min_available_mib, self.max_swap_growth_mib)):
            raise ValueError("Los límites de memoria deben ser cantidades positivas en MiB.")

    def stop_reason(self, sample):
        if sample is None:
            return "telemetry_unavailable"
        if sample.pressure != "normal" and not (self.work_on_warning and sample.pressure == "warning"):
            return "memory_pressure"
        if sample.ram_available_bytes < self.min_available_mib * MIB:
            return "available_memory"
        if sample.tree_rss_bytes >= self.max_rss_mib * MIB:
            return "tree_rss"
        if sample.swap_growth_bytes >= self.max_swap_growth_mib * MIB:
            return "swap_growth"
        return None

    def limited_headroom(self, sample):
        return (sample is not None and
                (sample.pressure != "normal"
                 or sample.tree_rss_bytes >= self.max_rss_mib * MIB * 0.75
                 or sample.ram_available_bytes < self.min_available_mib * MIB * 1.5))


def apple_pressure():
    try:
        read = ctypes.CDLL(None).sysctlbyname
        read.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                         ctypes.c_void_p, ctypes.c_size_t]
        read.restype = ctypes.c_int
        result = ctypes.c_int()
        size = ctypes.c_size_t(ctypes.sizeof(result))
        if read(b"kern.memorystatus_vm_pressure_level", ctypes.byref(result), ctypes.byref(size), None, 0) == 0:
            return {1: "normal", 2: "warning", 4: "critical"}.get(result.value)
    except (AttributeError, OSError):
        pass
    return None


def linux_pressure():
    try:
        data = Path("/proc/pressure/memory").read_text()
        fields = dict(item.split("=", 1) for item in next(line for line in data.splitlines()
                       if line.startswith("full ")).split()[1:])
        if float(fields["avg10"]) >= 5:
            return "critical"
        if float(fields["avg10"]) >= 1:
            return "warning"
        return "normal"
    except (OSError, ValueError, StopIteration, KeyError):
        return None


def system_pressure(memory, system):
    pressure = {"Darwin": apple_pressure, "Linux": linux_pressure}.get(system)
    native = pressure() if pressure is not None else None
    if memory.available < max(256 * MIB, memory.total * 0.04):
        return "critical"
    if native in ("critical", "warning"):
        return native
    if memory.available < max(512 * MIB, memory.total * 0.08):
        return "warning"
    return "normal"


def linux_sensors():
    readings = []
    for path in DRM.glob("card[0-9]*/device/gpu_busy_percent"):
        try:
            value = int(path.read_text().strip())
        except (OSError, ValueError):
            continue
        if 0 <= value <= 100:
            readings.append(value)
    try:
        temperatures = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        temperatures = {}
    groups = ("coretemp", "k10temp", "zenpower", "cpu_thermal")
    hottest = max((value.current for group in groups for value in temperatures.get(group, ())
                   if 0 <= value.current <= 150), default=None)
    return max(readings, default=None), hottest


class ResourceMonitor:
    """A single sampler per owner. Shared RSS and virtual reservations are kept distinct."""

    def __init__(self, *, pid=None, interval=1):
        self.root = psutil.Process(os.getpid() if pid is None else pid)
        self.system = platform.system()
        self.interval = interval
        self._sample = None
        self.last_capture = 0.0
        self.peak_tree_rss_bytes = 0
        self.previous_cpu = {}
        self.previous_time = None
        self.swap_baseline = None
        self.stopped = threading.Event()
        self.thread = None

    @property
    def sample(self):
        if time.monotonic() - self.last_capture > self.interval * 3:
            return None
        return self._sample

    def capture(self):
        memory = psutil.virtual_memory()
        swap = psutil.swap_memory().used
        if self.swap_baseline is None:
            self.swap_baseline = swap
        now = time.monotonic()
        rss = virtual = processes = root_rss = 0
        cpu = {}
        for process in [self.root, *self.root.children(recursive=True)]:
            try:
                with process.oneshot():
                    info = process.memory_info()
                    times = process.cpu_times()
                    cpu[process.pid, process.create_time()] = times.user + times.system
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                if process == self.root:
                    raise
                continue
            if process == self.root:
                root_rss = info.rss
            rss += info.rss
            virtual += info.vms
            processes += 1
        cpu_use = None
        if self.previous_time is not None and now > self.previous_time:
            delta = sum(max(0, seconds - self.previous_cpu[key])
                        for key, seconds in cpu.items() if key in self.previous_cpu)
            cpu_use = round(100 * delta / (now - self.previous_time), 1)
        self.previous_cpu, self.previous_time = cpu, now
        gpu, temperature = linux_sensors() if self.system == "Linux" else (None, None)
        sample = ResourceSample(rss, root_rss, virtual, processes, cpu_use,
                                memory.total, memory.available, swap, max(0, swap - self.swap_baseline),
                                system_pressure(memory, self.system), psutil.cpu_percent(), gpu, temperature)
        self._sample = sample
        self.last_capture = time.monotonic()
        self.peak_tree_rss_bytes = max(self.peak_tree_rss_bytes, rss)
        return sample

    def start(self, on_sample):
        self.capture()

        def run():
            while not self.stopped.wait(self.interval):
                try:
                    self.capture()
                except (psutil.Error, OSError):
                    self._sample = None
                on_sample()

        self.thread = threading.Thread(target=run, name="codehunter-resources", daemon=True)
        self.thread.start()

    def close(self):
        self.stopped.set()
        if self.thread is not None:
            self.thread.join()

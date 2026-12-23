"""Admission limits for Workspace workers and exact-cache reservations."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ResourceBudget:
    workers: int = 4
    cache_mib: int = 512

    def __post_init__(self):
        if type(self.workers) is not int or not 1 <= self.workers <= 4:
            raise ValueError("El presupuesto de OCR admite de 1 a 4 trabajadores.")
        if type(self.cache_mib) is not int or not 0 <= self.cache_mib <= 512:
            raise ValueError("El presupuesto de caché admite de 0 a 512 MiB.")

    def allows(self, configurations):
        return (sum(config["workers"] for config in configurations) <= self.workers and
                sum(config.get("reuse_cache_mib", 0) for config in configurations) <= self.cache_mib)


def suggested_budget(cpu_count, physical_bytes):
    """Offer conservative admission limits without changing any job's OCR settings."""
    gib = 1024**3
    if cpu_count is None or physical_bytes is None or cpu_count < 4 or physical_bytes < 8 * gib:
        return ResourceBudget(1, 0)
    if cpu_count < 8 or physical_bytes < 16 * gib:
        return ResourceBudget(2, 64)
    return ResourceBudget(4, 256)


def resource_profile(name, physical_bytes):
    """Return admission limits, plus resident, host-headroom and swap-growth limits in MiB."""
    from .resource_monitor import MIB, ResourceLimits

    limits = {
        "eco": (ResourceBudget(1, 0), 1536, 2048, 256),
        "balanced": (ResourceBudget(2, 64), 2560, 2048, 384),
        "performance": (ResourceBudget(4, 256), 4096, 2048, 512),
        "default": (ResourceBudget(), 2560, 2048, 384),
    }
    admission, rss, reserve, swap = limits["balanced" if name == "custom" else name]
    if physical_bytes:
        rss = min(rss, max(512, physical_bytes // (4 * MIB)))
        reserve = min(reserve, max(512, physical_bytes // (8 * MIB)))
    # Desktop systems often report a warning with memory still available. The profile nobody chose keeps working.
    return admission, ResourceLimits(rss, reserve, swap, work_on_warning=name == "default")

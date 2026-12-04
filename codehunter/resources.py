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

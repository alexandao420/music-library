"""Shared configuration for parallel local disk scanning (HDD vs SSD)."""
from __future__ import annotations

SETTING_KEY = "scan_workers"
MIN_SCAN_WORKERS = 1
MAX_SCAN_WORKERS = 8
DEFAULT_SCAN_WORKERS = 6

# (worker_count, short_title, guidance_text)
SCAN_WORKER_PRESETS: list[tuple[int, str, str]] = [
    (
        1,
        "1 thread — Sequential (External / older HDD)",
        "Best for USB/external hard drives, older spinning disks, or slow network shares. "
        "Avoids random head seeks (thrashing) completely.",
    ),
    (
        2,
        "2 threads — Conservative (Internal HDD / NAS)",
        "Good for internal mechanical hard drives or local network drives. "
        "Overlaps light Python tag parsing with disk reads without excessive seeking.",
    ),
    (
        4,
        "4 threads — Balanced (SATA SSD / mixed storage)",
        "A safe middle ground for SATA SSDs, laptops, or libraries split across SSD and HDD.",
    ),
    (
        6,
        "6 threads — Fast (NVMe / modern SSD, default)",
        "Recommended for internal NVMe or fast SATA SSDs. "
        "Speeds up large scans across tens of thousands of files significantly.",
    ),
    (
        8,
        "8 threads — Maximum (Fast NVMe + multi-core CPU)",
        "Use only on fast NVMe SSDs with modern multi-core CPUs. "
        "Can slow down mechanical hard drives or briefly spike disk usage.",
    ),
]


def clamp_scan_workers(value, default: int = DEFAULT_SCAN_WORKERS) -> int:
    """Parse and clamp a worker count into [MIN_SCAN_WORKERS, MAX_SCAN_WORKERS]."""
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return max(MIN_SCAN_WORKERS, min(MAX_SCAN_WORKERS, n))


def get_scan_workers(lib, default: int = DEFAULT_SCAN_WORKERS) -> int:
    """Read the saved `scan_workers` preference from `lib`, falling back to `default`."""
    getter = getattr(lib, "get_setting", None)
    if not callable(getter):
        return default
    try:
        raw = getter(SETTING_KEY)
    except Exception:
        return default
    if raw is None or str(raw).strip() == "":
        return default
    return clamp_scan_workers(raw, default=default)


def set_scan_workers(lib, value) -> int:
    """Clamp and persist `scan_workers` in `lib`, returning the saved integer."""
    n = clamp_scan_workers(value)
    lib.set_setting(SETTING_KEY, str(n))
    return n

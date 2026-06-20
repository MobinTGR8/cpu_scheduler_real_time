"""
system_metrics.py
------------------
Lightweight wrapper around `psutil` for live system telemetry: overall and
per-core CPU utilisation, RAM/swap usage, load average, uptime, and process
counts.

Targets Ubuntu/Linux but degrades gracefully elsewhere (e.g. load average
isn't available on Windows, so it's reported as None instead of crashing).

This module owns no UI code — it only collects and formats numbers, so it
can be reused by the Tkinter dashboard or exercised headlessly in tests.
"""

import os
import time

try:
    import psutil
except ImportError as exc:  # pragma: no cover - import-guard, not logic
    raise ImportError(
        "The 'psutil' package is required for live system monitoring.\n"
        "Install it with:  pip3 install psutil"
    ) from exc


def bytes_to_human(n: float) -> str:
    """Format a byte count as a short human-readable string (e.g. '3.2 GB')."""
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024.0:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} PB"


def format_uptime(seconds: float) -> str:
    """Format a duration in seconds as a compact 'Xd Yh Zm' string."""
    seconds = int(max(0, seconds))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, _ = divmod(seconds, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if days or hours:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)


class SystemMetrics:
    """Collects point-in-time CPU/RAM/load telemetry for the dashboard."""

    def __init__(self):
        self.cpu_count_logical = psutil.cpu_count(logical=True) or 1
        self.cpu_count_physical = (
            psutil.cpu_count(logical=False) or self.cpu_count_logical
        )
        self._primed = False

    def prime(self):
        """Call once before the first `sample()`.

        psutil's `cpu_percent()` measures the delta *since the last call*,
        so the very first reading is meaningless (often 0.0) unless we make
        a throwaway priming call first.
        """
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)
        self._primed = True

    def sample(self) -> dict:
        """Return a dict snapshot of current CPU, RAM, swap, and load stats."""
        if not self._primed:
            self.prime()
            time.sleep(0.05)  # tiny delay so the first real reading isn't ~0%

        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()

        data = {
            "cpu_percent": psutil.cpu_percent(interval=None),
            "cpu_per_core": psutil.cpu_percent(interval=None, percpu=True),
            "cpu_count_logical": self.cpu_count_logical,
            "cpu_count_physical": self.cpu_count_physical,
            "mem_percent": vm.percent,
            "mem_used": vm.used,
            "mem_total": vm.total,
            "mem_available": vm.available,
            "swap_percent": sw.percent,
            "swap_used": sw.used,
            "swap_total": sw.total,
            "process_count": len(psutil.pids()),
            "boot_time": psutil.boot_time(),
            "uptime": time.time() - psutil.boot_time(),
        }

        try:
            data["load_avg"] = os.getloadavg()  # (1, 5, 15 min) — Linux/macOS
        except (AttributeError, OSError):
            data["load_avg"] = None

        try:
            freq = psutil.cpu_freq()
            data["cpu_freq_current"] = freq.current if freq else None
        except Exception:
            data["cpu_freq_current"] = None

        return data

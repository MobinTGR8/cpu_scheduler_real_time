"""
process_monitor.py
-------------------
Live process table and priority (nice) control, backed by `psutil`.

`ProcessMonitor` keeps a persistent {pid: psutil.Process} cache because
psutil's per-process `cpu_percent()` is stateful *per object*: calling it
on a freshly-created Process always returns 0.0 on the first call, then
correct deltas on every call after that (same model `top`/`htop` use).
Re-using the same Process object across snapshots is what makes the
CPU% column meaningful instead of always reading 0.

Linux nice values range from -20 (highest scheduling priority) to 19
(lowest). Lowering a process's nice value (raising its priority) requires
root on Linux; raising it (lowering priority) does not.
"""

import psutil

NICE_MIN = -20
NICE_MAX = 19


class ProcessMonitor:
    """Snapshots running processes and lets the caller change priorities."""

    def __init__(self):
        self._procs = {}  # pid -> psutil.Process, persisted across snapshots

    def snapshot(self):
        """Return a list of dicts describing every visible process.

        A process that just appeared reports cpu_percent == 0.0 on its
        first snapshot (nothing to compare against yet); every snapshot
        after that reports the real CPU delta since the previous call.
        """
        rows = []
        seen_pids = set()

        for pid in psutil.pids():
            seen_pids.add(pid)
            proc = self._procs.get(pid)
            if proc is None:
                try:
                    proc = psutil.Process(pid)
                    proc.cpu_percent(interval=None)  # prime this Process object
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
                self._procs[pid] = proc

            try:
                with proc.oneshot():
                    rows.append({
                        "pid": pid,
                        "name": proc.name(),
                        "username": self._safe(proc.username, "n/a"),
                        "status": self._safe(proc.status, "n/a"),
                        "cpu_percent": proc.cpu_percent(interval=None),
                        "memory_percent": round(proc.memory_percent(), 2),
                        "nice": self._safe(proc.nice, None),
                        "num_threads": self._safe(proc.num_threads, 0),
                    })
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                continue
            except psutil.AccessDenied:
                # The process exists but most details are restricted
                # (typically another user's process, viewed without sudo).
                rows.append({
                    "pid": pid,
                    "name": self._safe(proc.name, "[restricted]"),
                    "username": "n/a",
                    "status": "n/a",
                    "cpu_percent": 0.0,
                    "memory_percent": 0.0,
                    "nice": None,
                    "num_threads": 0,
                })

        # Drop cached Process objects for PIDs that have since exited.
        for pid in list(self._procs.keys()):
            if pid not in seen_pids:
                del self._procs[pid]

        return rows

    @staticmethod
    def _safe(getter, default):
        try:
            return getter()
        except Exception:
            return default

    def set_nice(self, pid: int, value: int):
        """Change a process's scheduling priority (nice value).

        Returns (ok: bool, message: str). Use the returned message
        directly in the UI — it already explains *why* on failure
        (e.g. needing `sudo` to raise priority).
        """
        if not (NICE_MIN <= value <= NICE_MAX):
            return False, f"Nice value must be between {NICE_MIN} and {NICE_MAX}."

        try:
            proc = self._procs.get(pid) or psutil.Process(pid)
        except psutil.NoSuchProcess:
            return False, f"Process {pid} no longer exists."

        try:
            proc.nice(value)
            self._procs[pid] = proc
            return True, f"PID {pid} priority set to nice {value}."
        except psutil.NoSuchProcess:
            return False, f"Process {pid} no longer exists."
        except psutil.AccessDenied:
            return False, (
                "Permission denied. Lowering the nice value (raising priority) "
                "usually requires root on Linux — try running the app with:\n"
                "    sudo python3 main.py"
            )
        except PermissionError:
            return False, (
                "Permission denied by the OS. Try running the app with:\n"
                "    sudo python3 main.py"
            )

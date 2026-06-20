"""
realtime_engine.py
-------------------
Executes a computed schedule for real, against real OS processes, in real
time -- instead of pre-computing a Gantt chart and animating its reveal.

How this differs from the old "simulation":

    OLD: algorithms.py computes the whole schedule instantly (in
         microseconds) for every algorithm. The GUI then plays back the
         already-known result on a timer, purely for visual effect.
         Nothing is actually running; suspending "P2" doesn't suspend
         anything -- it's just a number being drawn on a canvas.

    NEW: this module still uses algorithms.py to decide WHO should run
         WHEN (that part is genuinely the OS's scheduling policy, no
         need to reinvent it) -- but it then enforces that plan against
         real, separate OS processes using real POSIX job-control
         signals:

             SIGSTOP  - kernel-enforced suspend. The target process
                        cannot keep running on the CPU no matter what
                        its own code does. This is the exact mechanism
                        `kill -STOP`, `Ctrl+Z`, and `htop`'s suspend key
                        use.
             SIGCONT  - kernel-enforced resume.

         Each simulated process is a real, separate PID doing real,
         continuous CPU-bound work. You can watch it in `top`/`htop`/the
         Live System Monitor tab right next to this app and see its
         state genuinely flip between Running and Stopped, and its CPU%
         genuinely rise only while the scheduler has resumed it -- the
         kernel is enforcing the schedule, not this codebase.

Time scaling: 1 simulated "time unit" (the same unit `burst`/`arrival`
are specified in) = `unit_seconds` of real wall-clock time. A burst of 4
means that process genuinely consumes ~4 * unit_seconds of real CPU time
once the scheduler lets it run, spread out however the algorithm
preempts it.
"""

import multiprocessing as mp
import os
import signal
import threading
import time

import psutil


# ---------------------------------------------------------------------------
# The worker: a genuinely separate OS process doing genuine CPU-bound work.
# It has *no idea* it is being scheduled -- exactly like a real program
# under a real OS, it just keeps computing until the kernel stops it or
# the parent kills it.
# ---------------------------------------------------------------------------
def _cpu_burn(progress, stop_event):
    x = 1
    while not stop_event.is_set():
        for _ in range(50_000):           # real, tight, CPU-bound work
            x = (x * 1103515245 + 12345) & 0xFFFFFFFF
        with progress.get_lock():
            progress.value += 1


class RealWorker:
    """One real OS child process plus real signal-based pause/resume control."""

    NEW, READY, RUNNING, TERMINATED = "NEW", "READY", "RUNNING", "TERMINATED"

    def __init__(self, label):
        self.label = label            # the simulator's logical pid, e.g. "P1"
        self.progress = mp.Value("L", 0)
        self._stop_event = mp.Event()
        self._proc = None
        self.os_pid = None
        self.state = self.NEW
        self.real_run_seconds = 0.0   # wall-clock time actually spent RUNNING
        self._last_resume_at = None
        self._psutil_proc = None      # cached -- cpu_percent() needs the SAME object reused

    def spawn(self):
        self._proc = mp.Process(target=_cpu_burn,
                                 args=(self.progress, self._stop_event),
                                 daemon=True)
        self._proc.start()
        self.os_pid = self._proc.pid
        try:
            self._psutil_proc = psutil.Process(self.os_pid)
            self._psutil_proc.cpu_percent(interval=None)  # prime it
        except psutil.NoSuchProcess:
            self._psutil_proc = None
        # A freshly-forked process starts out running; immediately suspend
        # it with a real signal until the scheduler actually picks it --
        # this models "admitted to the ready queue but not yet on the CPU".
        os.kill(self.os_pid, signal.SIGSTOP)
        self.state = self.READY

    def resume(self):
        if self.state == self.TERMINATED:
            return
        os.kill(self.os_pid, signal.SIGCONT)
        self.state = self.RUNNING
        self._last_resume_at = time.time()

    def suspend(self):
        if self.state != self.RUNNING:
            return
        os.kill(self.os_pid, signal.SIGSTOP)
        if self._last_resume_at is not None:
            self.real_run_seconds += time.time() - self._last_resume_at
            self._last_resume_at = None
        self.state = self.READY

    def terminate(self):
        if self.state == self.TERMINATED:
            return
        self.suspend()
        self._stop_event.set()
        try:
            os.kill(self.os_pid, signal.SIGCONT)  # let it see stop_event and exit
        except ProcessLookupError:
            pass
        if self._proc is not None:
            self._proc.join(timeout=0.5)
            if self._proc.is_alive():
                self._proc.terminate()
                self._proc.join(timeout=0.5)
        self.state = self.TERMINATED

    def os_status(self):
        """Ask the real OS (via psutil) what state this PID is in right now --
        not what this codebase thinks it told it to be."""
        if self._psutil_proc is None:
            return "n/a"
        try:
            return self._psutil_proc.status()
        except psutil.NoSuchProcess:
            return "terminated"

    def os_cpu_percent(self):
        if self._psutil_proc is None:
            return 0.0
        try:
            return self._psutil_proc.cpu_percent(interval=None)
        except psutil.NoSuchProcess:
            return 0.0


# ---------------------------------------------------------------------------
# The controller: walks a precomputed (pid, start, end) Gantt plan and
# enforces it in real time against real RealWorker processes.
# ---------------------------------------------------------------------------
class RealTimeScheduler:
    """
    Runs in a background thread. `on_event(kind, data)` is called from
    that background thread for every state change (spawn / resume /
    suspend / segment_start / segment_end / terminate / tick / done) --
    the GUI is expected to marshal these onto the Tkinter main thread
    (e.g. via a thread-safe queue) rather than touch widgets directly
    from here.
    """

    def __init__(self, gantt, unit_seconds=0.6, on_event=None, tick_seconds=0.1):
        self.gantt = gantt
        self.unit_seconds = max(0.05, float(unit_seconds))
        self.tick_seconds = tick_seconds
        self.on_event = on_event or (lambda kind, data: None)
        self.workers = {}              # logical pid -> RealWorker
        self._spawned = set()
        self._cancel = threading.Event()
        self._paused = threading.Event()
        self._thread = None
        self.sim_time = 0.0
        self._t0 = None

    # -- public controls ---------------------------------------------------
    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def cancel(self):
        self._cancel.set()

    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def snapshot(self):
        """Real, live OS state for every worker spawned so far -- for the
        GUI to display proof that this is not a precomputed animation."""
        out = {}
        for pid, w in self.workers.items():
            out[pid] = {
                "os_pid": w.os_pid,
                "sim_state": w.state,
                "os_status": w.os_status(),
                "os_cpu_percent": w.os_cpu_percent(),
                "real_run_seconds": round(w.real_run_seconds, 2),
                "work_units_done": w.progress.value,
            }
        return out

    # -- internal -----------------------------------------------------------
    def _emit(self, kind, **data):
        try:
            self.on_event(kind, data)
        except Exception:
            pass

    def _wait_until(self, target_wall_time):
        while True:
            if self._cancel.is_set():
                return False
            now = time.time()
            if now >= target_wall_time:
                return True
            self.sim_time = (now - self._t0) / self.unit_seconds
            self._emit("tick", sim_time=self.sim_time)
            time.sleep(min(self.tick_seconds, target_wall_time - now))

    def _ensure_spawned(self, pid):
        if pid in self._spawned:
            return
        w = RealWorker(pid)
        w.spawn()
        self.workers[pid] = w
        self._spawned.add(pid)
        self._emit("spawn", pid=pid, os_pid=w.os_pid)

    def _run(self):
        self._t0 = time.time()
        running_pid = None
        n = len(self.gantt)

        for i, (seg_pid, seg_start, seg_end) in enumerate(self.gantt):
            if self._cancel.is_set():
                break

            if not self._wait_until(self._t0 + seg_start * self.unit_seconds):
                break

            self._ensure_spawned(seg_pid)

            if running_pid is not None and running_pid != seg_pid:
                self.workers[running_pid].suspend()
                self._emit("suspend", pid=running_pid, sim_time=seg_start)

            if self.workers[seg_pid].state != RealWorker.RUNNING:
                self.workers[seg_pid].resume()
                self._emit("resume", pid=seg_pid, sim_time=seg_start)
            running_pid = seg_pid

            self._emit("segment_start", pid=seg_pid, start=seg_start, end=seg_end)

            if not self._wait_until(self._t0 + seg_end * self.unit_seconds):
                self.workers[seg_pid].suspend()
                break

            self._emit("segment_end", pid=seg_pid, start=seg_start, end=seg_end)

            is_last_segment = not any(p == seg_pid for p, _s, _e in self.gantt[i + 1:])
            if is_last_segment:
                w = self.workers[seg_pid]
                w.terminate()
                running_pid = None
                self._emit("terminate", pid=seg_pid,
                            real_run_seconds=round(w.real_run_seconds, 2))

        # Cleanup: cancelled mid-run, or loop fell through.
        for w in self.workers.values():
            if w.state != RealWorker.TERMINATED:
                w.terminate()

        self._emit("done", cancelled=self._cancel.is_set())

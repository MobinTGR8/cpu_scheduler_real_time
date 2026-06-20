"""
algorithms.py
-------------
Core CPU scheduling algorithms for the OS Scheduling Module simulator.

Each scheduling function takes a list of Process objects and returns:
    (gantt, procs)
where gantt is a list of (pid, start_time, end_time) tuples in execution
order, and procs is the (cloned) list of Process objects with completion,
turnaround, and waiting time filled in.

Implemented algorithms:
    1. First Come First Served (FCFS)
    2. Shortest Job First - Non Preemptive (SJF)
    3. Shortest Remaining Time First - Preemptive SJF (SRTF)
    4. Priority Scheduling - Non Preemptive
    5. Round Robin (RR)
    6. Multilevel Queue (MLQ)            - fixed queue per process, no demotion
    7. Multilevel Feedback Queue (MLFQ)  - all processes start at the top
                                            queue and get demoted when they
                                            use a full time slice, with an
                                            optional periodic priority boost
                                            to prevent starvation
"""

import copy


class Process:
    """Represents a single process / task in the ready queue."""

    def __init__(self, pid, arrival, burst, priority=0):
        self.pid = pid
        self.arrival = arrival
        self.burst = burst
        self.priority = priority

        # Filled in after scheduling
        self.completion = 0
        self.turnaround = 0
        self.waiting = 0

    def reset(self):
        self.completion = 0
        self.turnaround = 0
        self.waiting = 0


def _clone(processes):
    """Work on copies so re-running a simulation never carries stale state."""
    return [copy.deepcopy(p) for p in processes]


def _finish(p, time):
    p.completion = time
    p.turnaround = p.completion - p.arrival
    p.waiting = p.turnaround - p.burst


# ---------------------------------------------------------------------------
# 1. First Come First Served
# ---------------------------------------------------------------------------
def fcfs(processes):
    procs = _clone(processes)
    procs.sort(key=lambda p: (p.arrival, p.pid))

    time = 0
    gantt = []
    for p in procs:
        if time < p.arrival:
            time = p.arrival
        start = time
        time += p.burst
        _finish(p, time)
        gantt.append((p.pid, start, time))

    return gantt, procs


# ---------------------------------------------------------------------------
# 2. Shortest Job First (Non-Preemptive)
# ---------------------------------------------------------------------------
def sjf_non_preemptive(processes):
    procs = _clone(processes)
    n = len(procs)
    completed = 0
    time = 0
    gantt = []
    done = set()

    while completed < n:
        ready = [p for p in procs if p.arrival <= time and p.pid not in done]
        if not ready:
            time = min(p.arrival for p in procs if p.pid not in done)
            continue

        p = min(ready, key=lambda x: (x.burst, x.arrival, x.pid))
        start = time
        time += p.burst
        _finish(p, time)
        gantt.append((p.pid, start, time))
        done.add(p.pid)
        completed += 1

    return gantt, procs


# ---------------------------------------------------------------------------
# 3. Shortest Remaining Time First (Preemptive SJF)
# ---------------------------------------------------------------------------
def srtf_preemptive(processes):
    procs = _clone(processes)
    n = len(procs)
    remaining = {p.pid: p.burst for p in procs}

    time = 0
    completed = 0
    gantt = []
    running_pid = None
    seg_start = None

    while completed < n:
        ready = [p for p in procs if p.arrival <= time and remaining[p.pid] > 0]
        if not ready:
            time += 1
            continue

        p = min(ready, key=lambda x: (remaining[x.pid], x.arrival, x.pid))

        if p.pid != running_pid:
            if running_pid is not None:
                gantt.append((running_pid, seg_start, time))
            running_pid = p.pid
            seg_start = time

        remaining[p.pid] -= 1
        time += 1

        if remaining[p.pid] == 0:
            _finish(p, time)
            completed += 1
            gantt.append((running_pid, seg_start, time))
            running_pid = None
            seg_start = None

    return gantt, procs


# ---------------------------------------------------------------------------
# 4. Priority Scheduling (Non-Preemptive, lower number = higher priority)
# ---------------------------------------------------------------------------
def priority_non_preemptive(processes):
    procs = _clone(processes)
    n = len(procs)
    completed = 0
    time = 0
    gantt = []
    done = set()

    while completed < n:
        ready = [p for p in procs if p.arrival <= time and p.pid not in done]
        if not ready:
            time = min(p.arrival for p in procs if p.pid not in done)
            continue

        p = min(ready, key=lambda x: (x.priority, x.arrival, x.pid))
        start = time
        time += p.burst
        _finish(p, time)
        gantt.append((p.pid, start, time))
        done.add(p.pid)
        completed += 1

    return gantt, procs


# ---------------------------------------------------------------------------
# 5. Round Robin
# ---------------------------------------------------------------------------
def round_robin(processes, quantum=2):
    procs = _clone(processes)
    n = len(procs)
    quantum = int(quantum)
    if quantum <= 0:
        raise ValueError("Time quantum must be a positive integer")

    by_arrival = sorted(procs, key=lambda p: (p.arrival, p.pid))
    pid_map = {p.pid: p for p in procs}
    remaining = {p.pid: p.burst for p in procs}

    queue = []
    idx = 0
    time = by_arrival[0].arrival if by_arrival else 0

    def admit_arrivals(up_to_time):
        nonlocal idx
        while idx < n and by_arrival[idx].arrival <= up_to_time:
            queue.append(by_arrival[idx].pid)
            idx += 1

    admit_arrivals(time)

    gantt = []
    completed = 0

    while completed < n:
        if not queue:
            time = by_arrival[idx].arrival
            admit_arrivals(time)
            continue

        pid = queue.pop(0)
        p = pid_map[pid]
        run_for = min(quantum, remaining[pid])

        start = time
        time += run_for
        remaining[pid] -= run_for
        gantt.append((pid, start, time))

        admit_arrivals(time)

        if remaining[pid] > 0:
            queue.append(pid)
        else:
            _finish(p, time)
            completed += 1

    return gantt, procs


# ---------------------------------------------------------------------------
# Shared engine for Multilevel Queue and Multilevel Feedback Queue
# ---------------------------------------------------------------------------
def _multilevel_engine(processes, quantum0, quantum1, feedback, boost_interval=0):
    """
    A small priority-preemptive, level-based scheduler used by both MLQ and
    MLFQ. Three levels (0 = highest .. 2 = lowest):
        level 0 -> Round Robin with quantum0
        level 1 -> Round Robin with quantum1
        level 2 -> FCFS (runs to completion unless preempted by a higher
                   level becoming ready)

    A higher-priority level always preempts a lower one the instant it has
    a ready process. Within a level, processes are served in FIFO/RR order.

    feedback=False (MLQ): a process's level is fixed for its lifetime,
        derived from its `priority` field (clamped to 0..2).
    feedback=True (MLFQ): every process starts at level 0. If it consumes
        its *entire* time slice without finishing, it is demoted to the
        next lower level. If it is preempted before using its full slice,
        it re-enters the SAME level (it didn't behave like a CPU hog).
        If boost_interval > 0, every `boost_interval` time units all
        waiting processes are promoted back to level 0 (aging, prevents
        starvation of lower levels).
    """
    procs = _clone(processes)
    n = len(procs)
    quantum0 = int(quantum0)
    quantum1 = int(quantum1)
    boost_interval = int(boost_interval or 0)

    remaining = {p.pid: p.burst for p in procs}
    pid_map = {p.pid: p for p in procs}
    by_arrival = sorted(procs, key=lambda p: (p.arrival, p.pid))

    if feedback:
        cur_level = {p.pid: 0 for p in procs}
    else:
        # priority 0-1 -> level 0, priority 2-3 -> level 1, priority 4+ -> level 2
        cur_level = {p.pid: min(max(int(p.priority), 0) // 2, 2) for p in procs}

    queues = [[], [], []]
    idx = 0
    time = by_arrival[0].arrival if by_arrival else 0

    def admit(up_to_time):
        nonlocal idx
        while idx < n and by_arrival[idx].arrival <= up_to_time:
            p = by_arrival[idx]
            queues[cur_level[p.pid]].append(p.pid)
            idx += 1

    admit(time)

    quantum_for_level = [quantum0, quantum1, None]
    gantt = []
    completed = 0
    last_boost = time

    def do_boost(now):
        nonlocal last_boost
        for lv in (1, 2):
            while queues[lv]:
                pid2 = queues[lv].pop(0)
                cur_level[pid2] = 0
                queues[0].append(pid2)
        last_boost = now

    while completed < n:
        if boost_interval and (time - last_boost) >= boost_interval:
            do_boost(time)

        level = next((lv for lv in range(3) if queues[lv]), None)
        if level is None:
            if idx < n:
                time = by_arrival[idx].arrival
                admit(time)
                if boost_interval and (time - last_boost) >= boost_interval:
                    do_boost(time)
                continue
            else:
                break

        pid = queues[level].pop(0)
        p = pid_map[pid]
        cap = quantum_for_level[level]
        run_for = remaining[pid] if cap is None else min(cap, remaining[pid])

        start = time
        ran = 0
        preempted = False
        while ran < run_for:
            time += 1
            ran += 1
            remaining[pid] -= 1
            admit(time)
            if boost_interval and (time - last_boost) >= boost_interval:
                do_boost(time)
            if any(queues[lv] for lv in range(level)):
                preempted = True
                break
            if remaining[pid] == 0:
                break

        gantt.append((pid, start, time))

        if remaining[pid] == 0:
            _finish(p, time)
            completed += 1
        else:
            if feedback and not preempted:
                cur_level[pid] = min(level + 1, 2)
            new_level = cur_level[pid]
            queues[new_level].append(pid)

    return gantt, procs


def multilevel_queue(processes, quantum0=2, quantum1=4):
    """Fixed-queue scheduling: a process's `priority` field (clamped 0-2)
    permanently determines its queue. Higher levels always preempt lower
    ones; no demotion or promotion occurs."""
    return _multilevel_engine(processes, quantum0, quantum1, feedback=False)


def multilevel_feedback_queue(processes, quantum0=2, quantum1=4, boost_interval=0):
    """Feedback scheduling: every process starts at the top queue and is
    demoted on full quantum usage. An optional periodic boost resets all
    processes to the top queue to prevent starvation."""
    return _multilevel_engine(processes, quantum0, quantum1, feedback=True,
                               boost_interval=boost_interval)


# ---------------------------------------------------------------------------
# Registry used by the GUI to look up algorithms, build parameter forms,
# and show a short description.
# ---------------------------------------------------------------------------
ALGORITHMS = {
    "FCFS (First Come First Served)": {
        "key": "fcfs",
        "params": [],
        "description": "Runs processes strictly in arrival order. Simple, "
                        "but a long job can block everyone behind it.",
    },
    "SJF - Non Preemptive": {
        "key": "sjf",
        "params": [],
        "description": "Always picks the ready process with the shortest "
                        "burst time. Minimizes average waiting time, but "
                        "can starve long jobs.",
    },
    "SRTF - Preemptive SJF": {
        "key": "srtf",
        "params": [],
        "description": "Preemptive version of SJF: re-checks every time "
                        "unit and switches to a newly arrived shorter job.",
    },
    "Priority - Non Preemptive": {
        "key": "priority",
        "params": [],
        "description": "Runs the ready process with the best (lowest "
                        "number) priority to completion. Low priority "
                        "processes can starve.",
    },
    "Round Robin": {
        "key": "rr",
        "params": [
            {"name": "quantum", "label": "Time Quantum", "default": 2},
        ],
        "description": "Each process gets a fixed time slice in turn, "
                        "cycling through the ready queue. Fair, used in "
                        "real time-sharing systems.",
    },
    "Multilevel Queue (MLQ)": {
        "key": "mlq",
        "params": [
            {"name": "quantum0", "label": "Queue 0 Quantum (priority 0-1, RR)", "default": 2},
            {"name": "quantum1", "label": "Queue 1 Quantum (priority 2-3, RR)", "default": 4},
        ],
        "description": "Each process's Priority value permanently assigns "
                        "it to Queue 0 (highest), 1, or 2 (lowest, FCFS). "
                        "A higher queue always preempts a lower one.",
    },
    "Multilevel Feedback Queue (MLFQ)": {
        "key": "mlfq",
        "params": [
            {"name": "quantum0", "label": "Queue 0 Quantum", "default": 2},
            {"name": "quantum1", "label": "Queue 1 Quantum", "default": 4},
            {"name": "boost_interval", "label": "Priority Boost Interval (0 = off)", "default": 0},
        ],
        "description": "Every process starts at Queue 0. Using a full "
                        "time slice demotes it a level; an optional "
                        "periodic boost resets everyone to Queue 0 to "
                        "prevent starvation.",
    },
}


def run_algorithm(name, processes, **kwargs):
    """Dispatch helper used by the GUI layer. kwargs are the algorithm's
    parameter values, keyed by the `name` fields declared in ALGORITHMS."""
    key = ALGORITHMS[name]["key"]

    if key == "fcfs":
        return fcfs(processes)
    if key == "sjf":
        return sjf_non_preemptive(processes)
    if key == "srtf":
        return srtf_preemptive(processes)
    if key == "priority":
        return priority_non_preemptive(processes)
    if key == "rr":
        return round_robin(processes, quantum=kwargs.get("quantum", 2))
    if key == "mlq":
        return multilevel_queue(processes,
                                 quantum0=kwargs.get("quantum0", 2),
                                 quantum1=kwargs.get("quantum1", 4))
    if key == "mlfq":
        return multilevel_feedback_queue(processes,
                                          quantum0=kwargs.get("quantum0", 2),
                                          quantum1=kwargs.get("quantum1", 4),
                                          boost_interval=kwargs.get("boost_interval", 0))

    raise ValueError(f"Unknown algorithm: {name}")


def count_context_switches(gantt):
    """Number of times the CPU switches from one process to a different
    one. Consecutive segments belonging to the same process (e.g. a
    process that happens to run again immediately after itself) are not
    counted as a switch."""
    if not gantt:
        return 0
    switches = 0
    prev_pid = gantt[0][0]
    for pid, _start, _end in gantt[1:]:
        if pid != prev_pid:
            switches += 1
        prev_pid = pid
    return switches


def compute_metrics(procs, gantt=None):
    """Returns summary statistics for a completed schedule."""
    n = len(procs)
    if n == 0:
        return {"avg_wt": 0, "avg_tat": 0, "avg_ct": 0, "throughput": 0,
                "context_switches": 0}

    total_wt = sum(p.waiting for p in procs)
    total_tat = sum(p.turnaround for p in procs)
    total_ct = sum(p.completion for p in procs)
    makespan = max(p.completion for p in procs)

    return {
        "avg_wt": total_wt / n,
        "avg_tat": total_tat / n,
        "avg_ct": total_ct / n,
        "throughput": n / makespan if makespan else 0,
        "context_switches": count_context_switches(gantt) if gantt else 0,
    }

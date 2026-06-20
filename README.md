# CPU Scheduling Simulator — OS Process Scheduling Module

A desktop GUI tool for the CPU scheduling module of an operating system —
and unlike a typical classroom "simulator," its **Execute on Real OS**
mode doesn't just compute an answer and draw it: it spawns genuine,
separate OS processes and schedules them for real, in real time, using
the same `SIGSTOP`/`SIGCONT` job-control signals `kill -STOP` and
`htop`'s suspend key use. The kernel — not this codebase — is what
actually pauses and resumes each process, and you can watch it happen
live in the bundled Live System Monitor (or in `htop` right next to it).

Add processes (by hand, from a CSV file, or randomly generated), pick a
scheduling algorithm, and either:
- **▶ Run Simulation** — compute the schedule instantly (microseconds),
  draw the Gantt chart, and report waiting/turnaround/completion time and
  context switches — handy for quickly comparing algorithms, and
- **🖥 Execute on Real OS** — actually run that schedule, for real, against
  real child processes in real wall-clock time.

A side-by-side comparison across all seven algorithms is also available,
exportable as CSV/PDF.

## Why this project

CPU scheduling is one of the core responsibilities of an operating system's
process management module: deciding *which process gets the CPU next*. This
project implements the scheduling algorithms most commonly covered in an
OS course — including the two-level feedback queue designs real operating
systems actually use — and then, instead of stopping at "here's the
computed answer," actually **enacts** that decision against real OS
processes so the trade-offs (waiting time, turnaround time, fairness,
starvation, context-switch overhead, and what preemption actually *looks
like* at the OS level) can be watched happening, not just calculated.

## Algorithms implemented

| Algorithm | Type | Notes |
|---|---|---|
| FCFS (First Come First Served) | Non-preemptive | Simplest; can cause the convoy effect |
| SJF (Shortest Job First) | Non-preemptive | Minimizes average waiting time for a fixed batch, but can starve long jobs |
| SRTF (Shortest Remaining Time First) | Preemptive | Preemptive version of SJF; re-evaluates on every new arrival |
| Priority Scheduling | Non-preemptive | Lower number = higher priority; can starve low-priority processes |
| Round Robin | Preemptive | Time-quantum based; fair, used in real time-sharing systems |
| **Multilevel Queue (MLQ)** | Preemptive across levels | A process's Priority value permanently assigns it to Queue 0 (priority 0–1, RR), Queue 1 (priority 2–3, RR), or Queue 2 (priority 4+, FCFS). A higher queue always preempts a lower one. |
| **Multilevel Feedback Queue (MLFQ)** | Preemptive, adaptive | Every process starts at Queue 0. Using a *full* time slice without finishing demotes it a level (CPU-bound jobs sink); being preempted early does not. An optional periodic **priority boost** resets everyone to Queue 0 to prevent starvation — a classic OS technique you can directly observe by toggling it on/off. |

## Project structure

```
cpu_scheduler_project/
├── main.py                  # Entry point — run this file
├── requirements.txt         # PDF export (reportlab) + live monitor (psutil)
├── sample_processes.csv     # Example file for the "Import from CSV" button
├── scheduler/
│   ├── __init__.py
│   ├── algorithms.py        # Core scheduling logic (no GUI code) — the "OS module"
│   ├── realtime_engine.py   # Real OS execution: spawns + SIGSTOP/SIGCONT-controls real child processes
│   ├── data_io.py           # CSV import/export + PDF report generation
│   ├── system_metrics.py    # psutil wrapper: CPU/RAM/load/uptime telemetry
│   ├── process_monitor.py   # psutil wrapper: process table + nice-value priority control
│   └── gui.py               # Tkinter front-end: simulator UI + Live System Monitor tab
└── README.md
```

The scheduling logic in `algorithms.py` is completely independent of the
GUI and of import/export — it just takes a list of `Process` objects and
returns a Gantt chart and computed metrics. `realtime_engine.py` then
takes that same plan and *executes* it against real processes — neither
module knows the GUI exists. This separation means:
- You can unit-test the algorithms, or the real-time engine, without
  launching any GUI.
- You could swap in a different front-end (CLI, web) later without touching
  the scheduling logic or the execution engine.
- It's easy to point to in a viva: "here is the scheduling module, here is
  the part that actually runs it for real, here is data import/export,
  here is the live monitor, here is the presentation layer."

## How to run

**Requirements:** Python 3.8+ with Tkinter (ships with most Python
installers; on some Linux distros install it separately, see below).

```bash
# Windows / macOS: Tkinter is normally already included with Python
python main.py

# Linux, if you get "No module named tkinter":
sudo apt-get install python3-tk
python3 main.py
```

**PDF export** (the "Export Report (PDF)" / "Export Comparison (PDF)"
buttons) needs one extra package:

```bash
pip install -r requirements.txt
# or simply:
pip install reportlab
```

If reportlab isn't installed, every other feature still works — you'll
just get a friendly dialog telling you to install it if you click a PDF
export button. CSV export and import need nothing beyond the standard
library.

## Real-Time Execution — "Mini-OS" mode (Linux/macOS)

Click **🖥 Execute on Real OS** (in the Gantt & Results tab, after running
a simulation) and the computed plan stops being a number on a chart and
becomes something that genuinely happens:

1. **Each simulated process becomes a real OS process.** The app spawns a
   separate child process (via Python's `multiprocessing`) for every
   `Process` in your queue, exactly when its arrival time comes up — not
   upfront. Each child does real, continuous, CPU-bound work in a tight
   loop. It has no idea it's being "scheduled."
2. **The scheduling decision is enforced with real signals.** When the
   algorithm says "P2 should run now," the app sends a real `SIGCONT` to
   P2's actual OS process. When P2 should be preempted, the app sends a
   real `SIGSTOP`. This is kernel-enforced: a stopped process genuinely
   cannot consume CPU no matter what its own code does — the same
   mechanism behind `Ctrl+Z`, `kill -STOP <pid>`, and `htop`'s suspend key.
3. **You can verify it independently.** While a real-time run is in
   progress, switch to the **Live System Monitor** tab (or run `top`/
   `htop` in another terminal) — you'll see the worker PIDs' status
   genuinely flip between `R` (running) and `T` (stopped), and their CPU%
   genuinely spike only while the scheduler has resumed them. Rows
   belonging to the simulator's own workers are highlighted in the
   process table while a run is active.
4. **Time is real.** A "Sec/unit" control (0.2s–2.0s) sets how many real
   wall-clock seconds correspond to one `burst`/`arrival` unit, so a
   burst of `4` genuinely consumes about `4 × unit_seconds` of real CPU
   time, spread out exactly however the algorithm preempts it.
5. **Cleanup is automatic.** Every spawned worker is terminated the
   instant its planned burst completes, on **■ Stop** if you cancel mid
   -run, and on app close — nothing is left running in the background.

This sits alongside — not instead of — the instant **▶ Run Simulation** /
**▶ Animate** path: use the instant path to quickly compare algorithms,
then **Execute on Real OS** to watch the winner actually happen.

**Keep burst times small for live demos** (single digits) — a real run
of a schedule with total burst 60 at 0.5s/unit genuinely takes ~30 real
seconds, by design (it's not faking the wait).

## Live System Monitor (Ubuntu/Linux)

A "Live System Monitor" tab shows real-time host telemetry alongside the
scheduling simulator, powered by [`psutil`](https://pypi.org/project/psutil/):

- Real-time overall + per-core CPU usage, with a 60-sample rolling graph
- Real-time RAM (and swap) usage, with used/total in human-readable units
- Load average and uptime
- A sortable, filterable table of every running process (PID, name, user,
  CPU%, MEM%, status, nice value, thread count)
- Process priority control — select a process and set its `nice` value
  (-20 = highest priority, 19 = lowest), the same mechanism `top`/`htop`/
  `renice` use on Linux

**Setup on Ubuntu:**

```bash
pip3 install psutil
# if pip refuses with "externally managed environment":
pip3 install --break-system-packages psutil
# or, via apt:
sudo apt install python3-psutil

python3 main.py
```

If `psutil` isn't installed, the rest of the app (scheduling simulator,
CSV/PDF export) still works normally — the monitor tab just shows install
instructions instead of crashing.

**Note on priorities:** lowering a process's nice value (raising its
scheduling priority) requires root on Linux. To change priority upward,
run the whole app with `sudo python3 main.py`. Lowering priority (raising
the nice value) on your own processes works without elevated privileges.

## Using the simulator

### 1. Get processes onto the board
- **Add manually**: enter Arrival Time, Burst Time, Priority, click
  **+ Add Process**.
- **📂 Import from CSV**: load a process list from a file (see format
  below) — `sample_processes.csv` is included as a ready-to-use example.
- **🎲 Random**: generates a random, reasonably realistic batch of 5–8
  processes — handy for stress-testing an algorithm or demoing without
  typing anything.
- **Load Sample Data**: the same fixed 5-process set used throughout this
  README's examples.

### 2. Pick an algorithm
Selecting an algorithm from the dropdown shows a short description and,
where relevant, a **parameter form** specific to that algorithm:
- Round Robin → Time Quantum
- Multilevel Queue → Queue 0 / Queue 1 quantum
- Multilevel Feedback Queue → Queue 0 / Queue 1 quantum + Priority Boost
  Interval (0 disables the boost)

### 3. Run it
Click **▶ Run Simulation** to get:
- The **Gantt chart**
- A **per-process results table** (Arrival, Burst, Priority, Completion,
  Turnaround, Waiting)
- **Summary stats**: average waiting time, average turnaround time,
  average completion time, throughput, and **context switches**

### 4. Watch it happen
Two different ways, doing two different things:
- **▶ Animate** replays the already-computed schedule on a timer — purely
  visual, instant under the hood. Use the **Speed** dropdown (Slow /
  Normal / Fast) to control pacing, or **⏭ Skip to End** to jump straight
  to the final chart.
- **🖥 Execute on Real OS** actually *runs* the schedule: real child
  processes, real `SIGSTOP`/`SIGCONT`, real wall-clock time. See
  [Real-Time Execution](#real-time-execution--mini-os-mode-linuxmacos)
  above. Use **■ Stop** to cancel a run early (real processes are cleaned
  up immediately).

### 5. Export your results
- **⬇ Export Results (CSV)** — per-process table + summary metrics.
- **⬇ Export Report (PDF)** — a one-page PDF with the Gantt chart, results
  table, and summary, ready to drop into an assignment submission.

### 6. Compare every algorithm at once
Click **Compare All Algorithms** to run the same process set through all
seven algorithms (using each one's own default parameters) and see a bar
chart of average waiting/turnaround time, with each algorithm's context
switch count shown underneath. **⬇ Export Comparison (PDF)** saves this
view, table included, as a PDF.

## CSV import format

```csv
pid,arrival,burst,priority
P1,0,5,2
P2,1,3,1
```

- **Required columns:** `arrival`, `burst` (column names are
  case-insensitive).
- **Optional columns:** `priority` (defaults to 0), `pid` (auto-generated
  as P1, P2, ... if missing or blank; duplicates are automatically
  suffixed so the table never breaks).
- Invalid rows (negative arrival, zero/negative burst, non-numeric values)
  produce a clear error message naming the offending row instead of
  crashing.

## Key formulas used

- **Turnaround Time (TAT)** = Completion Time − Arrival Time
- **Waiting Time (WT)** = Turnaround Time − Burst Time
- **Throughput** = number of processes completed ÷ total time (makespan)
- **Context Switches** = number of times the CPU hands off to a
  *different* process across the Gantt chart (consecutive segments of the
  same process aren't double-counted)

## Notes on MLQ / MLFQ for your viva

- **MLQ** is *static*: where a process lives is decided once, by its
  Priority field, and never changes. It models systems where you already
  know a job's class (e.g. system process vs. batch job).
- **MLFQ** is *adaptive*: it doesn't trust a declared priority at all —
  every process starts equal at Queue 0, and the scheduler learns whether
  a process is interactive (finishes or gets preempted quickly, stays
  high) or CPU-bound (burns through full time slices, sinks lower) purely
  from observed behavior. This is much closer to what real OS schedulers
  (like older Unix/Windows schedulers) actually do.
- The **priority boost** in MLFQ exists to solve a real, classic problem:
  without it, a steady stream of short interactive jobs can keep Queue 0
  busy forever and **starve** anything that has sunk to Queue 2. Try
  running the sample data with boost interval `0` vs. `8` and compare the
  waiting time of the longest job (P3, burst 8) in the Compare tab or
  results table — it's a great live demonstration for a viva.

## Possible further extensions

- Export the Gantt chart as a standalone image (PNG/SVG)
- Read/write a saved "session" (process list + chosen algorithm) as JSON
- Add an aging mechanism to plain Priority scheduling
- Multi-core / multiprocessor real-time execution (currently the real-time
  engine schedules onto a single logical CPU, matching the single-core
  assumption the algorithms already make)
- Inject a real, mid-run arrival (spawn a brand-new real process while a
  real-time execution is already in progress) to demonstrate preemption
  triggered by a genuinely unpredictable event, not a pre-known one

"""
gui.py (polished)
-----------------
Professional Tkinter front-end for the CPU Scheduling Simulator.

Design: dark-slate OS-terminal aesthetic with teal accent,
monospace data typography, and a clean two-column layout.
Fully responsive via grid weights and canvas <Configure> bindings.
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import random
import queue
import time
from collections import deque

from scheduler.algorithms import (
    Process, ALGORITHMS, run_algorithm, compute_metrics,
)
from scheduler.data_io import (
    import_processes_from_csv, export_results_to_csv, export_report_to_pdf,
    export_comparison_to_pdf, CSVFormatError,
)

# Live system monitoring (CPU/RAM/process table) needs psutil. Import it
# defensively so the rest of the simulator still runs if it isn't installed
# yet — the monitor tab just shows install instructions instead of a stack
# trace. See requirements.txt: `pip3 install psutil`.
try:
    from scheduler.system_metrics import SystemMetrics, bytes_to_human, format_uptime
    from scheduler.process_monitor import ProcessMonitor, NICE_MIN, NICE_MAX
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False

# Real-time "mini OS" execution engine: spawns genuine OS child processes
# and drives them with real SIGSTOP/SIGCONT signals instead of replaying a
# precomputed animation. Needs multiprocessing (stdlib) + psutil, and POSIX
# job-control signals that don't exist on Windows.
import sys as _sys
try:
    if _sys.platform.startswith("win"):
        raise ImportError("SIGSTOP/SIGCONT are not available on Windows")
    from scheduler.realtime_engine import RealTimeScheduler
    REALTIME_AVAILABLE = PSUTIL_AVAILABLE
except ImportError:
    REALTIME_AVAILABLE = False


# ---------------------------------------------------------------------------
# Design tokens — one place to tune the entire palette
# ---------------------------------------------------------------------------
C = {
    "bg":           "#0d1117",   # page background
    "surface":      "#161b22",   # card / panel surface
    "surface2":     "#1c2431",   # raised element (inner card, row hover)
    "border":       "#21262d",   # subtle divider
    "border2":      "#30363d",   # stronger border
    "text":         "#e6edf3",   # primary text
    "muted":        "#7d8590",   # secondary / caption text
    "accent":       "#2ea043",   # green accent (run / positive)
    "accent_hi":    "#3fb950",   # lighter green hover
    "teal":         "#39c5cf",   # teal – stat values, chart bars
    "orange":       "#f0883e",   # TAT bar, accent2
    "red":          "#da3633",   # danger / remove
    "red_hi":       "#f85149",
    "yellow":       "#e3b341",   # warning / highlight
    "cursor":       "#58a6ff",   # playback cursor
    "grid":         "#1a2233",   # chart grid lines
}

PALETTE = [
    "#39c5cf", "#3fb950", "#f0883e", "#e85d75", "#e3b341",
    "#9d65c9", "#58a6ff", "#f78166", "#2ea043", "#ff7b72",
]

# Typography — monospace for all data, clean sans for chrome
FONT_HEAD   = ("Courier New", 18, "bold")   # app title
FONT_BADGE  = ("Courier New", 10, "bold")
FONT_LABEL  = ("Courier New", 9)            # section labels / caps
FONT_BODY   = ("Courier New", 10)
FONT_CAPTION= ("Courier New", 8)
FONT_DATA   = ("Courier New", 10)           # table cells
FONT_STAT   = ("Courier New", 17, "bold")   # stat card big number
FONT_STAT_C = ("Courier New", 9)

SPEED_MS = {"Slow": 150, "Normal": 70, "Fast": 20}


class SchedulerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CPU Scheduling Simulator")
        self.geometry("1280x900")
        self.minsize(900, 680)
        self.configure(bg=C["bg"])

        self.processes = []
        self.pid_colors = {}
        self._pid_counter = 1

        self.last_gantt = None
        self.last_result = None
        self.last_metrics = None
        self.last_algo_name = None
        self.last_params = None
        self.last_comparison_rows = None
        self._anim_job = None

        # ---- real-time "mini OS" execution state ----
        self.rt_scheduler = None          # active RealTimeScheduler, or None
        self.rt_queue = queue.Queue()     # background-thread events -> Tk main thread
        self.rt_poll_job = None
        self.rt_sim_time = 0.0
        self.rt_active_os_pids = set()    # real OS PIDs this app currently owns
        self.rt_status_vars = {}          # pid -> tk.StringVar for the live state strip
        self.rt_run_start_wall = None

        # ---- live system monitor state ----
        self.sys_metrics = SystemMetrics() if PSUTIL_AVAILABLE else None
        self.proc_monitor = ProcessMonitor() if PSUTIL_AVAILABLE else None
        self.cpu_history = deque(maxlen=60)
        self.ram_history = deque(maxlen=60)
        self.monitor_running = False
        self.monitor_job = None
        self.monitor_interval_ms = 2000
        self.monitor_sort_col = "cpu_percent"
        self.monitor_sort_desc = True
        self._last_proc_rows = []
        self.selected_pid = None

        self._build_style()
        self._build_ui()
        self._load_sample_data()
        self._bind_resize()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self):
        self._cancel_anim()
        if self.rt_poll_job:
            try:
                self.after_cancel(self.rt_poll_job)
            except Exception:
                pass
        if self.rt_scheduler is not None:
            # Make sure no real child OS processes outlive the window.
            self.rt_scheduler.cancel()
        if self.monitor_job:
            try:
                self.after_cancel(self.monitor_job)
            except Exception:
                pass
        self.destroy()

    # ------------------------------------------------------------------ #
    # TTK style sheet                                                      #
    # ------------------------------------------------------------------ #
    def _build_style(self):
        s = ttk.Style(self)
        s.theme_use("clam")

        s.configure(".", background=C["bg"], foreground=C["text"], font=FONT_BODY)
        s.configure("App.TFrame",    background=C["bg"])
        s.configure("Card.TFrame",   background=C["surface"])
        s.configure("Inner.TFrame",  background=C["surface2"])

        # Labels
        s.configure("TLabel",       background=C["surface"],  foreground=C["text"],  font=FONT_BODY)
        s.configure("Cap.TLabel",   background=C["surface"],  foreground=C["muted"], font=FONT_LABEL)
        s.configure("Muted.TLabel", background=C["surface"],  foreground=C["muted"], font=FONT_CAPTION)
        s.configure("BG.TLabel",    background=C["bg"],       foreground=C["text"],  font=FONT_BODY)
        s.configure("BGMuted.TLabel",background=C["bg"],      foreground=C["muted"], font=FONT_CAPTION)
        s.configure("StatVal.TLabel",  background=C["surface2"], foreground=C["teal"],  font=FONT_STAT)
        s.configure("StatCap.TLabel",  background=C["surface2"], foreground=C["muted"], font=FONT_STAT_C)
        s.configure("Section.TLabel",  background=C["surface"],  foreground=C["teal"],  font=FONT_LABEL)

        # Entry
        s.configure("TEntry", fieldbackground=C["surface2"], foreground=C["text"],
                    insertcolor=C["teal"], borderwidth=1, relief="flat")
        s.map("TEntry",
              fieldbackground=[("disabled", C["surface"])],
              foreground=[("disabled", C["muted"])])

        # Combobox
        s.configure("TCombobox", fieldbackground=C["surface2"], background=C["surface2"],
                    foreground=C["text"], arrowcolor=C["muted"], borderwidth=1, relief="flat")
        s.map("TCombobox",
              fieldbackground=[("readonly", C["surface2"]), ("disabled", C["surface"])],
              foreground=[("readonly", C["text"]), ("disabled", C["muted"])],
              selectbackground=[("readonly", C["surface2"])],
              selectforeground=[("readonly", C["text"])],
              background=[("readonly", C["surface2"])])
        self.option_add("*TCombobox*Listbox.background", C["surface2"])
        self.option_add("*TCombobox*Listbox.foreground", C["text"])
        self.option_add("*TCombobox*Listbox.selectBackground", C["accent"])
        self.option_add("*TCombobox*Listbox.font", FONT_DATA)

        # Buttons
        s.configure("Accent.TButton",  background=C["accent"],  foreground="#0a1a0e",
                    font=("Courier New", 10, "bold"), borderwidth=0, padding=(10, 8))
        s.map("Accent.TButton",
              background=[("active", C["accent_hi"]), ("disabled", C["border2"])],
              foreground=[("disabled", C["muted"])])

        s.configure("Ghost.TButton",  background=C["surface2"], foreground=C["text"],
                    font=FONT_BODY, borderwidth=1, padding=(8, 6), relief="flat")
        s.map("Ghost.TButton",
              background=[("active", C["border2"]), ("disabled", C["surface"])],
              foreground=[("disabled", C["muted"])])

        s.configure("Danger.TButton", background=C["surface2"], foreground=C["red"],
                    font=FONT_BODY, borderwidth=1, padding=(8, 6), relief="flat")
        s.map("Danger.TButton",
              background=[("active", C["border2"])],
              foreground=[("active", C["red_hi"])])

        # Treeview
        s.configure("Treeview", background=C["surface2"], fieldbackground=C["surface2"],
                    foreground=C["text"], rowheight=28, borderwidth=0, font=FONT_DATA)
        s.configure("Treeview.Heading", background=C["border2"], foreground=C["muted"],
                    font=("Courier New", 8, "bold"), borderwidth=0, relief="flat")
        s.map("Treeview",
              background=[("selected", C["teal"])],
              foreground=[("selected", "#0a1a1a")])

        # Notebook
        s.configure("TNotebook", background=C["bg"], borderwidth=0, tabmargins=0)
        s.configure("TNotebook.Tab", background=C["surface"], foreground=C["muted"],
                    padding=(18, 9), font=FONT_LABEL)
        s.map("TNotebook.Tab",
              background=[("selected", C["surface2"])],
              foreground=[("selected", C["teal"])])

        # Scrollbar
        s.configure("TScrollbar", background=C["surface2"], troughcolor=C["bg"],
                    arrowcolor=C["muted"], borderwidth=0, relief="flat")

    # ------------------------------------------------------------------ #
    # Root layout                                                          #
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        root = tk.Frame(self, bg=C["bg"])
        root.pack(fill="both", expand=True, padx=16, pady=14)

        self._build_header(root)

        # Two-column top row (responsive via grid)
        top = tk.Frame(root, bg=C["bg"])
        top.pack(fill="x", pady=(12, 0))
        top.columnconfigure(0, weight=3)
        top.columnconfigure(1, weight=2)
        top.rowconfigure(0, weight=1)

        self._build_process_panel(top).grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        self._build_algo_panel(top).grid(row=0, column=1, sticky="nsew")

        # Tabbed area
        self.nb = ttk.Notebook(root)
        self.nb.pack(fill="both", expand=True, pady=(12, 0))

        self.tab_results = tk.Frame(self.nb, bg=C["bg"])
        self.tab_compare = tk.Frame(self.nb, bg=C["bg"])
        self.tab_monitor = tk.Frame(self.nb, bg=C["bg"])
        self.nb.add(self.tab_results, text="  Gantt & Results  ")
        self.nb.add(self.tab_compare, text="  Compare Algorithms  ")
        self.nb.add(self.tab_monitor, text="  Live System Monitor  ")

        self._build_results_tab(self.tab_results)
        self._build_compare_tab(self.tab_compare)
        self._build_monitor_tab(self.tab_monitor)

    def _bind_resize(self):
        self.bind("<Configure>", self._on_root_resize)

    def _on_root_resize(self, event=None):
        if self.last_comparison_rows and self.nb.index(self.nb.select()) == 1:
            self.after_idle(lambda: self._draw_comparison(self.last_comparison_rows))

    # ------------------------------------------------------------------ #
    # Header                                                               #
    # ------------------------------------------------------------------ #
    def _build_header(self, parent):
        hdr = tk.Frame(parent, bg=C["bg"])
        hdr.pack(fill="x")

        # Badge — terminal-style green dot
        dot = tk.Canvas(hdr, width=38, height=38, bg=C["bg"], highlightthickness=0)
        dot.create_oval(3, 3, 35, 35, fill=C["accent"], outline=C["accent_hi"], width=1)
        dot.create_text(19, 19, text="OS", fill="#0a1a0e", font=("Courier New", 11, "bold"))
        dot.pack(side="left", padx=(0, 12))

        tf = tk.Frame(hdr, bg=C["bg"])
        tf.pack(side="left")
        tk.Label(tf, text="CPU Scheduling Simulator", font=FONT_HEAD,
                 bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(tf, text="Operating Systems  ·  Process Scheduling Module",
                 font=FONT_CAPTION, bg=C["bg"], fg=C["muted"]).pack(anchor="w")

        # Status bar (right side)
        self._status_var = tk.StringVar(value="Ready — load processes and run a simulation.")
        tk.Label(hdr, textvariable=self._status_var, font=FONT_CAPTION,
                 bg=C["bg"], fg=C["muted"]).pack(side="right", anchor="e")

    def _set_status(self, msg):
        self._status_var.set(msg)

    # ------------------------------------------------------------------ #
    # Process queue panel                                                  #
    # ------------------------------------------------------------------ #
    def _build_process_panel(self, parent):
        card = ttk.Frame(parent, style="Card.TFrame", padding=14)

        # Section label
        self._section_label(card, "PROCESS QUEUE")
        ttk.Label(card, text="Add processes manually, import CSV, or use sample/random data.",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 10))

        # ── inline form ──
        form = tk.Frame(card, bg=C["surface"])
        form.pack(fill="x", pady=(0, 8))
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)
        form.columnconfigure(2, weight=1)
        form.columnconfigure(3, weight=0)

        self.e_arrival  = self._form_field(form, "Arrival", 0)
        self.e_burst    = self._form_field(form, "Burst",   1)
        self.e_priority = self._form_field(form, "Priority",2)
        self.e_priority.insert(0, "0")

        add_btn = ttk.Button(form, text="+ Add", style="Accent.TButton",
                             command=self._add_process)
        add_btn.grid(row=1, column=3, padx=(10, 0), sticky="ew")
        self.bind("<Return>", lambda e: self._add_process())

        # ── process treeview ──
        tv_frame = tk.Frame(card, bg=C["surface"])
        tv_frame.pack(fill="both", expand=True)
        cols = ("pid", "arrival", "burst", "priority")
        hdrs = {"pid": "PID", "arrival": "Arrival", "burst": "Burst", "priority": "Priority"}
        self.tv_procs = ttk.Treeview(tv_frame, columns=cols, show="headings", height=5)
        vsb = ttk.Scrollbar(tv_frame, orient="vertical", command=self.tv_procs.yview)
        self.tv_procs.configure(yscrollcommand=vsb.set)
        for c in cols:
            self.tv_procs.heading(c, text=hdrs[c])
            self.tv_procs.column(c, anchor="center", width=80, minwidth=60)
        self.tv_procs.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        # ── action rows ──
        row1 = tk.Frame(card, bg=C["surface"])
        row1.pack(fill="x", pady=(8, 0))
        ttk.Button(row1, text="Remove Selected", style="Danger.TButton",
                   command=self._remove_selected).pack(side="left")
        ttk.Button(row1, text="Clear All", style="Ghost.TButton",
                   command=self._clear_all).pack(side="left", padx=6)

        row2 = tk.Frame(card, bg=C["surface"])
        row2.pack(fill="x", pady=(6, 0))
        ttk.Button(row2, text="📂  Import CSV", style="Ghost.TButton",
                   command=self._import_csv).pack(side="left")
        ttk.Button(row2, text="🎲  Random", style="Ghost.TButton",
                   command=self._generate_random).pack(side="left", padx=6)
        ttk.Button(row2, text="Sample Data", style="Ghost.TButton",
                   command=self._load_sample_data).pack(side="right")

        return card

    def _form_field(self, parent, label, col):
        ttk.Label(parent, text=label, style="Cap.TLabel").grid(
            row=0, column=col, sticky="w", padx=(0 if col == 0 else 8, 0), pady=(0, 2))
        e = ttk.Entry(parent, width=9, font=FONT_DATA)
        e.grid(row=1, column=col, sticky="ew", padx=(0 if col == 0 else 8, 0))
        return e

    def _section_label(self, parent, text):
        row = tk.Frame(parent, bg=C["surface"])
        row.pack(fill="x", pady=(0, 2))
        # small green indicator bar
        tk.Frame(row, width=3, height=14, bg=C["teal"]).pack(side="left", padx=(0, 7))
        tk.Label(row, text=text, font=("Courier New", 8, "bold"),
                 bg=C["surface"], fg=C["teal"]).pack(side="left", anchor="w")

    # ------------------------------------------------------------------ #
    # Algorithm panel                                                      #
    # ------------------------------------------------------------------ #
    def _build_algo_panel(self, parent):
        card = ttk.Frame(parent, style="Card.TFrame", padding=14)

        self._section_label(card, "SCHEDULING ALGORITHM")
        ttk.Label(card, text="Select algorithm, configure parameters, then run.",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 8))

        self.algo_var = tk.StringVar(value=list(ALGORITHMS.keys())[0])
        combo = ttk.Combobox(card, textvariable=self.algo_var, state="readonly",
                             values=list(ALGORITHMS.keys()), font=FONT_DATA)
        combo.pack(fill="x", pady=(0, 8))
        combo.bind("<<ComboboxSelected>>", lambda e: self._build_params())

        self.params_frame = tk.Frame(card, bg=C["surface"])
        self.params_frame.pack(fill="x")
        self.param_entries = {}

        self.desc_var = tk.StringVar()
        ttk.Label(card, textvariable=self.desc_var, style="Muted.TLabel",
                  wraplength=270, justify="left").pack(anchor="w", pady=(6, 12))

        self.btn_run_sim = ttk.Button(card, text="▶  Run Simulation", style="Accent.TButton",
                                      command=self._run_simulation)
        self.btn_run_sim.pack(fill="x", pady=(0, 6))
        self.btn_compare = ttk.Button(card, text="Compare All Algorithms", style="Ghost.TButton",
                                      command=self._compare_all)
        self.btn_compare.pack(fill="x")

        self._build_params()
        return card

    def _build_params(self):
        for w in self.params_frame.winfo_children():
            w.destroy()
        self.param_entries.clear()

        name = self.algo_var.get()
        spec = ALGORITHMS[name]
        self.desc_var.set(spec["description"])

        for p in spec["params"]:
            row = tk.Frame(self.params_frame, bg=C["surface"])
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=p["label"], style="Muted.TLabel").pack(side="left")
            e = ttk.Entry(row, width=6, font=FONT_DATA)
            e.insert(0, str(p["default"]))
            e.pack(side="right")
            self.param_entries[p["name"]] = e

    def _read_params(self):
        name = self.algo_var.get()
        spec = ALGORITHMS[name]
        kwargs = {}
        for p in spec["params"]:
            raw = self.param_entries[p["name"]].get().strip()
            try:
                val = int(raw)
            except ValueError:
                raise ValueError(f"{p['label']} must be a whole number.")
            if p["name"] == "boost_interval":
                if val < 0:
                    raise ValueError(f"{p['label']} cannot be negative.")
            elif val <= 0:
                raise ValueError(f"{p['label']} must be a positive integer.")
            kwargs[p["name"]] = val
        return kwargs

    # ------------------------------------------------------------------ #
    # Results tab                                                          #
    # ------------------------------------------------------------------ #
    def _build_results_tab(self, parent):
        wrap = tk.Frame(parent, bg=C["bg"])
        wrap.pack(fill="both", expand=True, pady=(10, 0))

        # ── Gantt card ──
        gantt_card = ttk.Frame(wrap, style="Card.TFrame", padding=12)
        gantt_card.pack(fill="x")

        ctrl_row = tk.Frame(gantt_card, bg=C["surface"])
        ctrl_row.pack(fill="x", pady=(0, 8))
        self._section_label(gantt_card, "GANTT CHART")

        anim_row = tk.Frame(gantt_card, bg=C["surface"])
        anim_row.pack(fill="x", pady=(4, 6))
        ttk.Label(anim_row, text="Playback speed:", style="Muted.TLabel").pack(side="left")
        self.speed_var = tk.StringVar(value="Normal")
        ttk.Combobox(anim_row, textvariable=self.speed_var, state="readonly",
                     values=["Slow", "Normal", "Fast"], width=8, font=FONT_DATA
                     ).pack(side="left", padx=(4, 12))
        self.btn_animate = ttk.Button(anim_row, text="▶ Animate", style="Ghost.TButton",
                                      command=self._start_animation, state="disabled")
        self.btn_animate.pack(side="left", padx=(0, 6))
        self.btn_skip = ttk.Button(anim_row, text="⏭ Skip to End", style="Ghost.TButton",
                                   command=self._skip_to_end, state="disabled")
        self.btn_skip.pack(side="left")

        # ── real-time "mini OS" execution row ──
        rt_row = tk.Frame(gantt_card, bg=C["surface"])
        rt_row.pack(fill="x", pady=(2, 8))
        tk.Frame(rt_row, width=3, height=14, bg=C["orange"]).pack(side="left", padx=(0, 7))
        tk.Label(rt_row, text="REAL-TIME (MINI-OS)", font=("Courier New", 8, "bold"),
                 bg=C["surface"], fg=C["orange"]).pack(side="left", padx=(0, 12))

        if REALTIME_AVAILABLE:
            ttk.Label(rt_row, text="1 unit =", style="Muted.TLabel").pack(side="left")
            self.rt_speed_var = tk.StringVar(value="0.5s")
            ttk.Combobox(rt_row, textvariable=self.rt_speed_var, state="readonly",
                         values=["0.2s", "0.5s", "1.0s", "1.5s", "2.0s"],
                         width=6, font=FONT_DATA).pack(side="left", padx=(4, 12))
            self.btn_rt_run = ttk.Button(rt_row, text="🖥 Execute on Real OS",
                                        style="Accent.TButton",
                                        command=self._run_realtime, state="disabled")
            self.btn_rt_run.pack(side="left", padx=(0, 6))
            self.btn_rt_stop = ttk.Button(rt_row, text="■ Stop", style="Danger.TButton",
                                          command=self._stop_realtime, state="disabled")
            self.btn_rt_stop.pack(side="left")
            self.rt_status_var = tk.StringVar(value="Not running.")
            ttk.Label(rt_row, textvariable=self.rt_status_var, style="Muted.TLabel"
                      ).pack(side="left", padx=(12, 0))
        else:
            ttk.Label(rt_row,
                      text="Needs psutil (pip3 install psutil) to spawn and "
                           "supervise real OS processes.",
                      style="Muted.TLabel").pack(side="left")

        ch = tk.Frame(gantt_card, bg=C["surface"])
        ch.pack(fill="x")
        self.gantt_cv = tk.Canvas(ch, height=120, bg=C["surface2"], highlightthickness=0)
        hscroll = ttk.Scrollbar(ch, orient="horizontal", command=self.gantt_cv.xview)
        self.gantt_cv.configure(xscrollcommand=hscroll.set)
        self.gantt_cv.pack(fill="x", expand=True)
        hscroll.pack(fill="x")

        if REALTIME_AVAILABLE:
            self.rt_strip = tk.Frame(gantt_card, bg=C["surface"])
            self.rt_strip.pack(fill="x", pady=(8, 0))

        # ── bottom (table + stats) ──
        bot = tk.Frame(wrap, bg=C["bg"])
        bot.pack(fill="both", expand=True, pady=(10, 0))
        bot.columnconfigure(0, weight=3)
        bot.columnconfigure(1, weight=1)
        bot.rowconfigure(0, weight=1)

        # table card
        tc = ttk.Frame(bot, style="Card.TFrame", padding=12)
        tc.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        self._section_label(tc, "PER-PROCESS RESULTS")
        cols = ("pid", "arrival", "burst", "priority", "completion", "turnaround", "waiting")
        hdrs = {"pid": "PID", "arrival": "AT", "burst": "BT", "priority": "Prio",
                "completion": "CT", "turnaround": "TAT", "waiting": "WT"}
        tv_wrap = tk.Frame(tc, bg=C["surface"])
        tv_wrap.pack(fill="both", expand=True, pady=(6, 0))
        self.tv_results = ttk.Treeview(tv_wrap, columns=cols, show="headings", height=8)
        vsb2 = ttk.Scrollbar(tv_wrap, orient="vertical", command=self.tv_results.yview)
        self.tv_results.configure(yscrollcommand=vsb2.set)
        for c in cols:
            self.tv_results.heading(c, text=hdrs[c])
            self.tv_results.column(c, anchor="center", width=65, minwidth=50)
        self.tv_results.pack(side="left", fill="both", expand=True)
        vsb2.pack(side="right", fill="y")

        exp_row = tk.Frame(tc, bg=C["surface"])
        exp_row.pack(fill="x", pady=(8, 0))
        self.btn_csv = ttk.Button(exp_row, text="⬇ CSV", style="Ghost.TButton",
                                  command=self._export_csv, state="disabled")
        self.btn_csv.pack(side="left")
        self.btn_pdf = ttk.Button(exp_row, text="⬇ PDF Report", style="Ghost.TButton",
                                  command=self._export_pdf, state="disabled")
        self.btn_pdf.pack(side="left", padx=6)

        # stats card
        sc = ttk.Frame(bot, style="Card.TFrame", padding=12)
        sc.grid(row=0, column=1, sticky="nsew")
        self._section_label(sc, "SUMMARY")

        self.stat_vars = {}
        stat_defs = [
            ("avg_wt",           "Avg Wait Time"),
            ("avg_tat",          "Avg Turnaround"),
            ("avg_ct",           "Avg Completion"),
            ("throughput",       "Throughput"),
            ("context_switches", "Context Switches"),
        ]
        for key, caption in stat_defs:
            self.stat_vars[key] = self._stat_card(sc, caption)

    def _stat_card(self, parent, caption):
        box = ttk.Frame(parent, style="Inner.TFrame", padding=8)
        box.pack(fill="x", pady=3)
        v = tk.StringVar(value="—")
        ttk.Label(box, textvariable=v, style="StatVal.TLabel").pack(anchor="w")
        ttk.Label(box, text=caption, style="StatCap.TLabel").pack(anchor="w")
        return v

    # ------------------------------------------------------------------ #
    # Compare tab                                                          #
    # ------------------------------------------------------------------ #
    def _build_compare_tab(self, parent):
        wrap = ttk.Frame(parent, style="Card.TFrame", padding=14)
        wrap.pack(fill="both", expand=True, pady=(10, 0))

        hrow = tk.Frame(wrap, bg=C["surface"])
        hrow.pack(fill="x")
        self._section_label(wrap, "ALGORITHM COMPARISON")
        ttk.Label(wrap,
                  text="Each algorithm runs with its default parameters on the current process set.",
                  style="Muted.TLabel", wraplength=900).pack(anchor="w", pady=(2, 8))

        self.btn_cmp_pdf = ttk.Button(hrow, text="⬇ Export Comparison PDF",
                                      style="Ghost.TButton",
                                      command=self._export_compare_pdf, state="disabled")
        self.btn_cmp_pdf.pack(side="right")

        self.cmp_cv = tk.Canvas(wrap, bg=C["surface2"], highlightthickness=0)
        self.cmp_cv.pack(fill="both", expand=True)
        self.cmp_cv.bind("<Configure>", self._on_cmp_resize)

    def _on_cmp_resize(self, event=None):
        if self.last_comparison_rows:
            self._draw_comparison(self.last_comparison_rows)

    # ------------------------------------------------------------------ #
    # Live system monitor tab (psutil)                                     #
    # ------------------------------------------------------------------ #
    def _build_monitor_tab(self, parent):
        wrap = tk.Frame(parent, bg=C["bg"])
        wrap.pack(fill="both", expand=True, pady=(10, 0))

        if not PSUTIL_AVAILABLE:
            card = ttk.Frame(wrap, style="Card.TFrame", padding=20)
            card.pack(fill="both", expand=True)
            self._section_label(card, "LIVE SYSTEM MONITOR")
            ttk.Label(
                card,
                text=("The 'psutil' package is not installed, so live monitoring "
                      "is unavailable.\n\nInstall it and restart the app:\n\n"
                      "    pip3 install psutil\n\n"
                      "On some Ubuntu systems you may instead need:\n\n"
                      "    pip3 install --break-system-packages psutil\n"
                      "    # or: sudo apt install python3-psutil"),
                style="Muted.TLabel", justify="left",
            ).pack(anchor="w", pady=(10, 0))
            return

        # ── overview card: CPU / RAM stats, history charts, per-core bars ──
        overview = ttk.Frame(wrap, style="Card.TFrame", padding=14)
        overview.pack(fill="x")
        self._section_label(overview, "LIVE SYSTEM MONITOR")
        ttk.Label(overview, text="Real-time CPU & RAM usage via psutil — updates automatically.",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 10))

        ctrl = tk.Frame(overview, bg=C["surface"])
        ctrl.pack(fill="x", pady=(0, 10))
        ttk.Label(ctrl, text="Refresh:", style="Muted.TLabel").pack(side="left")
        self.monitor_interval_var = tk.StringVar(value="2s")
        ttk.Combobox(ctrl, textvariable=self.monitor_interval_var, state="readonly",
                     values=["1s", "2s", "3s", "5s"], width=5, font=FONT_DATA
                     ).pack(side="left", padx=(4, 14))
        self.monitor_interval_var.trace_add("write", lambda *a: self._update_monitor_interval())

        self.btn_monitor_toggle = ttk.Button(ctrl, text="⏸ Pause", style="Ghost.TButton",
                                             command=self._toggle_monitor)
        self.btn_monitor_toggle.pack(side="left")

        self.monitor_status_var = tk.StringVar(value="Starting…")
        ttk.Label(ctrl, textvariable=self.monitor_status_var, style="Muted.TLabel"
                  ).pack(side="right")

        stats_row = tk.Frame(overview, bg=C["surface"])
        stats_row.pack(fill="x", pady=(0, 6))
        for i in range(4):
            stats_row.columnconfigure(i, weight=1)

        self.monitor_stat_vars = {}
        for i, (key, caption) in enumerate([
            ("cpu", "CPU Usage"),
            ("ram", "RAM Usage"),
            ("load", "Load Avg (1m)"),
            ("procs", "Processes / Uptime"),
        ]):
            box = ttk.Frame(stats_row, style="Inner.TFrame", padding=8)
            box.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0))
            v = tk.StringVar(value="—")
            ttk.Label(box, textvariable=v, style="StatVal.TLabel").pack(anchor="w")
            ttk.Label(box, text=caption, style="StatCap.TLabel").pack(anchor="w")
            self.monitor_stat_vars[key] = v

        self.monitor_detail_var = tk.StringVar()
        ttk.Label(overview, textvariable=self.monitor_detail_var, style="Muted.TLabel"
                  ).pack(anchor="w", pady=(0, 10))

        charts_row = tk.Frame(overview, bg=C["surface"])
        charts_row.pack(fill="x", pady=(0, 10))
        charts_row.columnconfigure(0, weight=1)
        charts_row.columnconfigure(1, weight=1)

        cpu_box = tk.Frame(charts_row, bg=C["surface"])
        cpu_box.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        ttk.Label(cpu_box, text="CPU % (last 60 samples)", style="Muted.TLabel").pack(anchor="w")
        self.cpu_hist_cv = tk.Canvas(cpu_box, height=70, bg=C["surface2"], highlightthickness=0)
        self.cpu_hist_cv.pack(fill="x")

        ram_box = tk.Frame(charts_row, bg=C["surface"])
        ram_box.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ttk.Label(ram_box, text="RAM % (last 60 samples)", style="Muted.TLabel").pack(anchor="w")
        self.ram_hist_cv = tk.Canvas(ram_box, height=70, bg=C["surface2"], highlightthickness=0)
        self.ram_hist_cv.pack(fill="x")

        core_box = tk.Frame(overview, bg=C["surface"])
        core_box.pack(fill="x")
        ttk.Label(core_box, text="Per-core load", style="Muted.TLabel").pack(anchor="w")
        self.core_cv = tk.Canvas(core_box, height=46, bg=C["surface2"], highlightthickness=0)
        self.core_cv.pack(fill="x")

        # ── bottom row: process table + priority control panel ──
        bot = tk.Frame(wrap, bg=C["bg"])
        bot.pack(fill="both", expand=True, pady=(10, 0))
        bot.columnconfigure(0, weight=3)
        bot.columnconfigure(1, weight=1)
        bot.rowconfigure(0, weight=1)

        tbl_card = ttk.Frame(bot, style="Card.TFrame", padding=12)
        tbl_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        self._section_label(tbl_card, "RUNNING PROCESSES")

        search_row = tk.Frame(tbl_card, bg=C["surface"])
        search_row.pack(fill="x", pady=(6, 6))
        ttk.Label(search_row, text="Filter:", style="Muted.TLabel").pack(side="left")
        self.monitor_filter_var = tk.StringVar()
        ttk.Entry(search_row, textvariable=self.monitor_filter_var, font=FONT_DATA
                  ).pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.monitor_filter_var.trace_add("write", lambda *a: self._populate_process_table())

        tv_wrap = tk.Frame(tbl_card, bg=C["surface"])
        tv_wrap.pack(fill="both", expand=True)
        cols = ("pid", "name", "user", "cpu", "mem", "status", "nice", "threads")
        hdrs = {"pid": "PID", "name": "Name", "user": "User", "cpu": "CPU%",
                "mem": "MEM%", "status": "Status", "nice": "Nice", "threads": "Thr"}
        widths = {"pid": 55, "name": 150, "user": 80, "cpu": 55, "mem": 55,
                  "status": 80, "nice": 45, "threads": 40}
        self.tv_monitor = ttk.Treeview(tv_wrap, columns=cols, show="headings", height=14)
        vsb = ttk.Scrollbar(tv_wrap, orient="vertical", command=self.tv_monitor.yview)
        self.tv_monitor.configure(yscrollcommand=vsb.set)
        for c in cols:
            self.tv_monitor.heading(c, text=hdrs[c] + "  ⇅",
                                     command=lambda c=c: self._sort_monitor_by(c))
            self.tv_monitor.column(c, anchor="center", width=widths[c], minwidth=35)
        self.tv_monitor.column("name", anchor="w")
        self.tv_monitor.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tv_monitor.bind("<<TreeviewSelect>>", self._on_monitor_select)
        self.tv_monitor.tag_configure("rt_owned", background=C["surface2"],
                                       foreground=C["orange"])

        ctl_card = ttk.Frame(bot, style="Card.TFrame", padding=12)
        ctl_card.grid(row=0, column=1, sticky="nsew")
        self._section_label(ctl_card, "PROCESS PRIORITY")
        ttk.Label(ctl_card,
                  text="Select a process, then set its nice value (-20 = highest "
                       "priority, 19 = lowest). Raising priority usually needs sudo.",
                  style="Muted.TLabel", wraplength=240, justify="left"
                  ).pack(anchor="w", pady=(2, 10))

        self.monitor_selected_var = tk.StringVar(value="No process selected")
        ttk.Label(ctl_card, textvariable=self.monitor_selected_var, style="TLabel",
                  wraplength=240, justify="left").pack(anchor="w", pady=(0, 10))

        nice_row = tk.Frame(ctl_card, bg=C["surface"])
        nice_row.pack(fill="x", pady=(0, 8))
        ttk.Label(nice_row, text="Nice value:", style="Muted.TLabel").pack(side="left")
        self.monitor_nice_var = tk.StringVar()
        self.sp_nice = tk.Spinbox(
            nice_row, from_=NICE_MIN, to=NICE_MAX, width=5,
            textvariable=self.monitor_nice_var, font=FONT_DATA,
            bg=C["surface2"], fg=C["text"], buttonbackground=C["surface2"],
            insertbackground=C["text"], relief="flat", highlightthickness=0,
        )
        self.sp_nice.pack(side="left", padx=(6, 0))

        self.btn_apply_nice = ttk.Button(ctl_card, text="Apply Priority",
                                         style="Accent.TButton",
                                         command=self._apply_nice, state="disabled")
        self.btn_apply_nice.pack(fill="x", pady=(0, 6))

        self.monitor_msg_var = tk.StringVar()
        ttk.Label(ctl_card, textvariable=self.monitor_msg_var, style="Muted.TLabel",
                  wraplength=240, justify="left").pack(anchor="w")

        self._start_monitor_loop()

    # -- refresh loop -- #
    def _update_monitor_interval(self):
        label = self.monitor_interval_var.get()
        try:
            secs = int(label.rstrip("s"))
        except ValueError:
            secs = 2
        self.monitor_interval_ms = max(500, secs * 1000)

    def _toggle_monitor(self):
        self.monitor_running = not self.monitor_running
        if self.monitor_running:
            self.btn_monitor_toggle.config(text="⏸ Pause")
            self._monitor_tick()
        else:
            self.btn_monitor_toggle.config(text="▶ Resume")
            if self.monitor_job:
                self.after_cancel(self.monitor_job)
                self.monitor_job = None
            self.monitor_status_var.set("Paused")

    def _start_monitor_loop(self):
        self.monitor_running = True
        self.sys_metrics.prime()
        self._monitor_tick()

    def _monitor_tick(self):
        if not self.monitor_running:
            return
        try:
            sample = self.sys_metrics.sample()
            self._update_overview(sample)
            self._last_proc_rows = self.proc_monitor.snapshot()
            self._populate_process_table()
            self.monitor_status_var.set("● Live")
        except Exception as e:
            self.monitor_status_var.set(f"Monitor error: {e}")
        self.monitor_job = self.after(self.monitor_interval_ms, self._monitor_tick)

    # -- overview: stats, sparklines, per-core bars -- #
    def _update_overview(self, s):
        self.cpu_history.append(s["cpu_percent"])
        self.ram_history.append(s["mem_percent"])
        self.monitor_stat_vars["cpu"].set(f"{s['cpu_percent']:.1f}%")
        self.monitor_stat_vars["ram"].set(f"{s['mem_percent']:.1f}%")
        self.monitor_stat_vars["load"].set(
            f"{s['load_avg'][0]:.2f}" if s["load_avg"] else "n/a")
        self.monitor_stat_vars["procs"].set(
            f"{s['process_count']}  /  {format_uptime(s['uptime'])}")

        freq_str = f"   ·   CPU freq: {s['cpu_freq_current']:.0f} MHz" if s.get(
            "cpu_freq_current") else ""
        self.monitor_detail_var.set(
            f"RAM: {bytes_to_human(s['mem_used'])} / {bytes_to_human(s['mem_total'])}"
            f"   ·   Swap: {s['swap_percent']:.0f}% "
            f"({bytes_to_human(s['swap_used'])}/{bytes_to_human(s['swap_total'])})"
            f"   ·   Cores: {s['cpu_count_physical']} physical / "
            f"{s['cpu_count_logical']} logical{freq_str}")

        self._draw_sparkline(self.cpu_hist_cv, self.cpu_history, C["teal"])
        self._draw_sparkline(self.ram_hist_cv, self.ram_history, C["orange"])
        self._draw_core_bars(s["cpu_per_core"])

    def _draw_sparkline(self, cv, history, color):
        cv.delete("all")
        cv.update_idletasks()
        W = max(cv.winfo_width(), 200)
        H = max(cv.winfo_height(), 50)
        pad = 4
        if not history:
            return

        ymid = H - pad - (50 / 100.0) * (H - 2 * pad)
        cv.create_line(pad, ymid, W - pad, ymid, fill=C["grid"], dash=(2, 3))

        n = len(history)
        if n > 1:
            step = (W - 2 * pad) / (n - 1)
            points = []
            for i, v in enumerate(history):
                x = pad + i * step
                y = H - pad - (min(v, 100.0) / 100.0) * (H - 2 * pad)
                points.extend([x, y])
            if len(points) >= 4:
                cv.create_line(*points, fill=color, width=2, smooth=True)

        cv.create_text(W - pad - 2, pad + 6, text=f"{history[-1]:.0f}%", anchor="e",
                        fill=color, font=FONT_CAPTION)

    def _draw_core_bars(self, per_core):
        cv = self.core_cv
        cv.delete("all")
        cv.update_idletasks()
        W = max(cv.winfo_width(), 200)
        H = max(cv.winfo_height(), 40)
        n = len(per_core)
        if n == 0:
            return
        gap = 4
        bw = (W - gap * (n + 1)) / n
        for i, pct in enumerate(per_core):
            x1 = gap + i * (bw + gap)
            x2 = x1 + bw
            cv.create_rectangle(x1, 4, x2, H - 14, fill=C["border2"], outline="")
            bar_h = (H - 18) * (pct / 100.0)
            color = C["teal"] if pct < 70 else (C["yellow"] if pct < 90 else C["red"])
            cv.create_rectangle(x1, H - 14 - bar_h, x2, H - 14, fill=color, outline="")
            if bw > 18:
                cv.create_text((x1 + x2) / 2, H - 6, text=f"C{i}", fill=C["muted"],
                                font=("Courier New", 6))

    # -- process table: sort, filter, select -- #
    _MONITOR_NUMERIC_FIELDS = {"pid", "cpu_percent", "memory_percent", "nice", "num_threads"}

    def _monitor_sort_key(self, row, field):
        v = row.get(field)
        if field in self._MONITOR_NUMERIC_FIELDS:
            return v if isinstance(v, (int, float)) else -1
        return v.lower() if isinstance(v, str) else ""

    def _populate_process_table(self):
        if not hasattr(self, "tv_monitor"):
            return
        filt = self.monitor_filter_var.get().strip().lower()
        rows = self._last_proc_rows
        if filt:
            rows = [r for r in rows
                    if filt in r["name"].lower() or filt in str(r["pid"])]

        field = self.monitor_sort_col
        rows = sorted(rows, key=lambda r: self._monitor_sort_key(r, field),
                      reverse=self.monitor_sort_desc)

        prev_selection = self.selected_pid
        self.tv_monitor.delete(*self.tv_monitor.get_children())
        for r in rows[:300]:  # cap rendering on very busy systems
            iid = str(r["pid"])
            tags = ("rt_owned",) if r["pid"] in self.rt_active_os_pids else ()
            self.tv_monitor.insert("", "end", iid=iid, values=(
                r["pid"], r["name"], r["username"], f"{r['cpu_percent']:.1f}",
                f"{r['memory_percent']:.1f}", r["status"],
                r["nice"] if r["nice"] is not None else "—", r["num_threads"]),
                tags=tags)
        if prev_selection is not None and str(prev_selection) in self.tv_monitor.get_children():
            self.tv_monitor.selection_set(str(prev_selection))

    def _sort_monitor_by(self, col):
        key_map = {"pid": "pid", "name": "name", "user": "username", "cpu": "cpu_percent",
                   "mem": "memory_percent", "status": "status", "nice": "nice",
                   "threads": "num_threads"}
        field = key_map.get(col, "cpu_percent")
        if self.monitor_sort_col == field:
            self.monitor_sort_desc = not self.monitor_sort_desc
        else:
            self.monitor_sort_col = field
            self.monitor_sort_desc = True
        self._populate_process_table()

    def _on_monitor_select(self, event=None):
        sel = self.tv_monitor.selection()
        if not sel:
            self.selected_pid = None
            self.monitor_selected_var.set("No process selected")
            self.btn_apply_nice.config(state="disabled")
            return
        pid = int(sel[0])
        self.selected_pid = pid
        row = next((r for r in self._last_proc_rows if r["pid"] == pid), None)
        if row is None:
            return
        self.monitor_selected_var.set(
            f"PID {row['pid']}  ·  {row['name']}\n"
            f"User: {row['username']}  ·  Status: {row['status']}")
        self.monitor_nice_var.set(str(row["nice"]) if row["nice"] is not None else "0")
        self.btn_apply_nice.config(state="normal")
        self.monitor_msg_var.set("")

    def _apply_nice(self):
        if self.selected_pid is None:
            return
        try:
            value = int(self.monitor_nice_var.get())
        except ValueError:
            self.monitor_msg_var.set("Nice value must be a whole number.")
            return
        ok, msg = self.proc_monitor.set_nice(self.selected_pid, value)
        self.monitor_msg_var.set(msg)
        if ok:
            self._set_status(msg)

    # ------------------------------------------------------------------ #
    # Process management                                                   #
    # ------------------------------------------------------------------ #
    def _next_pid(self):
        pid = f"P{self._pid_counter}"
        self._pid_counter += 1
        return pid

    def _resync_counter(self):
        mx = 0
        for p in self.processes:
            if p.pid.startswith("P") and p.pid[1:].isdigit():
                mx = max(mx, int(p.pid[1:]))
        self._pid_counter = mx + 1

    def _color(self, pid):
        if pid not in self.pid_colors:
            self.pid_colors[pid] = PALETTE[len(self.pid_colors) % len(PALETTE)]
        return self.pid_colors[pid]

    def _add_process(self):
        try:
            arrival  = int(self.e_arrival.get())
            burst    = int(self.e_burst.get())
            priority = int(self.e_priority.get() or 0)
            if burst <= 0 or arrival < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid input",
                                 "Arrival ≥ 0 and burst must be a positive integer.")
            return
        pid = self._next_pid()
        p = Process(pid, arrival, burst, priority)
        self.processes.append(p)
        self._color(pid)
        self.tv_procs.insert("", "end", iid=pid, values=(pid, arrival, burst, priority))
        self.e_arrival.delete(0, "end")
        self.e_burst.delete(0, "end")
        self.e_priority.delete(0, "end")
        self.e_priority.insert(0, "0")
        self.e_arrival.focus_set()
        self._set_status(f"{len(self.processes)} process(es) in queue.")

    def _remove_selected(self):
        for iid in self.tv_procs.selection():
            self.processes = [p for p in self.processes if p.pid != iid]
            self.tv_procs.delete(iid)
        self._set_status(f"{len(self.processes)} process(es) in queue.")

    def _clear_all(self):
        self._cancel_anim()
        self.processes.clear()
        self.pid_colors.clear()
        self._pid_counter = 1
        for row in self.tv_procs.get_children(): self.tv_procs.delete(row)
        for row in self.tv_results.get_children(): self.tv_results.delete(row)
        self.gantt_cv.delete("all")
        self.cmp_cv.delete("all")
        for v in self.stat_vars.values(): v.set("—")
        self.last_gantt = self.last_result = self.last_metrics = None
        self.last_algo_name = self.last_params = self.last_comparison_rows = None
        for btn in (self.btn_animate, self.btn_skip, self.btn_csv,
                    self.btn_pdf, self.btn_cmp_pdf):
            btn.config(state="disabled")
        self._set_status("Queue cleared.")

    def _load_sample_data(self):
        self._clear_all()
        sample = [(0, 5, 2), (1, 3, 1), (2, 8, 4), (3, 6, 3), (4, 2, 5)]
        for arrival, burst, prio in sample:
            pid = self._next_pid()
            p = Process(pid, arrival, burst, prio)
            self.processes.append(p)
            self._color(pid)
            self.tv_procs.insert("", "end", iid=pid, values=(pid, arrival, burst, prio))
        self._set_status("Sample data loaded — 5 processes ready.")

    def _generate_random(self):
        self._clear_all()
        t = 0
        for _ in range(random.randint(5, 9)):
            t += random.choice([0, 0, 1, 2])
            burst = random.randint(1, 9)
            prio  = random.randint(0, 5)
            pid   = self._next_pid()
            p = Process(pid, t, burst, prio)
            self.processes.append(p)
            self._color(pid)
            self.tv_procs.insert("", "end", iid=pid, values=(pid, t, burst, prio))
        self._set_status(f"Random set: {len(self.processes)} processes.")

    def _import_csv(self):
        path = filedialog.askopenfilename(
            title="Import processes from CSV",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            processes = import_processes_from_csv(path)
        except CSVFormatError as e:
            messagebox.showerror("Invalid CSV", str(e))
            return
        except OSError as e:
            messagebox.showerror("Could not read file", str(e))
            return

        seen = {}
        for p in processes:
            base = p.pid
            if base in seen:
                seen[base] += 1
                p.pid = f"{base}_{seen[base]}"
            else:
                seen[base] = 1

        self._clear_all()
        for p in processes:
            self.processes.append(p)
            self._color(p.pid)
            self.tv_procs.insert("", "end", iid=p.pid,
                                 values=(p.pid, p.arrival, p.burst, p.priority))
        self._resync_counter()
        self._set_status(f"Imported {len(processes)} processes from CSV.")

    # ------------------------------------------------------------------ #
    # Simulation                                                           #
    # ------------------------------------------------------------------ #
    def _run_simulation(self):
        if not self.processes:
            messagebox.showwarning("No processes", "Add at least one process first.")
            return
        algo_name = self.algo_var.get()
        try:
            kwargs = self._read_params()
        except ValueError as e:
            messagebox.showerror("Invalid parameter", str(e))
            return
        try:
            gantt, result = run_algorithm(algo_name, self.processes, **kwargs)
        except Exception as e:
            messagebox.showerror("Simulation failed", str(e))
            return
        metrics = compute_metrics(result, gantt)
        self._cancel_anim()
        self.last_gantt = gantt
        self.last_result = result
        self.last_metrics = metrics
        self.last_algo_name = algo_name
        self.last_params = kwargs
        self._render_gantt(gantt)
        self._fill_results(result, metrics)
        self.nb.select(self.tab_results)
        self.btn_animate.config(state="normal")
        self.btn_skip.config(state="disabled")
        self.btn_csv.config(state="normal")
        self.btn_pdf.config(state="normal")
        if REALTIME_AVAILABLE:
            self.btn_rt_run.config(state="normal")
        self._set_status(
            f"✓ {algo_name} — AvgWT: {metrics['avg_wt']:.2f}  "
            f"AvgTAT: {metrics['avg_tat']:.2f}  "
            f"CS: {metrics['context_switches']}")

    # ------------------------------------------------------------------ #
    # Gantt rendering                                                      #
    # ------------------------------------------------------------------ #
    def _render_gantt(self, gantt, reveal_until=None):
        cv = self.gantt_cv
        cv.delete("all")
        if not gantt:
            return

        unit = 38
        bar_h = 44
        top = 22
        total = gantt[-1][2]
        canvas_w = max(total * unit + 60, 600)
        cv.configure(scrollregion=(0, 0, canvas_w, 120))

        limit = total if reveal_until is None else max(0, reveal_until)
        animating = reveal_until is not None and reveal_until < total

        for pid, start, end in gantt:
            if start >= limit:
                continue
            ve = min(end, limit)
            x1 = 20 + start * unit
            x2 = 20 + ve * unit
            col = self._color(pid)

            # main block
            cv.create_rectangle(x1, top, x2, top + bar_h, fill=col,
                                 outline=C["bg"], width=2)
            # subtle shine
            if x2 - x1 > 6:
                cv.create_rectangle(x1 + 2, top + 2, x2 - 2, top + 8,
                                    fill="white", outline="", stipple="gray25")
            # pid label
            if x2 - x1 > 18:
                cv.create_text((x1 + x2) / 2, top + bar_h / 2,
                                text=pid, fill="#0a1a0e",
                                font=("Courier New", 9, "bold"))
            # start tick
            if ve >= end:
                cv.create_text(x1, top + bar_h + 14, text=str(start),
                                fill=C["muted"], font=FONT_CAPTION)

        if not animating:
            x_last = 20 + total * unit
            cv.create_text(x_last, top + bar_h + 14, text=str(total),
                            fill=C["muted"], font=FONT_CAPTION)
        else:
            xp = 20 + limit * unit
            cv.create_line(xp, top - 8, xp, top + bar_h + 8,
                            fill=C["cursor"], width=2, dash=(4, 2))
            label = f"{limit:.1f}" if isinstance(limit, float) else str(limit)
            cv.create_text(xp, top - 16, text=f"t={label}",
                            fill=C["cursor"], font=FONT_CAPTION)
            frac = (limit / total) if total else 0
            cv.xview_moveto(max(0.0, frac - 0.15))

    def _fill_results(self, result, metrics):
        for row in self.tv_results.get_children():
            self.tv_results.delete(row)
        for p in sorted(result, key=lambda x: x.pid):
            self.tv_results.insert("", "end", values=(
                p.pid, p.arrival, p.burst, p.priority,
                p.completion, p.turnaround, p.waiting))

        self.stat_vars["avg_wt"].set(f"{metrics['avg_wt']:.2f}")
        self.stat_vars["avg_tat"].set(f"{metrics['avg_tat']:.2f}")
        self.stat_vars["avg_ct"].set(f"{metrics['avg_ct']:.2f}")
        self.stat_vars["throughput"].set(f"{metrics['throughput']:.3f}")
        self.stat_vars["context_switches"].set(str(metrics["context_switches"]))

    # ------------------------------------------------------------------ #
    # Animation                                                            #
    # ------------------------------------------------------------------ #
    def _start_animation(self):
        if not self.last_gantt:
            return
        self._cancel_anim()
        self._anim_total = self.last_gantt[-1][2]
        self._anim_t = 0
        self._anim_delay = SPEED_MS.get(self.speed_var.get(), 70)
        self.btn_animate.config(state="disabled")
        self.btn_skip.config(state="normal")
        self._anim_tick()

    def _anim_tick(self):
        self._render_gantt(self.last_gantt, reveal_until=self._anim_t)
        if self._anim_t >= self._anim_total:
            self._anim_job = None
            self.btn_animate.config(state="normal")
            self.btn_skip.config(state="disabled")
            return
        self._anim_t += 1
        self._anim_job = self.after(self._anim_delay, self._anim_tick)

    def _skip_to_end(self):
        self._cancel_anim()
        self._render_gantt(self.last_gantt)
        self.btn_animate.config(state="normal")
        self.btn_skip.config(state="disabled")

    def _cancel_anim(self):
        if self._anim_job:
            self.after_cancel(self._anim_job)
            self._anim_job = None

    # ------------------------------------------------------------------ #
    # Real-time execution ("mini OS" mode)                                #
    #                                                                      #
    # _run_simulation() above computes the schedule instantly, on paper,  #
    # in microseconds -- useful for comparing algorithms. The methods     #
    # below instead EXECUTE that same plan for real: each simulated       #
    # process becomes a genuine, separate OS process, and the scheduler   #
    # decision is enforced with real SIGSTOP/SIGCONT signals in real      #
    # wall-clock time. The Gantt bars below are drawn as those real       #
    # events actually happen, not replayed from a known answer.           #
    # ------------------------------------------------------------------ #
    def _run_realtime(self):
        if not REALTIME_AVAILABLE:
            return
        if not self.last_gantt or not self.last_result:
            messagebox.showwarning("Nothing to execute", "Run a simulation first.")
            return
        if self.rt_scheduler is not None and self.rt_scheduler.is_running():
            return

        self._cancel_anim()
        unit_seconds = float(self.rt_speed_var.get().rstrip("s"))

        self.btn_rt_run.config(state="disabled")
        self.btn_rt_stop.config(state="normal")
        self.btn_animate.config(state="disabled")
        self.btn_skip.config(state="disabled")
        self.btn_run_sim.config(state="disabled")
        self.btn_compare.config(state="disabled")

        self.rt_sim_time = 0.0
        self.rt_active_os_pids = set()
        self.rt_run_start_wall = time.time()
        pids_in_order = [p.pid for p in sorted(self.last_result, key=lambda x: x.pid)]
        self._build_rt_strip(pids_in_order)

        self._set_status(f"🖥 Executing {self.last_algo_name} on real OS processes "
                          f"(1 unit = {unit_seconds:.1f}s real time)…")
        self.rt_status_var.set("Spawning real OS processes…")

        # Clear the canvas to t=0 and start drawing it live as it really happens.
        self._render_gantt(self.last_gantt, reveal_until=0)

        self.rt_scheduler = RealTimeScheduler(
            self.last_gantt, unit_seconds=unit_seconds,
            on_event=self._rt_on_event, tick_seconds=0.08,
        )
        self.rt_scheduler.start()
        self._rt_poll()

    def _build_rt_strip(self, pids):
        for w in self.rt_strip.winfo_children():
            w.destroy()
        self.rt_status_vars = {}
        for pid in pids:
            box = ttk.Frame(self.rt_strip, style="Inner.TFrame", padding=6)
            box.pack(side="left", padx=(0, 6), fill="y")
            sw = tk.Frame(box, width=8, height=8, bg=self._color(pid))
            sw.pack(side="left", padx=(0, 6))
            v = tk.StringVar(value=f"{pid}: waiting…")
            ttk.Label(box, textvariable=v, style="StatCap.TLabel").pack(side="left")
            self.rt_status_vars[pid] = v

    def _rt_on_event(self, kind, data):
        # Called from the RealTimeScheduler's background thread -- never
        # touch Tk widgets here. Just hand the event to the main thread.
        self.rt_queue.put((kind, data))

    def _rt_poll(self):
        drained_done = False
        while True:
            try:
                kind, data = self.rt_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "tick":
                self.rt_sim_time = data["sim_time"]
            elif kind == "segment_start":
                self.rt_sim_time = data["start"]
            elif kind == "segment_end":
                self.rt_sim_time = data["end"]
            elif kind == "done":
                drained_done = True

        # Live, real OS state for every worker spawned so far -- pulled
        # straight from psutil, not from anything this app remembered.
        if self.rt_scheduler is not None:
            snap = self.rt_scheduler.snapshot()
            self.rt_active_os_pids = {
                v["os_pid"] for v in snap.values() if v["sim_state"] != "TERMINATED"
            }
            for pid, v in snap.items():
                var = self.rt_status_vars.get(pid)
                if var is not None:
                    var.set(f"{pid}: OS pid {v['os_pid']} · {v['os_status']} · "
                             f"{v['os_cpu_percent']:.0f}% CPU · "
                             f"{v['real_run_seconds']:.1f}s real run time")
            self._populate_process_table()

        self._render_gantt(self.last_gantt, reveal_until=self.rt_sim_time)
        elapsed = time.time() - self.rt_run_start_wall
        self.rt_status_var.set(f"Running for real… {elapsed:.1f}s elapsed wall-clock time")

        if drained_done:
            self._rt_finish(cancelled=False)
            return

        self.rt_poll_job = self.after(100, self._rt_poll)

    def _rt_finish(self, cancelled):
        self.rt_poll_job = None
        elapsed = time.time() - self.rt_run_start_wall if self.rt_run_start_wall else 0
        self._render_gantt(self.last_gantt)  # full, final reveal
        if self.rt_scheduler is not None:
            self.rt_active_os_pids = set()
            self._populate_process_table()
        self.rt_scheduler = None

        self.btn_rt_run.config(state="normal")
        self.btn_rt_stop.config(state="disabled")
        self.btn_animate.config(state="normal")
        self.btn_run_sim.config(state="normal")
        self.btn_compare.config(state="normal")

        if cancelled:
            self.rt_status_var.set(f"Stopped after {elapsed:.1f}s — real OS processes terminated.")
            self._set_status("■ Real-time execution stopped; child processes cleaned up.")
        else:
            self.rt_status_var.set(f"✓ Finished — {elapsed:.1f}s of real wall-clock time.")
            self._set_status(f"✓ {self.last_algo_name} executed for real in {elapsed:.1f}s "
                              f"(every bar above is a real OS process that really ran).")

    def _stop_realtime(self):
        if self.rt_scheduler is not None:
            self.rt_scheduler.cancel()
        if self.rt_poll_job:
            self.after_cancel(self.rt_poll_job)
        self._rt_finish(cancelled=True)

    # ------------------------------------------------------------------ #
    # Export                                                               #
    # ------------------------------------------------------------------ #
    def _export_csv(self):
        if not self.last_result:
            return
        path = filedialog.asksaveasfilename(
            title="Save results as CSV", defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")], initialfile="scheduling_results.csv")
        if not path:
            return
        try:
            export_results_to_csv(path, self.last_result, self.last_metrics,
                                  self.last_algo_name, self.last_params)
            self._set_status(f"Results saved → {path}")
        except OSError as e:
            messagebox.showerror("Export failed", str(e))

    def _export_pdf(self):
        if not self.last_result:
            return
        path = filedialog.asksaveasfilename(
            title="Save report as PDF", defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf")], initialfile="scheduling_report.pdf")
        if not path:
            return
        try:
            export_report_to_pdf(path, self.last_gantt, self.last_result,
                                 self.last_metrics, self.last_algo_name,
                                 self.last_params, self.pid_colors)
            self._set_status(f"PDF report saved → {path}")
        except ImportError as e:
            messagebox.showerror("Missing dependency", str(e))
        except OSError as e:
            messagebox.showerror("Export failed", str(e))

    def _export_compare_pdf(self):
        if not self.last_comparison_rows:
            return
        path = filedialog.asksaveasfilename(
            title="Save comparison as PDF", defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf")], initialfile="algorithm_comparison.pdf")
        if not path:
            return
        try:
            export_comparison_to_pdf(path, self.last_comparison_rows)
            self._set_status(f"Comparison PDF saved → {path}")
        except ImportError as e:
            messagebox.showerror("Missing dependency", str(e))
        except OSError as e:
            messagebox.showerror("Export failed", str(e))

    # ------------------------------------------------------------------ #
    # Compare all algorithms                                               #
    # ------------------------------------------------------------------ #
    def _compare_all(self):
        if not self.processes:
            messagebox.showwarning("No processes", "Add at least one process first.")
            return
        rows = []
        for name, spec in ALGORITHMS.items():
            kwargs = {p["name"]: p["default"] for p in spec["params"]}
            gantt, result = run_algorithm(name, self.processes, **kwargs)
            m = compute_metrics(result, gantt)
            rows.append((name, m["avg_wt"], m["avg_tat"], m["context_switches"]))

        self.last_comparison_rows = rows
        self.btn_cmp_pdf.config(state="normal")
        self.nb.select(self.tab_compare)
        self.cmp_cv.update_idletasks()
        self._draw_comparison(rows)
        self._set_status("Comparison complete — all algorithms evaluated.")

    def _draw_comparison(self, rows):
        cv = self.cmp_cv
        cv.delete("all")
        cv.update_idletasks()
        W = max(cv.winfo_width(), 700)
        H = max(cv.winfo_height(), 240)

        ML = 68; MB = 90; MT = 30
        pw = W - ML - 30
        ph = H - MT - MB

        max_val = max((max(wt, tat) for _, wt, tat, _ in rows), default=1) * 1.2
        if max_val <= 0:
            max_val = 1

        n = len(rows)
        gw = pw / n
        bw = max(gw * 0.28, 10)

        # axes
        cv.create_line(ML, MT, ML, MT + ph, fill=C["border2"], width=1)
        cv.create_line(ML, MT + ph, ML + pw, MT + ph, fill=C["border2"], width=1)

        # gridlines + y labels
        for i in range(5):
            y = MT + ph - (ph * i / 4)
            val = max_val * i / 4
            cv.create_line(ML, y, ML + pw, y, fill=C["grid"], dash=(2, 4))
            cv.create_text(ML - 8, y, text=f"{val:.1f}", anchor="e",
                            fill=C["muted"], font=FONT_CAPTION)

        for idx, (name, wt, tat, cs) in enumerate(rows):
            cx = ML + idx * gw + gw / 2

            # WT bar (teal)
            wh = (wt / max_val) * ph
            x1 = cx - bw - 3
            cv.create_rectangle(x1, MT + ph - wh, x1 + bw, MT + ph,
                                  fill=C["teal"], outline="")
            if wh > 14:
                cv.create_text(x1 + bw / 2, MT + ph - wh - 9,
                                text=f"{wt:.1f}", fill=C["teal"], font=FONT_CAPTION)

            # TAT bar (orange)
            th = (tat / max_val) * ph
            x2 = cx + 3
            cv.create_rectangle(x2, MT + ph - th, x2 + bw, MT + ph,
                                  fill=C["orange"], outline="")
            if th > 14:
                cv.create_text(x2 + bw / 2, MT + ph - th - 9,
                                text=f"{tat:.1f}", fill=C["orange"], font=FONT_CAPTION)

            # algorithm label
            short = name.split(" - ")[0].split(" (")[0]
            cv.create_text(cx, MT + ph + 14, text=short, fill=C["text"],
                            font=("Courier New", 8, "bold"))
            cv.create_text(cx, MT + ph + 28, text=f"CS:{cs}", fill=C["muted"],
                            font=FONT_CAPTION)

        # legend
        ly = H - 16
        cv.create_rectangle(ML, ly - 7, ML + 12, ly + 5, fill=C["teal"], outline="")
        cv.create_text(ML + 18, ly - 1, text="Avg Waiting Time", anchor="w",
                        fill=C["muted"], font=FONT_CAPTION)
        cv.create_rectangle(ML + 150, ly - 7, ML + 162, ly + 5, fill=C["orange"], outline="")
        cv.create_text(ML + 168, ly - 1, text="Avg Turnaround Time", anchor="w",
                        fill=C["muted"], font=FONT_CAPTION)
        cv.create_text(ML + 330, ly - 1, text="CS = Context Switches", anchor="w",
                        fill=C["muted"], font=FONT_CAPTION)

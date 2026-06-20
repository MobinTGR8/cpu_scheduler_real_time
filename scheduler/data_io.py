"""
data_io.py
----------
Import/export helpers for the CPU Scheduling Simulator.

    import_processes_from_csv(path)
        Reads a CSV file of processes (arrival, burst, priority[, pid])
        and returns a list of Process objects.

    export_results_to_csv(path, result, metrics, algo_name, params)
        Writes the per-process results table + summary metrics to CSV.

    export_report_to_pdf(path, gantt, result, metrics, algo_name, params,
                          pid_colors)
        Renders a one-page PDF report containing the Gantt chart, the
        results table, and the summary metrics. Requires the `reportlab`
        package (pip install reportlab).

Kept separate from algorithms.py (pure scheduling logic) and gui.py
(presentation) so each file has a single, clear responsibility.
"""

import csv

from scheduler.algorithms import Process


class CSVFormatError(ValueError):
    """Raised when an uploaded process CSV is missing required columns
    or contains invalid values."""


# ---------------------------------------------------------------------------
# CSV import
# ---------------------------------------------------------------------------
def import_processes_from_csv(path):
    """
    Expected columns (case-insensitive): arrival, burst, priority, pid
    - arrival, burst are required.
    - priority defaults to 0 if missing.
    - pid is auto-generated (P1, P2, ...) if missing or blank.

    Returns a list of Process objects in file order.
    Raises CSVFormatError on missing required columns or bad rows.
    """
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise CSVFormatError("The file appears to be empty.")

        norm = {name.strip().lower(): name for name in reader.fieldnames}
        if "arrival" not in norm or "burst" not in norm:
            raise CSVFormatError(
                "CSV must contain at least 'arrival' and 'burst' columns. "
                f"Found columns: {', '.join(reader.fieldnames)}"
            )

        processes = []
        auto_counter = 1
        for line_num, row in enumerate(reader, start=2):
            try:
                arrival = int(float(row[norm["arrival"]]))
                burst = int(float(row[norm["burst"]]))
            except (KeyError, ValueError, TypeError):
                raise CSVFormatError(
                    f"Row {line_num}: arrival/burst must be numbers."
                )
            if burst <= 0 or arrival < 0:
                raise CSVFormatError(
                    f"Row {line_num}: arrival must be >= 0 and burst must be > 0."
                )

            priority = 0
            if "priority" in norm and row.get(norm["priority"], "").strip() != "":
                try:
                    priority = int(float(row[norm["priority"]]))
                except ValueError:
                    raise CSVFormatError(f"Row {line_num}: priority must be a number.")

            pid = None
            if "pid" in norm:
                pid = (row.get(norm["pid"]) or "").strip()
            if not pid:
                pid = f"P{auto_counter}"
            auto_counter += 1

            processes.append(Process(pid, arrival, burst, priority))

        if not processes:
            raise CSVFormatError("No process rows found in the file.")

        return processes


# ---------------------------------------------------------------------------
# CSV export (results table)
# ---------------------------------------------------------------------------
def export_results_to_csv(path, result, metrics, algo_name, params=None):
    result_sorted = sorted(result, key=lambda p: p.pid)

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Algorithm", algo_name])
        if params:
            writer.writerow(["Parameters", ", ".join(f"{k}={v}" for k, v in params.items())])
        writer.writerow([])
        writer.writerow(["PID", "Arrival", "Burst", "Priority",
                          "Completion", "Turnaround", "Waiting"])
        for p in result_sorted:
            writer.writerow([p.pid, p.arrival, p.burst, p.priority,
                              p.completion, p.turnaround, p.waiting])
        writer.writerow([])
        writer.writerow(["Average Waiting Time", f"{metrics['avg_wt']:.2f}"])
        writer.writerow(["Average Turnaround Time", f"{metrics['avg_tat']:.2f}"])
        writer.writerow(["Average Completion Time", f"{metrics['avg_ct']:.2f}"])
        writer.writerow(["Throughput", f"{metrics['throughput']:.4f}"])
        writer.writerow(["Context Switches", metrics["context_switches"]])


# ---------------------------------------------------------------------------
# PDF export (Gantt chart + results table + metrics)
# ---------------------------------------------------------------------------
def export_report_to_pdf(path, gantt, result, metrics, algo_name, params, pid_colors):
    """Requires reportlab. Raises ImportError with a friendly message if
    it isn't installed, so the GUI can show a helpful dialog."""
    try:
        from reportlab.lib.pagesizes import landscape, A4
        from reportlab.lib.units import mm
        from reportlab.lib.colors import HexColor, black, white
        from reportlab.pdfgen import canvas as pdf_canvas
    except ImportError as exc:
        raise ImportError(
            "PDF export requires the 'reportlab' package. "
            "Install it with: pip install reportlab"
        ) from exc

    page_w, page_h = landscape(A4)
    c = pdf_canvas.Canvas(path, pagesize=landscape(A4))
    margin = 15 * mm

    # ---- Header ----
    c.setFont("Helvetica-Bold", 16)
    c.drawString(margin, page_h - margin, "CPU Scheduling Simulator \u2014 Report")
    c.setFont("Helvetica", 10)
    c.drawString(margin, page_h - margin - 16, f"Algorithm: {algo_name}")
    if params:
        param_str = ", ".join(f"{k} = {v}" for k, v in params.items())
        c.drawString(margin, page_h - margin - 30, f"Parameters: {param_str}")

    # ---- Gantt chart ----
    gantt_top = page_h - margin - 55
    gantt_left = margin
    bar_height = 16 * mm
    total_time = gantt[-1][2] if gantt else 1
    max_width = page_w - 2 * margin
    unit_width = min(10 * mm, max_width / max(total_time, 1))

    c.setFont("Helvetica-Bold", 11)
    c.drawString(margin, gantt_top + 8, "Gantt Chart")

    for pid, start, end in gantt:
        x1 = gantt_left + start * unit_width
        x2 = gantt_left + end * unit_width
        color_hex = pid_colors.get(pid, "#3ddc97")
        c.setFillColor(HexColor(color_hex))
        c.rect(x1, gantt_top - bar_height, x2 - x1, bar_height, fill=1, stroke=1)
        c.setFillColor(black)
        c.setFont("Helvetica-Bold", 8)
        c.drawCentredString((x1 + x2) / 2, gantt_top - bar_height / 2 - 3, str(pid))
        c.setFont("Helvetica", 6)
        c.drawString(x1, gantt_top - bar_height - 9, str(start))

    last_end = gantt[-1][2] if gantt else 0
    c.drawString(gantt_left + last_end * unit_width, gantt_top - bar_height - 9, str(last_end))

    # ---- Results table ----
    table_top = gantt_top - bar_height - 30
    headers = ["PID", "Arrival", "Burst", "Priority", "Completion", "Turnaround", "Waiting"]
    col_w = 28 * mm
    row_h = 7 * mm

    c.setFont("Helvetica-Bold", 11)
    c.drawString(margin, table_top, "Per-Process Results")

    header_y = table_top - 14
    c.setFont("Helvetica-Bold", 9)
    for i, h in enumerate(headers):
        c.drawString(margin + i * col_w, header_y, h)
    c.line(margin, header_y - 3, margin + len(headers) * col_w, header_y - 3)

    c.setFont("Helvetica", 9)
    result_sorted = sorted(result, key=lambda p: p.pid)
    y = header_y - 3
    for p in result_sorted:
        y -= row_h
        row_vals = [p.pid, p.arrival, p.burst, p.priority,
                    p.completion, p.turnaround, p.waiting]
        for i, v in enumerate(row_vals):
            c.drawString(margin + i * col_w, y, str(v))

    # ---- Summary ----
    summary_top = y - 20
    c.setFont("Helvetica-Bold", 11)
    c.drawString(margin, summary_top, "Summary")
    c.setFont("Helvetica", 9)
    summary_lines = [
        f"Average Waiting Time: {metrics['avg_wt']:.2f}",
        f"Average Turnaround Time: {metrics['avg_tat']:.2f}",
        f"Average Completion Time: {metrics['avg_ct']:.2f}",
        f"Throughput: {metrics['throughput']:.4f} processes/unit time",
        f"Context Switches: {metrics['context_switches']}",
    ]
    sy = summary_top - 14
    for line in summary_lines:
        c.drawString(margin, sy, line)
        sy -= 12

    c.showPage()
    c.save()


# ---------------------------------------------------------------------------
# PDF export (algorithm comparison bar chart + table)
# ---------------------------------------------------------------------------
def export_comparison_to_pdf(path, rows):
    """rows: list of (algo_name, avg_waiting_time, avg_turnaround_time,
    context_switches) tuples, as produced by the Compare All view."""
    try:
        from reportlab.lib.pagesizes import landscape, A4
        from reportlab.lib.units import mm
        from reportlab.lib.colors import HexColor, black
        from reportlab.pdfgen import canvas as pdf_canvas
    except ImportError as exc:
        raise ImportError(
            "PDF export requires the 'reportlab' package. "
            "Install it with: pip install reportlab"
        ) from exc

    page_w, page_h = landscape(A4)
    c = pdf_canvas.Canvas(path, pagesize=landscape(A4))
    margin = 15 * mm

    c.setFont("Helvetica-Bold", 16)
    c.drawString(margin, page_h - margin, "CPU Scheduling Simulator — Algorithm Comparison")
    c.setFont("Helvetica", 9)
    c.drawString(margin, page_h - margin - 14,
                 "Each algorithm run with its own default parameters.")

    # ---- Bar chart ----
    chart_top = page_h - margin - 40
    chart_bottom = margin + 90
    chart_left = margin + 15 * mm
    chart_right = page_w - margin
    plot_h = chart_top - chart_bottom
    plot_w = chart_right - chart_left

    max_val = max((max(wt, tat) for _, wt, tat, _cs in rows), default=1) * 1.2 or 1
    n = len(rows)
    group_w = plot_w / n
    bar_w = group_w * 0.30

    c.setStrokeColor(HexColor("#cccccc"))
    c.line(chart_left, chart_bottom, chart_left, chart_top)
    c.line(chart_left, chart_bottom, chart_right, chart_bottom)

    c.setFont("Helvetica", 7)
    for i in range(5):
        y = chart_bottom + plot_h * i / 4
        val = max_val * i / 4
        c.setStrokeColor(HexColor("#eeeeee"))
        c.line(chart_left, y, chart_right, y)
        c.setFillColor(black)
        c.drawRightString(chart_left - 4, y - 2, f"{val:.1f}")

    for idx, (name, wt, tat, cs) in enumerate(rows):
        cx = chart_left + idx * group_w + group_w / 2
        wt_h = (wt / max_val) * plot_h
        tat_h = (tat / max_val) * plot_h

        c.setFillColor(HexColor("#3ddc97"))
        x1 = cx - bar_w - 2
        c.rect(x1, chart_bottom, bar_w, wt_h, fill=1, stroke=0)
        c.setFillColor(black)
        c.setFont("Helvetica", 6)
        c.drawCentredString(x1 + bar_w / 2, chart_bottom + wt_h + 3, f"{wt:.1f}")

        c.setFillColor(HexColor("#ff8c42"))
        x2 = cx + 2
        c.rect(x2, chart_bottom, bar_w, tat_h, fill=1, stroke=0)
        c.setFillColor(black)
        c.drawCentredString(x2 + bar_w / 2, chart_bottom + tat_h + 3, f"{tat:.1f}")

        short = name.split(" - ")[0].split(" (")[0]
        c.setFont("Helvetica-Bold", 7)
        c.drawCentredString(cx, chart_bottom - 10, short)
        c.setFont("Helvetica", 6)
        c.drawCentredString(cx, chart_bottom - 20, f"CS: {cs}")

    # Legend
    legend_y = chart_bottom - 38
    c.setFillColor(HexColor("#3ddc97"))
    c.rect(chart_left, legend_y, 8, 8, fill=1, stroke=0)
    c.setFillColor(black)
    c.setFont("Helvetica", 8)
    c.drawString(chart_left + 12, legend_y + 1, "Avg Waiting Time")
    c.setFillColor(HexColor("#ff8c42"))
    c.rect(chart_left + 110, legend_y, 8, 8, fill=1, stroke=0)
    c.setFillColor(black)
    c.drawString(chart_left + 122, legend_y + 1, "Avg Turnaround Time")
    c.drawString(chart_left + 240, legend_y + 1, "CS = Context Switches")

    # ---- Table ----
    table_top = legend_y - 20
    headers = ["Algorithm", "Avg Waiting Time", "Avg Turnaround Time", "Context Switches"]
    col_w = 55 * mm
    c.setFont("Helvetica-Bold", 9)
    for i, h in enumerate(headers):
        c.drawString(margin + i * col_w, table_top, h)
    c.line(margin, table_top - 3, margin + len(headers) * col_w, table_top - 3)

    c.setFont("Helvetica", 9)
    y = table_top - 3
    for name, wt, tat, cs in rows:
        y -= 14
        c.drawString(margin, y, name)
        c.drawString(margin + col_w, y, f"{wt:.2f}")
        c.drawString(margin + 2 * col_w, y, f"{tat:.2f}")
        c.drawString(margin + 3 * col_w, y, str(cs))

    c.showPage()
    c.save()

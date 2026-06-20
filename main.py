"""
main.py
-------
Entry point for the CPU Scheduling Simulator.

Run with:
    python3 main.py
"""

from scheduler.gui import SchedulerApp


def main():
    app = SchedulerApp()
    app.mainloop()


if __name__ == "__main__":
    main()

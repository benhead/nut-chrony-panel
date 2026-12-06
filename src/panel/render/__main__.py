"""Preview every screen state in the terminal:  python -m panel.render"""

import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from panel import samples
from panel.render import render_clock, render_gps, render_ups


def box(title, lines):
    print(title)
    print("  +" + "-" * 16 + "+")
    for l in lines:
        print(f"  |{l}|")
    print("  +" + "-" * 16 + "+\n")


def main():
    now = time.time()
    for label, snap in samples.ups_scenarios(now):
        box(label, render_ups(snap, now))
    for label, gps, chrony in samples.gps_scenarios(now):
        box(label, render_gps(gps, chrony, now))

    utc_now = datetime.now(timezone.utc)
    box("Clock, local", render_clock(utc_now, ZoneInfo("America/New_York")))
    box("Clock, UTC", render_clock(utc_now, timezone.utc))


if __name__ == "__main__":
    main()

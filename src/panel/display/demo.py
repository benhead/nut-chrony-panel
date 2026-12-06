"""Demo: show the screens on the three LCDs (or in the terminal), with sample data.

    python -m panel.display.demo --console        # on a PC: terminal "LCDs"
    python -m panel.display.demo                  # on the Pi: real LCDs on I2C bus 1

Runs a live clock (switching between local time and UTC every 10 s, standing in
for the Zone button) and cycles the UPS and GPS screens through their sample
states every 5 s. Ctrl-C stops it and leaves a "stopped" message on each LCD.

Options:
    --ups 0x27 --clock 0x26 --gps 0x25   I2C addresses (defaults shown)
    --bus 1                              I2C bus number (1 on all but the very first Pis)
    --no-batch                           one I2C transaction per byte (fallback)
    --zone America/New_York              local time zone
"""

from __future__ import annotations

import argparse
import logging
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from panel import samples
from panel.render import render_clock, render_gps, render_ups


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--console", action="store_true", help="draw in the terminal instead of on LCDs")
    p.add_argument("--bus", type=int, default=1)
    p.add_argument("--ups", type=lambda s: int(s, 0), default=0x27)
    p.add_argument("--clock", type=lambda s: int(s, 0), default=0x26)
    p.add_argument("--gps", type=lambda s: int(s, 0), default=0x25)
    p.add_argument("--no-batch", action="store_true")
    p.add_argument("--zone", default="America/New_York")
    return p.parse_args()


def sleep_until_next_second() -> None:
    """Wake just after the next whole second, so the seconds digit changes on time."""
    time.sleep(1.0 - (time.time() % 1.0) + 0.001)


def main() -> None:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    local_zone = ZoneInfo(args.zone)

    if args.console:
        from panel.display.console import ConsoleDisplay, ConsolePanel

        ups_d = ConsoleDisplay(f"UPS 0x{args.ups:02x}")
        clock_d = ConsoleDisplay(f"Clock 0x{args.clock:02x}")
        gps_d = ConsoleDisplay(f"GPS 0x{args.gps:02x}")
        panel = ConsolePanel([ups_d, clock_d, gps_d])
        redraw = panel.draw
        bus = None
    else:
        from panel.display.lcd1602 import Lcd1602, SMBusI2C

        bus = SMBusI2C(args.bus, batch=not args.no_batch)
        ups_d = Lcd1602(bus, args.ups)
        clock_d = Lcd1602(bus, args.clock)
        gps_d = Lcd1602(bus, args.gps)
        redraw = lambda: None

    try:
        while True:
            now = time.time()
            tick = int(now)
            zone = local_zone if (tick // 10) % 2 == 0 else timezone.utc

            # Clock first, so the seconds digit changes as close to the second as possible.
            clock_d.show(render_clock(datetime.fromtimestamp(now, timezone.utc), zone))

            ups_list = samples.ups_scenarios(now)
            _, ups_snap = ups_list[(tick // 5) % len(ups_list)]
            ups_d.show(render_ups(ups_snap, now))

            gps_list = samples.gps_scenarios(now)
            _, gps_snap, chrony_snap = gps_list[(tick // 5) % len(gps_list)]
            gps_d.show(render_gps(gps_snap, chrony_snap, now))

            redraw()
            sleep_until_next_second()
    except KeyboardInterrupt:
        for d in (ups_d, clock_d, gps_d):
            d.show(("panel demo", "stopped"))
        redraw()
    finally:
        if bus is not None:
            bus.close()


if __name__ == "__main__":
    main()

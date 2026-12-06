"""UPS screen.

    OL 116.7V 59.9Hz     on line power: input voltage + frequency
    OB 12:34   12.9V     on battery: time on battery + battery voltage
    BAT 100% LD  63%     always: battery charge + load

Flags:
    OL↑ / OL↓            automatic voltage regulation boosting / trimming
    LB                   replaces OB when the battery is low
    BAT!                 UPS wants its battery replaced (RB)
    LD!                  overload (OVER)
"""

from __future__ import annotations

import time

from panel.model import UpsSnapshot
from panel.render import fmt


def render_ups(
    snap: UpsSnapshot | None, now: float, stale_after: float = 15.0
) -> tuple[str, str]:
    if snap is None:
        return fmt.line("UPS NO DATA"), fmt.line("waiting for upsd")
    if now - snap.received_at > stale_after:
        last_ok = time.strftime("%H:%M", time.localtime(snap.received_at))
        return fmt.line("UPS DATA STALE"), fmt.line(f"last ok {last_ok}")
    return _line1(snap, now), _line2(snap)


def _line1(snap: UpsSnapshot, now: float) -> str:
    if snap.on_battery:
        label = "LB" if snap.low_battery else "OB"
        if snap.on_battery_since is None:
            timer = "--:--"
        else:
            timer = fmt.elapsed(now - snap.on_battery_since)
        volts = fmt.number(snap.battery_voltage, 4, 1)
        return fmt.line(f"{label} {timer}   {volts}V")

    if "BOOST" in snap.status:
        flag = fmt.ARROW_UP
    elif "TRIM" in snap.status:
        flag = fmt.ARROW_DOWN
    else:
        flag = " "
    volts = fmt.number(snap.input_voltage, 5, 1)
    hertz = fmt.number(snap.input_frequency, 4, 1)
    return fmt.line(f"OL{flag}{volts}V {hertz}Hz")


def _line2(snap: UpsSnapshot) -> str:
    bat_flag = "!" if snap.replace_battery else " "
    load_flag = "!" if snap.overloaded else " "
    charge = fmt.number(snap.battery_charge, 3)
    load = fmt.number(snap.load, 3)
    return fmt.line(f"BAT{bat_flag}{charge}% LD{load_flag}{load}%")

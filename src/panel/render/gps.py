"""GPS / chrony screen.

    3D+D 10/24 30dB      line 1, gpsd: fix, used/visible satellites, average signal
    PPS  S1  σ 412ns     line 2, chrony normal: RMS offset
    HOLD S1  ±38.2µs     line 2, chrony holdover: root distance (climbing)
    NTP  S2  σ1.84ms     line 2, fallback to an NTP server
    NONE S-   ------     line 2, not synchronised

The two lines come from independent sources and go stale independently.
"""

from __future__ import annotations

from panel.model import ChronySnapshot, ChronyState, GpsSnapshot, chrony_state
from panel.render import fmt


def render_gps(
    gps: GpsSnapshot | None,
    chrony: ChronySnapshot | None,
    now: float,
    *,
    refclocks: frozenset[str] = frozenset({"PPS"}),
    holdover_after: float = 64.0,
    gps_stale_after: float = 10.0,
    chrony_stale_after: float = 15.0,
) -> tuple[str, str]:
    return (
        gps_line(gps, now, gps_stale_after),
        chrony_line(chrony, now, refclocks, holdover_after, chrony_stale_after),
    )


def gps_line(gps: GpsSnapshot | None, now: float, stale_after: float = 10.0) -> str:
    if gps is None or now - gps.received_at > stale_after:
        return fmt.line("GPS NO DATA")

    if gps.mode == 3:
        fix = "3D"
    elif gps.mode == 2:
        fix = "2D"
    else:
        fix = "NONE"
    if fix != "NONE" and gps.differential:
        fix += "+D"

    used = fmt.number(min(gps.used_count, 99), 2)
    visible = str(min(gps.visible_count, 99)).ljust(2)
    signal = fmt.number(gps.average_signal, 2)
    return fmt.line(f"{fix:<4} {used}/{visible} {signal}dB")


def chrony_line(
    snap: ChronySnapshot | None,
    now: float,
    refclocks: frozenset[str] = frozenset({"PPS"}),
    holdover_after: float = 64.0,
    stale_after: float = 15.0,
) -> str:
    if snap is None or now - snap.received_at > stale_after:
        return fmt.line("CHRONY NO DATA")

    state = chrony_state(snap, now, refclocks, holdover_after)

    if state is ChronyState.UNSYNCED:
        return _layout("NONE", "S-", " ", "------")

    stratum = f"S{snap.stratum}"
    if state is ChronyState.HOLDOVER:
        source = "HOLD"
        symbol, value = fmt.PLUS_MINUS, fmt.duration(snap.root_distance)
    else:
        if state is ChronyState.NORMAL:
            source = snap.reference_name[:4]
        elif state is ChronyState.LOCAL:
            source = "LCL"
        else:
            source = "NTP"
        symbol, value = fmt.SIGMA, fmt.duration(snap.rms_offset)
    return _layout(source, stratum, symbol, value)


def _layout(source: str, stratum: str, symbol: str, value: str) -> str:
    # source (4) + space + stratum (3, room for S10+) + space + symbol + value (6) = 16
    return fmt.line(f"{source:<4} {stratum:<3} {symbol}{value:>6}")

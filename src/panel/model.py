"""Data model: immutable snapshots of each data source, plus small pure helpers.

Each collector (NUT, gpsd, chrony) builds one of these snapshots every time it
gets fresh data and hands it to the controller. Snapshots never change after
creation (frozen dataclasses, similar to Java records), so they can be shared
freely without copying or locking.

All timestamps are wall-clock epoch seconds (``time.time()``), because the
renderers show some of them to the user ("last ok 19:02").

Targets Python 3.11 (Raspberry Pi OS Bookworm).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


# ---------------------------------------------------------------------------
# UPS (NUT)
# ---------------------------------------------------------------------------

def _float_or_none(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class UpsSnapshot:
    """One reading of the UPS variables from upsd."""

    received_at: float
    status: frozenset[str]              # tokens from ups.status, e.g. {"OL", "CHRG"}
    input_voltage: float | None
    input_frequency: float | None
    battery_voltage: float | None
    battery_charge: float | None        # percent
    load: float | None                  # percent
    on_battery_since: float | None = None   # epoch of the OL->OB change (see track_on_battery)

    @classmethod
    def from_nut_vars(
        cls,
        nut_vars: dict[str, str],
        received_at: float,
        on_battery_since: float | None = None,
    ) -> UpsSnapshot:
        """Build a snapshot from the name -> value pairs of upsd's LIST VAR."""
        return cls(
            received_at=received_at,
            status=frozenset(nut_vars.get("ups.status", "").split()),
            input_voltage=_float_or_none(nut_vars.get("input.voltage")),
            input_frequency=_float_or_none(nut_vars.get("input.frequency")),
            battery_voltage=_float_or_none(nut_vars.get("battery.voltage")),
            battery_charge=_float_or_none(nut_vars.get("battery.charge")),
            load=_float_or_none(nut_vars.get("ups.load")),
            on_battery_since=on_battery_since,
        )

    @property
    def on_battery(self) -> bool:
        return "OB" in self.status

    @property
    def low_battery(self) -> bool:
        return "LB" in self.status

    @property
    def replace_battery(self) -> bool:
        return "RB" in self.status

    @property
    def overloaded(self) -> bool:
        return "OVER" in self.status


def track_on_battery(
    previous_since: float | None, status: frozenset[str], now: float
) -> float | None:
    """Carry the 'on battery since' time from one reading to the next.

    Returns the time the current outage started, or None while on line power.
    If the daemon starts mid-outage, the outage is counted from the first
    reading that shows OB.
    """
    if "OB" not in status:
        return None
    return previous_since if previous_since is not None else now


# ---------------------------------------------------------------------------
# GPS (gpsd)
# ---------------------------------------------------------------------------

# gpsd TPV "status" values that count as differential or better
# (2 = DGPS, 3 = RTK fixed, 4 = RTK float).
DIFFERENTIAL_STATUSES = frozenset({2, 3, 4})


@dataclass(frozen=True, slots=True)
class Satellite:
    prn: int
    used: bool                  # gpsd SKY "used": in the receiver's fix
    signal: float | None        # gpsd SKY "ss": C/N0 in dB-Hz


@dataclass(frozen=True, slots=True)
class GpsSnapshot:
    """Merged view of gpsd's latest TPV (fix) and SKY (satellites) reports."""

    received_at: float
    mode: int                   # TPV mode: 0/1 = no fix, 2 = 2D, 3 = 3D
    status: int | None          # TPV status (see DIFFERENTIAL_STATUSES)
    satellites: tuple[Satellite, ...] = ()

    @property
    def differential(self) -> bool:
        return self.status in DIFFERENTIAL_STATUSES

    @property
    def used_count(self) -> int:
        return sum(1 for s in self.satellites if s.used)

    @property
    def visible_count(self) -> int:
        """All satellites the receiver reports in view, whether or not it hears them.

        Shown next to used_count, so a low used/visible ratio stands out.
        """
        return len(self.satellites)

    @property
    def heard_count(self) -> int:
        """Satellites with a non-zero signal (not shown on the panel; for the dashboard)."""
        return sum(1 for s in self.satellites if s.signal is not None and s.signal > 0)

    @property
    def average_signal(self) -> float | None:
        """Mean signal strength of the satellites used in the fix."""
        signals = [s.signal for s in self.satellites if s.used and s.signal is not None]
        return sum(signals) / len(signals) if signals else None


# ---------------------------------------------------------------------------
# chrony
# ---------------------------------------------------------------------------

LOCAL_REFERENCE_ID = "7F7F0101"     # chronyd's reference ID in local (orphan) mode


@dataclass(frozen=True, slots=True)
class ChronySnapshot:
    """One line of `chronyc -c tracking` output, parsed."""

    received_at: float
    reference_id: str           # hex, e.g. "50505300"
    reference_name: str         # refclock refid ("PPS") or server address
    stratum: int
    ref_time: float             # epoch seconds of the last measurement processed
    system_offset: float        # seconds
    last_offset: float          # seconds
    rms_offset: float           # seconds
    frequency_ppm: float
    residual_freq_ppm: float
    skew_ppm: float
    root_delay: float           # seconds
    root_dispersion: float      # seconds
    update_interval: float      # seconds
    leap_status: str            # "Normal", "Not synchronised", ...

    @classmethod
    def from_tracking_csv(cls, line: str, received_at: float) -> ChronySnapshot:
        """Parse one line of `chronyc -c tracking` (14 comma-separated fields)."""
        f = line.strip().split(",")
        if len(f) < 14:
            raise ValueError(f"expected 14 fields from chronyc tracking, got {len(f)}: {line!r}")
        return cls(
            received_at=received_at,
            reference_id=f[0].upper(),
            reference_name=f[1],
            stratum=int(f[2]),
            ref_time=float(f[3]),
            system_offset=float(f[4]),
            last_offset=float(f[5]),
            rms_offset=float(f[6]),
            frequency_ppm=float(f[7]),
            residual_freq_ppm=float(f[8]),
            skew_ppm=float(f[9]),
            root_delay=float(f[10]),
            root_dispersion=float(f[11]),
            update_interval=float(f[12]),
            leap_status=f[13],
        )

    @property
    def root_distance(self) -> float:
        """chrony's documented bound on clock error."""
        return abs(self.system_offset) + self.root_dispersion + self.root_delay / 2


class ChronyState(Enum):
    NORMAL = "normal"           # refclock (PPS) selected, fresh samples arriving
    HOLDOVER = "holdover"       # still on the refclock, but no fresh samples
    FALLBACK = "fallback"       # synchronised to an NTP server
    LOCAL = "local"             # local/orphan mode
    UNSYNCED = "unsynced"       # not synchronised


def chrony_state(
    snap: ChronySnapshot,
    now: float,
    refclocks: frozenset[str] = frozenset({"PPS"}),
    holdover_after: float = 64.0,
) -> ChronyState:
    """Classify chrony's current situation. Shared by the renderer and the Sync LED.

    ``refclocks`` lists the refids of local reference clocks (from chrony.conf).
    ``holdover_after`` is how old the last measurement may be (about 4 PPS polls)
    before the refclock counts as lost. It only applies to refclocks: NTP servers
    are polled far less often (up to 1024 s), so an old Ref time is normal there.
    """
    if snap.leap_status == "Not synchronised" or snap.reference_id == "00000000":
        return ChronyState.UNSYNCED
    if snap.reference_id == LOCAL_REFERENCE_ID:
        return ChronyState.LOCAL
    if snap.reference_name in refclocks:
        if now - snap.ref_time > holdover_after:
            return ChronyState.HOLDOVER
        return ChronyState.NORMAL
    return ChronyState.FALLBACK

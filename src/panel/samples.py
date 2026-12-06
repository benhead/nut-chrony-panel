"""Sample snapshots for previews and demos (not used by the real daemon).

Each function returns a list of (label, snapshot...) scenarios built around
``now``, so on-battery timers and chrony ages look realistic.
"""

from __future__ import annotations

from panel.model import ChronySnapshot, GpsSnapshot, Satellite, UpsSnapshot

_UPS_BASE = {
    "battery.charge": "100", "battery.voltage": "13.8", "input.frequency": "59.9",
    "input.voltage": "116.7", "ups.load": "63", "ups.status": "OL",
}


def ups_scenarios(now: float) -> list[tuple[str, UpsSnapshot]]:
    def ups(since=None, **overrides):
        return UpsSnapshot.from_nut_vars({**_UPS_BASE, **overrides}, now, since)

    return [
        ("UPS online", ups()),
        ("UPS boosting", ups(**{"ups.status": "OL BOOST", "input.voltage": "98.2"})),
        ("UPS on battery", ups(since=now - 754, **{"ups.status": "OB DISCHRG",
                                                   "battery.voltage": "12.9", "battery.charge": "87"})),
        ("UPS low battery", ups(since=now - 842, **{"ups.status": "OB LB",
                                                    "battery.voltage": "11.6", "battery.charge": "9"})),
        ("UPS stale", UpsSnapshot.from_nut_vars(_UPS_BASE, now - 120)),
    ]


def _sky(used: int, heard: int, unheard: int, signal: float) -> tuple[Satellite, ...]:
    return tuple(
        [Satellite(i, True, signal) for i in range(used)]
        + [Satellite(100 + i, False, 20.0) for i in range(heard)]
        + [Satellite(200 + i, False, 0.0) for i in range(unheard)]
    )


def _tracking(now, name="PPS", ref="50505300", stratum=1, age=8.0, rms=4.12e-7,
              disp=2e-5, leap="Normal") -> ChronySnapshot:
    fields = [ref, name, stratum, now - age, 1e-7, 4.67e-7, rms, -12.3, 0.001, 0.012,
              2e-7, disp, 16.0, leap]
    return ChronySnapshot.from_tracking_csv(",".join(map(str, fields)), now)


def gps_scenarios(now: float) -> list[tuple[str, GpsSnapshot | None, ChronySnapshot | None]]:
    good_sky = GpsSnapshot(now, 3, 2, _sky(10, 9, 5, 31.0))
    return [
        ("GPS + chrony normal", good_sky, _tracking(now)),
        ("PPS holdover", GpsSnapshot(now, 1, 0, _sky(0, 2, 20, 0.0)),
         _tracking(now, age=900, disp=3.8e-5)),
        ("NTP fallback", good_sky, _tracking(now, "185.214.143.237", "B9D68FED", 2, 900, 1.84e-3)),
        ("Unsynced", None, _tracking(now, "", "00000000", 0, leap="Not synchronised")),
    ]

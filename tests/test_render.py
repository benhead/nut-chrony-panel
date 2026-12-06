"""Tests for model parsing and all screen renderers.

Run from the project root with:  python -m pytest
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from panel.model import (
    ChronySnapshot,
    ChronyState,
    GpsSnapshot,
    Satellite,
    UpsSnapshot,
    chrony_state,
    track_on_battery,
)
from panel.render import fmt, render_clock, render_gps, render_ups
from panel.render.gps import chrony_line, gps_line

NOW = 1_764_850_000.0   # arbitrary fixed "current time" for the tests


def assert_lines(lines, expected):
    assert all(len(l) == 16 for l in lines), [repr(l) for l in lines]
    assert lines == tuple(fmt.line(e) for e in expected)


# ---------------------------------------------------------------------------
# fmt
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("seconds, text", [
    (4.12e-7, " 412ns"),
    (4.12e-8, "41.2ns"),
    (4.1e-10, "0.41ns"),
    (1.234e-6, "1.23µs"),
    (3.82e-5, "38.2µs"),
    (9.996e-7, "1.00µs"),       # rounds up into the next unit, not "1000ns"
    (1.84e-3, "1.84ms"),
    (0.25, " 250ms"),
    (2.5, " 2.50s"),
    (-4.12e-7, " 412ns"),       # magnitude only
])
def test_duration(seconds, text):
    assert fmt.duration(seconds) == text
    assert len(fmt.duration(seconds)) == 6


@pytest.mark.parametrize("seconds, text", [
    (0, "00:00"),
    (754, "12:34"),
    (99 * 60 + 59, "99:59"),
    (100 * 60, " 1h40"),
    (10 * 3600 + 5 * 60, "10h05"),
])
def test_elapsed(seconds, text):
    assert fmt.elapsed(seconds) == text


def test_number():
    assert fmt.number(116.7, 5, 1) == "116.7"
    assert fmt.number(98.2, 5, 1) == " 98.2"
    assert fmt.number(None, 4, 1) == "----"
    assert fmt.number(12345, 3) == "###"


# ---------------------------------------------------------------------------
# UPS
# ---------------------------------------------------------------------------

# Trimmed from the real `upsc` output of the SMART500RT1U.
NUT_VARS_ONLINE = {
    "battery.charge": "100",
    "battery.voltage": "13.8",
    "input.frequency": "59.9",
    "input.voltage": "116.7",
    "ups.load": "63",
    "ups.status": "OL",
}


def ups(overrides=None, received_at=NOW, since=None):
    nut_vars = {**NUT_VARS_ONLINE, **(overrides or {})}
    return UpsSnapshot.from_nut_vars(nut_vars, received_at, since)


def test_ups_online():
    assert_lines(render_ups(ups(), NOW), ["OL 116.7V 59.9Hz", "BAT 100% LD  63%"])


def test_ups_boost_and_trim():
    boost = ups({"ups.status": "OL BOOST", "input.voltage": "98.2"})
    assert render_ups(boost, NOW)[0] == "OL↑ 98.2V 59.9Hz"
    trim = ups({"ups.status": "OL TRIM", "input.voltage": "131.0"})
    assert render_ups(trim, NOW)[0] == "OL↓131.0V 59.9Hz"


def test_ups_on_battery():
    snap = ups({"ups.status": "OB DISCHRG", "battery.voltage": "12.9",
                "battery.charge": "87"}, since=NOW - 754)
    assert_lines(render_ups(snap, NOW), ["OB 12:34   12.9V", "BAT  87% LD  63%"])


def test_ups_low_battery():
    snap = ups({"ups.status": "OB LB", "battery.voltage": "11.6",
                "battery.charge": "9"}, since=NOW - 842)
    assert_lines(render_ups(snap, NOW), ["LB 14:02   11.6V", "BAT   9% LD  63%"])


def test_ups_on_battery_unknown_start():
    snap = ups({"ups.status": "OB"})
    assert render_ups(snap, NOW)[0] == "OB --:--   13.8V"


def test_ups_flags_replace_battery_and_overload():
    snap = ups({"ups.status": "OL RB OVER", "ups.load": "112"})
    assert render_ups(snap, NOW)[1] == "BAT!100% LD!112%"


def test_ups_missing_values():
    snap = UpsSnapshot.from_nut_vars({"ups.status": "OL"}, NOW)
    assert_lines(render_ups(snap, NOW), ["OL -----V ----Hz", "BAT ---% LD ---%"])


def test_ups_no_data_and_stale():
    assert_lines(render_ups(None, NOW), ["UPS NO DATA", "waiting for upsd"])
    line1, line2 = render_ups(ups(received_at=NOW - 60), NOW)
    assert line1 == fmt.line("UPS DATA STALE")
    assert line2.startswith("last ok ")


def test_track_on_battery():
    assert track_on_battery(None, frozenset({"OL"}), NOW) is None
    assert track_on_battery(None, frozenset({"OB"}), NOW) == NOW          # outage starts
    assert track_on_battery(NOW - 30, frozenset({"OB"}), NOW) == NOW - 30  # keeps counting
    assert track_on_battery(NOW - 30, frozenset({"OL"}), NOW) is None      # power back


# ---------------------------------------------------------------------------
# GPS
# ---------------------------------------------------------------------------

def gps(mode=3, status=2, used=10, heard=9, unheard=5, signal=30.0, received_at=NOW):
    """`used` in the fix, `heard` with signal but unused, `unheard` in view with no signal."""
    sats = (
        [Satellite(prn=i, used=True, signal=signal) for i in range(used)]
        + [Satellite(prn=100 + i, used=False, signal=20.0) for i in range(heard)]
        + [Satellite(prn=200 + i, used=False, signal=0.0) for i in range(unheard)]
    )
    return GpsSnapshot(received_at=received_at, mode=mode, status=status, satellites=tuple(sats))


def test_gps_3d_differential():
    assert gps_line(gps(), NOW) == "3D+D 10/24 30dB "


def test_gps_visible_counts_every_satellite_and_average_uses_used_only():
    snap = gps(used=9, heard=3, unheard=8, signal=36.4, status=1)
    assert snap.visible_count == 20       # all in view, including the 8 with no signal
    assert snap.heard_count == 12
    assert gps_line(snap, NOW) == "3D    9/20 36dB "


def test_gps_no_fix():
    assert gps_line(gps(mode=1, used=0, heard=4, unheard=0), NOW) == "NONE  0/4  --dB "


def test_gps_stale():
    assert gps_line(None, NOW) == fmt.line("GPS NO DATA")
    assert gps_line(gps(received_at=NOW - 30), NOW) == fmt.line("GPS NO DATA")


# ---------------------------------------------------------------------------
# chrony
# ---------------------------------------------------------------------------

def tracking(name="PPS", ref_id="50505300", stratum=1, age=8.0, rms=4.12e-7,
             delay=1e-9, dispersion=2.0e-5, offset=1.2e-7, leap="Normal",
             received_at=NOW):
    line = ",".join(str(x) for x in [
        ref_id, name, stratum, NOW - age, offset, 4.67e-7, rms,
        -12.345, 0.001, 0.012, delay, dispersion, 16.0, leap,
    ])
    return ChronySnapshot.from_tracking_csv(line, received_at)


def test_chrony_parse():
    snap = tracking()
    assert snap.reference_name == "PPS"
    assert snap.stratum == 1
    assert snap.rms_offset == pytest.approx(4.12e-7)
    with pytest.raises(ValueError):
        ChronySnapshot.from_tracking_csv("a,b,c", NOW)


# Real output from nutpi, 2026-12-04 (labeled version: "System time: 0.000000191
# seconds fast", "Frequency: 57.587 ppm fast", "Root dispersion: 0.000013004").
REAL_TRACKING = ("50505300,PPS,1,1796422207.937508542,-0.000000190,0.000000183,"
                 "0.000000689,57.587,0.001,0.021,0.000000001,0.000013051,16.0,Normal")
REAL_REF_TIME = 1796422207.937508542


def test_chrony_parse_real_output():
    snap = ChronySnapshot.from_tracking_csv(REAL_TRACKING, REAL_REF_TIME + 3)
    assert snap.reference_id == "50505300"
    assert snap.reference_name == "PPS"
    assert snap.stratum == 1
    assert snap.ref_time == pytest.approx(REAL_REF_TIME)
    assert snap.system_offset == pytest.approx(-1.90e-7)   # CSV sign is opposite to "fast"
    assert snap.rms_offset == pytest.approx(6.89e-7)
    assert snap.frequency_ppm == pytest.approx(57.587)
    assert snap.root_dispersion == pytest.approx(1.3051e-5)
    assert snap.update_interval == 16.0
    assert snap.leap_status == "Normal"
    # 1.90e-7 + 1.3051e-5 + 0.5e-9 = 13.2 µs
    assert snap.root_distance == pytest.approx(1.32415e-5)

    now = REAL_REF_TIME + 3
    assert chrony_state(snap, now) is ChronyState.NORMAL
    assert chrony_line(snap, now) == "PPS  S1  σ 689ns"
    # Same reading seen 10 minutes later (in real holdover, chronyc would also
    # report a larger root dispersion by then).
    later = REAL_REF_TIME + 600
    assert chrony_line(snap, later, stale_after=1e9) == "HOLD S1  ±13.2µs"


def test_chrony_normal():
    assert chrony_line(tracking(), NOW) == "PPS  S1  σ 412ns"


def test_chrony_holdover_shows_root_distance():
    snap = tracking(age=600, dispersion=3.8e-5, offset=1e-7, delay=2e-7)
    assert chrony_state(snap, NOW) is ChronyState.HOLDOVER
    # 1e-7 + 3.8e-5 + 1e-7 = 3.82e-5
    assert chrony_line(snap, NOW) == "HOLD S1  ±38.2µs"


def test_chrony_ntp_fallback_ignores_long_poll_age():
    snap = tracking(name="185.214.143.237", ref_id="B9D68FED", stratum=2,
                    age=900, rms=1.84e-3)
    assert chrony_state(snap, NOW) is ChronyState.FALLBACK
    assert chrony_line(snap, NOW) == "NTP  S2  σ1.84ms"


def test_chrony_unsynced():
    snap = tracking(name="", ref_id="00000000", stratum=0, leap="Not synchronised")
    assert chrony_line(snap, NOW) == "NONE S-   ------"


def test_chrony_local_mode_with_two_digit_stratum():
    snap = tracking(name="", ref_id="7F7F0101", stratum=10, rms=0.0)
    assert chrony_line(snap, NOW) == "LCL  S10 σ0.00ns"


def test_chrony_stale():
    assert chrony_line(None, NOW) == fmt.line("CHRONY NO DATA")
    assert chrony_line(tracking(received_at=NOW - 60), NOW) == fmt.line("CHRONY NO DATA")


def test_render_gps_combines_both_lines():
    assert_lines(render_gps(gps(), tracking(), NOW),
                 ["3D+D 10/24 30dB", "PPS  S1  σ 412ns"])


# ---------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------

EASTERN = ZoneInfo("America/New_York")
EVENING = datetime(2026, 12, 3, 23, 26, 7, tzinfo=EASTERN)


def test_clock_local():
    assert_lines(render_clock(EVENING, EASTERN), ["Thu 03 Dec 2026", "  23:26:07 EST"])


def test_clock_utc_is_already_tomorrow():
    assert_lines(render_clock(EVENING, timezone.utc), ["Fri 04 Dec 2026", "  04:26:07 UTC"])


def test_clock_daylight_time():
    summer = datetime(2026, 7, 4, 12, 0, 0, tzinfo=EASTERN)
    assert render_clock(summer, EASTERN)[1] == fmt.line("  12:00:00 EDT")


@pytest.mark.parametrize(
    "utc, shown",
    [
        ("2027-03-14 06:59:59", "  01:59:59 EST"),  # last second of standard time
        ("2027-03-14 07:00:00", "  03:00:00 EDT"),  # spring forward
        ("2027-11-07 05:59:59", "  01:59:59 EDT"),  # first pass through 1 a.m.
        ("2027-11-07 06:00:00", "  01:00:00 EST"),  # fall back: 1 a.m. again, now EST
    ],
)
def test_clock_dst_changeovers(utc, shown):
    now = datetime.fromisoformat(utc).replace(tzinfo=timezone.utc)
    assert render_clock(now, EASTERN)[1] == fmt.line(shown)


def test_clock_needs_aware_datetime():
    with pytest.raises(ValueError):
        render_clock(datetime(2026, 12, 3, 23, 26, 7), EASTERN)

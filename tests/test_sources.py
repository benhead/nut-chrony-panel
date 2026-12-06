"""Tests for config loading and the NUT, chrony and gpsd collectors.

Network collectors are tested against small fake servers on 127.0.0.1 that
speak the real protocols, using recorded data from the actual Pi where we
have it. Async tests just call asyncio.run() (no pytest plugin needed).
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from panel import config
from panel.config import ChronyConfig, GpsdConfig, NutConfig
from panel.model import ChronyState, chrony_state
from panel.sources.chrony import ChronyError, chrony_collector, read_tracking, run_command
from panel.sources.gpsd import GpsdTracker, gpsd_collector
from panel.sources.nut import NutError, nut_collector, parse_var_line, read_ups_vars
from panel.state import PanelState

ROOT = Path(__file__).resolve().parent.parent

# Recorded on the Pi (`upsc`, trimmed) and `chronyc -c tracking`.
UPSC = {
    "battery.charge": "100", "battery.voltage": "13.8", "battery.temperature": "29.9",
    "device.model": "SMART500RT1U", "input.frequency": "59.9", "input.voltage": "116.7",
    "ups.load": "63", "ups.status": "OL",
}
TRACKING = ("50505300,PPS,1,1796422207.937508542,-0.000000190,0.000000183,"
            "0.000000689,57.587,0.001,0.021,0.000000001,0.000013051,16.0,Normal\n")


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------

def test_shipped_config_file_matches_defaults():
    assert config.load(ROOT / "deploy" / "panel.toml") == config.Config()


def test_partial_config_overrides_only_what_it_sets():
    cfg = config.from_dict({"nut": {"ups": "tripplite"}, "display": {"ups": 0x24}})
    assert cfg.nut.ups == "tripplite"
    assert cfg.nut.port == 3493
    assert cfg.display.ups == 0x24
    assert cfg.display.clock == 0x26


def test_config_lists_become_tuples():
    cfg = config.from_dict({"chrony": {"refclocks": ["PPS", "PPS2"]}})
    assert cfg.chrony.refclocks == ("PPS", "PPS2")


@pytest.mark.parametrize("data, message", [
    ({"nutt": {}}, "unknown section"),
    ({"nut": {"upz": "x"}}, "unknown setting nut.upz"),
])
def test_config_typos_are_reported(data, message):
    with pytest.raises(ValueError, match=message):
        config.from_dict(data)


# ---------------------------------------------------------------------------
# NUT
# ---------------------------------------------------------------------------

def test_parse_var_line():
    assert parse_var_line('VAR ups ups.status "OL CHRG"') == ("ups.status", "OL CHRG")
    assert parse_var_line(r'VAR ups x "say \"hi\" \\ ok"') == ("x", 'say "hi" \\ ok')
    assert parse_var_line("BEGIN LIST VAR ups") is None


async def fake_upsd(variables, ups="ups", error=None):
    """Start a fake upsd; returns (server, port)."""
    async def handle(reader, writer):
        line = (await reader.readline()).decode().strip()
        if error:
            writer.write(f"ERR {error}\n".encode())
        elif line == f"LIST VAR {ups}":
            writer.write(f"BEGIN LIST VAR {ups}\n".encode())
            for k, v in variables.items():
                writer.write(f'VAR {ups} {k} "{v}"\n'.encode())
            writer.write(f"END LIST VAR {ups}\n".encode())
        else:
            writer.write(b"ERR UNKNOWN-UPS\n")
        await writer.drain()
        await reader.readline()                  # LOGOUT
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


def test_read_ups_vars_from_fake_upsd():
    async def go():
        server, port = await fake_upsd(UPSC)
        async with server:
            return await read_ups_vars("127.0.0.1", port, "ups")
    assert asyncio.run(go()) == UPSC


@pytest.mark.parametrize("error", ["DATA-STALE", "UNKNOWN-UPS"])
def test_read_ups_vars_raises_on_upsd_error(error):
    async def go():
        server, port = await fake_upsd(UPSC, error=error)
        async with server:
            await read_ups_vars("127.0.0.1", port, "ups")
    with pytest.raises(NutError, match=error):
        asyncio.run(go())


def test_nut_collector_tracks_outage_start():
    async def go():
        variables = dict(UPSC)
        server, port = await fake_upsd(variables)
        state = PanelState()
        cfg = NutConfig(port=port, ups="ups", interval=0.05)
        async with server:
            task = asyncio.create_task(nut_collector(cfg, state))
            await asyncio.sleep(0.15)
            assert state.ups and not state.ups.on_battery
            assert state.ups.on_battery_since is None
            variables["ups.status"] = "OB DISCHRG"
            await asyncio.sleep(0.15)
            first_since = state.ups.on_battery_since
            await asyncio.sleep(0.15)
            task.cancel()
        assert state.ups.on_battery
        assert first_since is not None
        assert state.ups.on_battery_since == first_since     # keeps counting from the start
    asyncio.run(go())


def test_nut_collector_survives_upsd_being_down():
    async def go():
        state = PanelState()
        cfg = NutConfig(port=1, interval=0.05)     # nothing listens on port 1
        task = asyncio.create_task(nut_collector(cfg, state))
        await asyncio.sleep(0.2)
        assert not task.done()                      # still running, still retrying
        task.cancel()
        assert state.ups is None
    asyncio.run(go())


# ---------------------------------------------------------------------------
# chrony
# ---------------------------------------------------------------------------

def test_read_tracking_with_recorded_output():
    async def runner(cmd, timeout):
        assert list(cmd) == ["chronyc", "-c", "-n", "tracking"]
        return TRACKING
    snap = asyncio.run(read_tracking(ChronyConfig(), runner))
    assert snap.reference_name == "PPS"
    assert snap.rms_offset == pytest.approx(6.89e-7)


def test_chrony_collector_keeps_going_when_chronyc_fails():
    calls = []

    async def runner(cmd, timeout):
        calls.append(cmd)
        if len(calls) == 1:
            raise ChronyError("chronyc: 506 Cannot talk to daemon")
        return TRACKING

    async def go():
        state = PanelState()
        task = asyncio.create_task(chrony_collector(ChronyConfig(interval=0.05), state, runner))
        await asyncio.sleep(0.2)
        task.cancel()
        return state

    state = asyncio.run(go())
    assert len(calls) >= 2
    assert state.chrony is not None and state.chrony.stratum == 1
    # The recorded sample is old, so classified against the real clock it's in holdover.
    assert chrony_state(state.chrony, state.chrony.ref_time + 600) is ChronyState.HOLDOVER


def test_run_command_real_subprocess():
    out = asyncio.run(run_command([sys.executable, "-c", "print('a,b')"]))
    assert out.strip() == "a,b"
    with pytest.raises(ChronyError, match="boom"):
        asyncio.run(run_command(
            [sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"]))


# ---------------------------------------------------------------------------
# gpsd
# ---------------------------------------------------------------------------

TPV = {"class": "TPV", "device": "/dev/ttyUSB0", "mode": 3, "status": 2, "time": "2026-12-06T16:44:10Z"}
SKY = {"class": "SKY", "satellites": [
    {"PRN": 5, "ss": 32.0, "used": True},
    {"PRN": 12, "ss": 28.0, "used": True},
    {"PRN": 20, "ss": 18.0, "used": False},
    {"PRN": 25, "ss": 0.0, "used": False},
    {"PRN": 133, "used": False},                 # no ss field at all
]}


def test_gpsd_tracker_merges_tpv_and_sky():
    t = GpsdTracker()
    assert t.handle({"class": "VERSION", "release": "3.25"}, 0) is None
    snap = t.handle(TPV, 1.0)
    assert (snap.mode, snap.status, snap.satellites) == (3, 2, ())
    snap = t.handle(SKY, 2.0)
    assert snap.mode == 3 and snap.differential
    assert (snap.used_count, snap.visible_count, snap.heard_count) == (2, 5, 3)
    assert snap.average_signal == pytest.approx(30.0)
    # A SKY report without a satellite list doesn't wipe the satellites.
    assert t.handle({"class": "SKY", "nSat": 5, "uSat": 2}, 3.0) is None
    assert t.handle({"class": "TPV", "mode": 1}, 4.0).satellites == snap.satellites


def test_gpsd_collector_with_fake_gpsd():
    async def go():
        got_watch = asyncio.Event()

        async def handle(reader, writer):
            line = await reader.readline()
            if line.startswith(b"?WATCH"):
                got_watch.set()
            for report in ({"class": "VERSION"}, TPV, SKY):
                writer.write(json.dumps(report).encode() + b"\n")
            await writer.drain()
            await asyncio.sleep(1)

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        state = PanelState()
        async with server:
            task = asyncio.create_task(gpsd_collector(GpsdConfig(port=port), state))
            await asyncio.sleep(0.2)
            task.cancel()
        assert got_watch.is_set()
        return state

    state = asyncio.run(go())
    assert state.gps is not None
    assert (state.gps.mode, state.gps.used_count, state.gps.visible_count) == (3, 2, 5)

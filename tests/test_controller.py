"""Tests for the controller and the app wiring, using console displays."""

import asyncio
import io
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from panel import app, samples
from panel.config import Config
from panel.controller import Controller
from panel.display.console import ConsoleDisplay
from panel.render import fmt
from panel.state import PanelState

EVENING = datetime(2026, 12, 3, 23, 26, 7, tzinfo=ZoneInfo("America/New_York")).timestamp()


class RecordingDisplay(ConsoleDisplay):
    """Console display that also records the order in which displays were drawn."""
    order: list = []

    def show(self, lines):
        RecordingDisplay.order.append(self.title)
        super().show(lines)


def make_controller(state=None):
    RecordingDisplay.order = []
    ups, clock, gps = (RecordingDisplay(t) for t in ("ups", "clock", "gps"))
    return Controller(Config(), state or PanelState(), ups, clock, gps), ups, clock, gps


def test_render_draws_clock_first_and_all_screens():
    state = PanelState()
    now = EVENING
    state.ups = samples.ups_scenarios(now)[0][1]
    _, state.gps, state.chrony = samples.gps_scenarios(now)[0]
    ctl, ups, clock, gps = make_controller(state)
    ctl.render(now)
    assert RecordingDisplay.order == ["clock", "ups", "gps"]
    assert clock.lines == [fmt.line("Thu 03 Dec 2026".center(16)), fmt.line("  23:26:07 EST")]
    assert ups.lines[0] == "OL 116.7V 59.9Hz"
    assert gps.lines[1] == "PPS  S1  σ 412ns"


def test_render_with_no_data_yet():
    ctl, ups, clock, gps = make_controller()
    ctl.render(EVENING)
    assert ups.lines == [fmt.line("UPS NO DATA"), fmt.line("waiting for upsd")]
    assert gps.lines == [fmt.line("GPS NO DATA"), fmt.line("CHRONY NO DATA")]


def test_toggle_zone_switches_to_utc_and_back():
    ctl, ups, clock, gps = make_controller()
    ctl.toggle_zone()
    ctl.render(EVENING)
    assert clock.lines[1] == fmt.line("  04:26:07 UTC")
    ctl.toggle_zone()
    ctl.render(EVENING)
    assert clock.lines[1] == fmt.line("  23:26:07 EST")


def test_app_runs_with_fake_data_and_leaves_stopped_message(monkeypatch):
    shown = {}

    def capture(cfg, state, console):
        ctl, closables = real_build(cfg, state, console)
        shown["ctl"] = ctl
        return ctl, closables

    real_build = app.build_controller
    monkeypatch.setattr(app, "build_controller", capture)
    monkeypatch.setattr("sys.stdout", io.StringIO())      # console panel output

    async def go():
        task = asyncio.create_task(app.run(Config(), fake=True, console=True))
        await asyncio.sleep(1.3)                            # at least one tick
        task.cancel()
        await task

    asyncio.run(go())
    ctl = shown["ctl"]
    for d in ctl.displays:
        assert d.lines == [fmt.line("panel"), fmt.line("stopped")]

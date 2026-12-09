"""Controller: decides what each display shows, and redraws every second.

Each tick (just after a whole second) it renders the clock first, so the
seconds digit changes as close to the second as possible, then the UPS and
GPS/chrony screens from whatever snapshots the collectors last published.
Re-rendering everything every second is cheap: the LCD driver only sends the
characters that changed, and it keeps time-dependent text (on-battery timer,
staleness, holdover) current without the collectors having to do anything.

Buttons: ``press_zone()`` (local <-> UTC; sticks until pressed again) and
``press_light()`` (all three backlights on/off). Both redraw at once rather
than waiting for the next tick. Backlights start on at every program start.
No backlight timeout or alarm overrides (deferred by design).
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone, tzinfo
from typing import Callable
from zoneinfo import ZoneInfo

from panel.config import Config
from panel.display.base import TextDisplay
from panel.render import render_clock, render_gps, render_ups
from panel.state import PanelState


class Controller:
    def __init__(
        self,
        cfg: Config,
        state: PanelState,
        ups_display: TextDisplay,
        clock_display: TextDisplay,
        gps_display: TextDisplay,
        after_draw: Callable[[], None] = lambda: None,
    ) -> None:
        self.cfg = cfg
        self.state = state
        self.ups_display = ups_display
        self.clock_display = clock_display
        self.gps_display = gps_display
        self.after_draw = after_draw            # e.g. redraw the console panel
        self.zones: list[tzinfo] = [ZoneInfo(cfg.clock.zone), timezone.utc]
        self.zone_index = 0
        self.backlight = True

    @property
    def displays(self) -> tuple[TextDisplay, ...]:
        return (self.ups_display, self.clock_display, self.gps_display)

    def toggle_zone(self) -> None:
        """Local ↔ UTC. Takes effect at the next render."""
        self.zone_index = (self.zone_index + 1) % len(self.zones)

    def set_backlight(self, on: bool) -> None:
        self.backlight = on
        for d in self.displays:
            d.set_backlight(on)
        self.after_draw()

    # -- button actions (called on the event loop) ---------------------------

    def press_zone(self) -> None:
        self.toggle_zone()
        self.render(time.time())          # show the new zone now, not at the next tick

    def press_light(self) -> None:
        self.set_backlight(not self.backlight)

    def render(self, now: float) -> None:
        """Draw all three screens for time ``now`` (epoch seconds). Clock first."""
        c = self.cfg
        self.clock_display.show(
            render_clock(datetime.fromtimestamp(now, timezone.utc), self.zones[self.zone_index])
        )
        self.ups_display.show(render_ups(self.state.ups, now, c.nut.stale_after))
        self.gps_display.show(render_gps(
            self.state.gps, self.state.chrony, now,
            refclocks=frozenset(c.chrony.refclocks),
            holdover_after=c.chrony.holdover_after,
            gps_stale_after=c.gpsd.stale_after,
            chrony_stale_after=c.chrony.stale_after,
        ))
        self.after_draw()

    def show_message(self, line1: str, line2: str = "") -> None:
        for d in self.displays:
            d.show((line1, line2))
        self.after_draw()

    async def run(self) -> None:
        """Redraw just after every whole second, forever."""
        while True:
            await asyncio.sleep(1.0 - (time.time() % 1.0) + 0.001)
            self.render(time.time())

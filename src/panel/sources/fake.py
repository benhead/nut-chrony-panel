"""Fake collector for development: cycles through the sample scenarios.

`python -m panel --fake --console` runs the whole program on a PC with this in
place of the real collectors. Every second it publishes fresh sample snapshots
(so they don't go stale), switching scenario every ``period`` seconds.
"""

from __future__ import annotations

import asyncio
import time

from panel import samples
from panel.state import PanelState


async def fake_collector(state: PanelState, period: float = 5.0) -> None:
    while True:
        now = time.time()
        step = int(now // period)
        ups_list = samples.ups_scenarios(now)
        state.ups = ups_list[step % len(ups_list)][1]
        gps_list = samples.gps_scenarios(now)
        _, state.gps, state.chrony = gps_list[step % len(gps_list)]
        await asyncio.sleep(1.0)

"""NUT collector: polls upsd over its plain-text network protocol (TCP 3493).

One exchange per poll:

    -> LIST VAR ups
    <- BEGIN LIST VAR ups
    <- VAR ups battery.charge "100"
    <- VAR ups ups.status "OL"
    <- ...
    <- END LIST VAR ups
    -> LOGOUT

No login is needed to read variables. A fresh connection per poll keeps things
simple and survives upsd restarts without any reconnect logic. If upsd reports
an error (e.g. "ERR DATA-STALE" when the driver has lost the UPS), the poll
fails, the snapshot stops updating, and the screen goes "UPS DATA STALE".
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time

from panel.config import NutConfig
from panel.model import UpsSnapshot, track_on_battery
from panel.sources import ProblemLog
from panel.state import PanelState

log = logging.getLogger(__name__)

_VAR_LINE = re.compile(r'^VAR (\S+) (\S+) "(.*)"$')


class NutError(Exception):
    """upsd answered with ERR ..."""


def parse_var_line(line: str) -> tuple[str, str] | None:
    """'VAR ups battery.charge "100"' -> ('battery.charge', '100'); None if not a VAR line."""
    m = _VAR_LINE.match(line)
    if not m:
        return None
    value = m.group(3).replace('\\"', '"').replace("\\\\", "\\")
    return m.group(2), value


async def read_ups_vars(host: str, port: int, ups: str, timeout: float = 5.0) -> dict[str, str]:
    """One LIST VAR exchange with upsd; returns all variables as strings."""
    async with asyncio.timeout(timeout):
        reader, writer = await asyncio.open_connection(host, port)
        try:
            writer.write(f"LIST VAR {ups}\n".encode())
            await writer.drain()
            result: dict[str, str] = {}
            while True:
                raw = await reader.readline()
                if not raw:
                    raise ConnectionError("upsd closed the connection")
                line = raw.decode("utf-8", errors="replace").strip()
                if line.startswith("ERR"):
                    raise NutError(f"upsd: {line}")
                if line.startswith("END LIST VAR"):
                    break
                parsed = parse_var_line(line)
                if parsed:
                    result[parsed[0]] = parsed[1]
            writer.write(b"LOGOUT\n")
            await writer.drain()
            return result
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


async def nut_collector(cfg: NutConfig, state: PanelState) -> None:
    problems = ProblemLog(log, f"NUT {cfg.ups}@{cfg.host}:{cfg.port}")
    on_battery_since: float | None = None
    while True:
        try:
            nut_vars = await read_ups_vars(cfg.host, cfg.port, cfg.ups)
            now = time.time()
            status = frozenset(nut_vars.get("ups.status", "").split())
            on_battery_since = track_on_battery(on_battery_since, status, now)
            state.ups = UpsSnapshot.from_nut_vars(nut_vars, now, on_battery_since)
            problems.ok()
        except (OSError, TimeoutError, NutError) as e:
            problems.failed(e)
        await asyncio.sleep(cfg.interval)

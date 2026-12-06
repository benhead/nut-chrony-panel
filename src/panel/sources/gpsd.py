"""gpsd collector: subscribes to gpsd's JSON stream (TCP 2947).

After connecting we send ?WATCH={"enable":true,"json":true}; gpsd then streams
one JSON object per line. We use two classes of report:

    TPV  (time-position-velocity, about once a second): fix mode and status
    SKY  (satellites, every few seconds): per-satellite PRN, used flag, signal

Each report updates its half and publishes a merged GpsSnapshot. Other report
classes (VERSION, DEVICES, WATCH, ...) are ignored. If gpsd goes quiet for
longer than stale_after, or the connection drops, we reconnect after a pause.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time

from panel.config import GpsdConfig
from panel.model import GpsSnapshot, Satellite
from panel.sources import ProblemLog
from panel.state import PanelState

log = logging.getLogger(__name__)

WATCH = b'?WATCH={"enable":true,"json":true}\n'
RECONNECT_DELAY = 5.0


class GpsdTracker:
    """Merges TPV and SKY reports into snapshots. Pure logic, no I/O (easy to test)."""

    def __init__(self) -> None:
        self.mode = 0
        self.status: int | None = None
        self.satellites: tuple[Satellite, ...] = ()
        self.seen_report = False

    def handle(self, report: dict, now: float) -> GpsSnapshot | None:
        """Update from one decoded report; returns a new snapshot, or None if irrelevant."""
        cls = report.get("class")
        if cls == "TPV":
            self.mode = int(report.get("mode", 0) or 0)
            self.status = report.get("status")          # absent = plain GPS fix (or none)
        elif cls == "SKY":
            sats = report.get("satellites")
            if sats is None:
                return None                             # some SKY reports carry only counts
            self.satellites = tuple(
                Satellite(
                    prn=int(s.get("PRN", 0) or 0),
                    used=bool(s.get("used", False)),
                    signal=float(s["ss"]) if s.get("ss") is not None else None,
                )
                for s in sats
            )
        else:
            return None
        self.seen_report = True
        return GpsSnapshot(now, self.mode, self.status, self.satellites)


async def gpsd_collector(cfg: GpsdConfig, state: PanelState) -> None:
    problems = ProblemLog(log, f"gpsd {cfg.host}:{cfg.port}")
    while True:
        writer = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(cfg.host, cfg.port), 5.0
            )
            writer.write(WATCH)
            await writer.drain()
            tracker = GpsdTracker()
            while True:
                raw = await asyncio.wait_for(reader.readline(), cfg.stale_after)
                if not raw:
                    raise ConnectionError("gpsd closed the connection")
                try:
                    report = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                snapshot = tracker.handle(report, time.time())
                if snapshot is not None:
                    state.gps = snapshot
                    problems.ok()
        except (OSError, TimeoutError) as e:
            problems.failed(e if str(e) else TimeoutError("no data from gpsd"))
        finally:
            if writer is not None:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
        await asyncio.sleep(RECONNECT_DELAY)

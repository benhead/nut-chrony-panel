"""The latest snapshot from each source, shared by the collectors and the controller.

Everything runs on one asyncio thread, so plain attribute assignment is safe:
a collector replaces a snapshot, the controller reads whatever is current at
its next redraw. Snapshots are immutable, so a reader never sees a half-update.
"""

from __future__ import annotations

from dataclasses import dataclass

from panel.model import ChronySnapshot, GpsSnapshot, UpsSnapshot


@dataclass
class PanelState:
    ups: UpsSnapshot | None = None
    gps: GpsSnapshot | None = None
    chrony: ChronySnapshot | None = None

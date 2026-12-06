"""Collectors: async tasks that keep PanelState up to date from NUT, chrony and gpsd.

Collectors never crash on a source being down: they log the problem (once,
not on every retry), keep retrying, and simply stop updating their snapshot.
The renderers then show "NO DATA"/"STALE" once the snapshot's age passes the
configured stale_after.
"""

from __future__ import annotations

import logging


class ProblemLog:
    """Logs a source's failure once when it starts and once when it clears."""

    def __init__(self, logger: logging.Logger, name: str) -> None:
        self.logger = logger
        self.name = name
        self.failing = False

    def failed(self, error: BaseException) -> None:
        if not self.failing:
            self.logger.warning("%s: %s (will keep retrying)", self.name, error or type(error).__name__)
            self.failing = True

    def ok(self) -> None:
        if self.failing:
            self.logger.info("%s: recovered", self.name)
            self.failing = False

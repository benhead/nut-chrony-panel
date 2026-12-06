"""The interface every text display implements.

A ``typing.Protocol`` is Python's structural interface: any class with these
methods and attributes counts as a TextDisplay, without declaring it (like a
Java interface that's satisfied implicitly, Go-style). The controller only ever
talks to this interface, so the console display and the real LCD driver are
interchangeable.
"""

from __future__ import annotations

from typing import Protocol, Sequence


class TextDisplay(Protocol):
    rows: int
    cols: int

    def show(self, lines: Sequence[str]) -> None:
        """Make the display show these lines (padded/cut to fit).

        Implementations should only send what changed, and must never raise
        for a transient hardware error: log it and recover on a later call.
        """
        ...

    def set_backlight(self, on: bool) -> None:
        ...

    def reinit(self) -> None:
        """Re-initialize the hardware and force a full redraw on the next show()."""
        ...

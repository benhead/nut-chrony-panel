"""Terminal stand-ins for the LCDs, for development on a PC.

ConsoleDisplay implements TextDisplay and just remembers its lines.
ConsolePanel draws several of them side by side, redrawing in place, so the
terminal looks like the front panel:

    UPS 0x27            Clock 0x26          GPS 0x25
    +----------------+  +----------------+  +----------------+
    |OL 116.7V 59.9Hz|  |Sat 05 Dec 2026 |  |3D+D 10/24 30dB |
    |BAT 100% LD  63%|  |  20:27:14 EST  |  |PPS  S1  σ 412ns|
    +----------------+  +----------------+  +----------------+

Uses ANSI escape codes to redraw in place; Windows Terminal, modern consoles
and Linux terminals all understand them.
"""

from __future__ import annotations

import sys
from typing import Sequence, TextIO


class ConsoleDisplay:
    def __init__(self, title: str = "", rows: int = 2, cols: int = 16) -> None:
        self.title = title
        self.rows = rows
        self.cols = cols
        self.backlight = True
        self.lines = [" " * cols] * rows

    def show(self, lines: Sequence[str]) -> None:
        padded = [str(l)[: self.cols].ljust(self.cols) for l in lines[: self.rows]]
        padded += [" " * self.cols] * (self.rows - len(padded))
        self.lines = padded

    def set_backlight(self, on: bool) -> None:
        self.backlight = on

    def reinit(self) -> None:
        pass


class ConsolePanel:
    """Draws a row of ConsoleDisplays, overwriting the previous drawing."""

    def __init__(self, displays: Sequence[ConsoleDisplay], out: TextIO | None = None) -> None:
        self.displays = list(displays)
        self.out = out or sys.stdout
        self._drawn_height = 0

    def draw(self) -> None:
        gap = "  "
        blocks = [self._block(d) for d in self.displays]
        text_lines = [gap.join(parts) for parts in zip(*blocks)]
        if self._drawn_height:
            # Move the cursor back up over the previous drawing.
            self.out.write(f"\x1b[{self._drawn_height}F")
        for line in text_lines:
            self.out.write(line + "\x1b[K\n")     # \x1b[K clears to end of line
        self.out.flush()
        self._drawn_height = len(text_lines)

    @staticmethod
    def _block(d: ConsoleDisplay) -> list[str]:
        width = d.cols + 2
        border = "+" + "-" * d.cols + "+"
        title = (d.title + ("" if d.backlight else " (dark)"))[:width].ljust(width)
        return [title, border, *(f"|{l}|" for l in d.lines), border]

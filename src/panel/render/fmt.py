"""Fixed-width formatting helpers for 16x2 character displays.

Renderers build lines out of these so that every field has a fixed width and
the layout never shifts as values change.

Special characters: renderers use ordinary Unicode for symbols ('°', 'µ', 'σ',
'±', '↑', '↓'). The LCD driver maps each one either to the HD44780 character
ROM (°, µ, σ) or to one of the eight custom-character slots (±, ↑, ↓). This
keeps renderers independent of the display, and lets the console "LCD" print
them as they are.
"""

from __future__ import annotations

WIDTH = 16

DEGREE = "°"       # °  (ROM 0xDF)
MICRO = "µ"        # µ  (ROM 0xE4; MICRO SIGN, not Greek mu)
SIGMA = "σ"        # σ  (ROM 0xE5)
PLUS_MINUS = "±"   # ±  (custom character)
ARROW_UP = "↑"     # ↑  (custom character)
ARROW_DOWN = "↓"   # ↓  (custom character)


def line(text: str) -> str:
    """Pad or cut text to exactly one display line."""
    return text[:WIDTH].ljust(WIDTH)


def number(value: float | None, width: int, decimals: int = 0) -> str:
    """Right-justified number in a fixed-width field; dashes if missing or too wide."""
    if value is None:
        return "-" * width
    text = f"{value:.{decimals}f}"
    if len(text) > width:
        return "#" * width      # overflow marker; should never happen with sane data
    return text.rjust(width)


_UNITS = (("ns", 1e-9), (MICRO + "s", 1e-6), ("ms", 1e-3), ("s", 1.0))


def duration(seconds: float, width: int = 6) -> str:
    """Time interval auto-scaled to ns/µs/ms/s with 3 significant figures.

    Examples: 4.12e-7 -> ' 412ns', 1.234e-6 -> '1.23µs', 0.0384 -> '38.4ms'.
    Sign is dropped: callers pass magnitudes (RMS offset, root distance).
    """
    seconds = abs(seconds)
    for i, (suffix, scale) in enumerate(_UNITS):
        value = seconds / scale
        text = _three_sig_figs(value)
        if text is not None or i == len(_UNITS) - 1:
            return (text or ">999").rjust(width - len(suffix)) + suffix
    raise AssertionError("unreachable")


def _three_sig_figs(value: float) -> str | None:
    """Format with 3 significant figures, or None if it rounds to 1000 or more."""
    for limit, decimals in ((10, 2), (100, 1), (1000, 0)):
        text = f"{value:.{decimals}f}"
        if float(text) < limit:
            return text
    return None


def elapsed(seconds: float) -> str:
    """Elapsed time in exactly 5 characters: 'mm:ss' below 100 minutes, then ' 1h45'."""
    seconds = max(0, int(seconds))
    minutes, secs = divmod(seconds, 60)
    if minutes < 100:
        return f"{minutes:02d}:{secs:02d}"
    hours, minutes = divmod(minutes, 60)
    if hours > 99:
        return ">99h "
    return f"{hours}h{minutes:02d}".rjust(5)

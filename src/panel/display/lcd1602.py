"""Driver for HD44780 16x2 LCDs behind a PCF8574 I2C expander.

How the hardware is driven
--------------------------
The PCF8574 is an 8-bit I2C port expander: every byte written to it sets its
8 output pins. On these modules the pins are wired to the LCD like this
(the common "backpack" wiring; configurable via PinMap if a module differs):

    P0 = RS (0 = command, 1 = character data)
    P1 = RW (always 0: write only)
    P2 = E  (enable: the LCD latches data on its falling edge)
    P3 = backlight
    P4..P7 = LCD data lines D4..D7

The LCD runs in 4-bit mode, so each LCD byte is sent as two half-bytes
("nibbles"). Each nibble takes three expander writes: set data with E low,
raise E, lower E. That's 6 I2C bytes per LCD byte.

Batching: the PCF8574 applies every byte it receives, including consecutive
bytes inside one I2C transaction, so a whole screen update is sent as ONE
I2C write (address once, then all the bytes). At 100 kHz each byte takes
~90 µs on the wire, which is longer than any timing the LCD needs between
bytes, so the bus speed itself paces the LCD. Result: ~0.55 ms per character,
a full 16x2 redraw in ~18 ms. ``batch=False`` on SMBusI2C falls back to one
transaction per byte (slower, like typical Arduino libraries), just in case.

Only changed cells are written
------------------------------
The driver keeps a shadow copy of what it last wrote. show() compares the new
lines cell by cell, and for each run of changed cells sends one "move cursor"
command followed by the run's characters (the LCD's cursor advances by itself).
Runs separated by a single unchanged cell are merged, since rewriting one cell
costs the same as another cursor move. The LCD's clear command is only used
during initialization: it visibly blanks the screen and takes ~1.5 ms.

Recovery
--------
If the LCD's 5 V dips (loose connector, brownout) it loses its configuration
and custom characters while the Pi keeps running. So the driver re-initializes
and redraws everything:

- **Full** initialization (display off, clear, ...) at startup and after any
  I2C error. The screen blanks briefly.
- **Soft** re-initialization every ``reinit_interval`` seconds, as a safety net
  for a silent reset. It resends the mode setup, the custom characters and
  "display on", then rewrites every cell, but skips "display off" and "clear",
  so a healthy LCD shows no visible blink. It still fully repairs an LCD that
  did reset, because the mode setup works from any starting state.

Characters
----------
show() takes ordinary Unicode strings. encode() maps them to LCD codes:
plain ASCII as-is; °, µ, σ and a few others to the A00 character ROM; ±, ↑, ↓
to custom characters loaded into the LCD's CGRAM at every initialization.
Anything else becomes '?'.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable, Protocol, Sequence

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Character mapping
# ---------------------------------------------------------------------------

# Custom characters: (Unicode char, 8 rows of 5 pixels; bit 4 = leftmost pixel).
# The slot number is the position in this list; at most 8 entries.
CUSTOM_CHARS: list[tuple[str, tuple[int, ...]]] = [
    ("±", (0x04, 0x04, 0x1F, 0x04, 0x04, 0x00, 0x1F, 0x00)),   # ±  slot 0
    ("↑", (0x04, 0x0E, 0x15, 0x04, 0x04, 0x04, 0x04, 0x00)),   # ↑  slot 1
    ("↓", (0x04, 0x04, 0x04, 0x04, 0x15, 0x0E, 0x04, 0x00)),   # ↓  slot 2
]

# Non-ASCII characters available in the HD44780 A00 ROM (confirmed on these modules
# for °, µ, σ; the rest from the same ROM table).
ROM_CHARS: dict[str, int] = {
    "°": 0xDF,   # °
    "µ": 0xE4,   # µ  (MICRO SIGN)
    "μ": 0xE4,   # μ  (Greek mu, same glyph)
    "σ": 0xE5,   # σ
    "·": 0xA5,   # ·
    "→": 0x7E,   # →
    "←": 0x7F,   # ←
    "¥": 0x5C,   # ¥
    "Ω": 0xF4,   # Ω
    "Σ": 0xF6,   # Σ
    "π": 0xF7,   # π
    "█": 0xFF,   # █ full block
}

_CUSTOM_SLOTS: dict[str, int] = {ch: slot for slot, (ch, _) in enumerate(CUSTOM_CHARS)}
_UNSUPPORTED_ASCII = {"\\", "~"}   # A00 ROM has ¥ and → at these codes
_FALLBACK = ord("?")


def encode(text: str) -> bytes:
    """Map a Unicode string to LCD character codes, one byte per character."""
    out = bytearray()
    for ch in text:
        if ch in _CUSTOM_SLOTS:
            out.append(_CUSTOM_SLOTS[ch])
        elif ch in ROM_CHARS:
            out.append(ROM_CHARS[ch])
        elif " " <= ch <= "}" and ch not in _UNSUPPORTED_ASCII:
            out.append(ord(ch))
        else:
            out.append(_FALLBACK)
    return bytes(out)


# ---------------------------------------------------------------------------
# I2C bus
# ---------------------------------------------------------------------------

class I2CBus(Protocol):
    def write(self, address: int, data: bytes) -> None: ...


class SMBusI2C:
    """Real I2C bus on the Pi via smbus2 (imported here so PCs don't need it)."""

    def __init__(self, bus_number: int = 1, batch: bool = True) -> None:
        from smbus2 import SMBus, i2c_msg   # pip install smbus2

        self._bus = SMBus(bus_number)
        self._i2c_msg = i2c_msg
        self.batch = batch

    def write(self, address: int, data: bytes) -> None:
        if self.batch:
            # One I2C transaction: start, address, all bytes, stop.
            self._bus.i2c_rdwr(self._i2c_msg.write(address, data))
        else:
            for b in data:
                self._bus.write_byte(address, b)

    def close(self) -> None:
        self._bus.close()


# ---------------------------------------------------------------------------
# LCD driver
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PinMap:
    """Bit masks of the PCF8574 pins wired to the LCD (defaults: common wiring)."""
    rs: int = 0x01
    rw: int = 0x02
    e: int = 0x04
    backlight: int = 0x08
    data_shift: int = 4       # D4..D7 on P4..P7


# HD44780 commands
_CLEAR = 0x01
_ENTRY_MODE = 0x06            # cursor moves right, no display shift
_DISPLAY_OFF = 0x08
_DISPLAY_ON = 0x0C            # display on, cursor off, blink off
_FUNCTION_SET = 0x28          # 4-bit, 2 lines, 5x8 font
_SET_CGRAM = 0x40
_SET_DDRAM = 0x80
_ROW_OFFSETS = (0x00, 0x40)


class Lcd1602:
    def __init__(
        self,
        bus: I2CBus,
        address: int,
        *,
        rows: int = 2,
        cols: int = 16,
        pins: PinMap = PinMap(),
        reinit_interval: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if rows > len(_ROW_OFFSETS):
            raise ValueError("only 1- and 2-row displays are supported")
        self.bus = bus
        self.address = address
        self.rows = rows
        self.cols = cols
        self.pins = pins
        self.reinit_interval = reinit_interval
        self._clock = clock          # injectable so tests don't wait in real time
        self._sleep = sleep
        self._backlight = True
        self._shadow: list[bytes | None] = [None] * rows   # None = unknown, redraw fully
        self._needs_init = True
        self._last_init = 0.0

    # -- public interface (TextDisplay) ------------------------------------

    def show(self, lines: Sequence[str]) -> None:
        try:
            if self._needs_init:
                self._initialize(full=True)
            elif self._clock() - self._last_init > self.reinit_interval:
                self._initialize(full=False)
            payload = self._update_payload(lines)
            if payload:
                self.bus.write(self.address, payload)
        except OSError as e:
            # Typical causes: display unplugged, loose cable, bus glitch.
            log.warning("LCD 0x%02x write failed (%s); will re-initialize", self.address, e)
            self._needs_init = True
            self._shadow = [None] * self.rows
            return
        self._commit(lines)

    def set_backlight(self, on: bool) -> None:
        self._backlight = on
        try:
            self.bus.write(self.address, bytes([self._bl()]))
        except OSError as e:
            log.warning("LCD 0x%02x backlight write failed (%s)", self.address, e)
            self._needs_init = True

    def reinit(self) -> None:
        self._needs_init = True
        self._shadow = [None] * self.rows

    # -- screen updates ----------------------------------------------------

    def _encoded(self, lines: Sequence[str]) -> list[bytes]:
        rows = [str(l)[: self.cols].ljust(self.cols) for l in lines[: self.rows]]
        rows += [" " * self.cols] * (self.rows - len(rows))
        return [encode(r) for r in rows]

    def _update_payload(self, lines: Sequence[str]) -> bytes:
        """All the expander bytes needed to turn the shadow copy into ``lines``."""
        out = bytearray()
        for row, new in enumerate(self._encoded(lines)):
            for start, end in changed_runs(self._shadow[row], new):
                out += self._byte(_SET_DDRAM | (_ROW_OFFSETS[row] + start), rs=False)
                for code in new[start:end]:
                    out += self._byte(code, rs=True)
        return bytes(out)

    def _commit(self, lines: Sequence[str]) -> None:
        """Record what the LCD now shows (only after the write succeeded)."""
        self._shadow = list(self._encoded(lines))

    # -- initialization ----------------------------------------------------

    def _initialize(self, full: bool = True) -> None:
        """HD44780 4-bit initialization from an unknown state.

        ``full=False`` is the soft version (see Recovery above): no power-up
        wait, no "display off", no "clear", so a working LCD doesn't blink.
        """
        self._shadow = [None] * self.rows
        w = lambda data: self.bus.write(self.address, data)

        if full:
            w(bytes([self._bl()]))      # all lines low except backlight
            self._sleep(0.05)           # >40 ms after power-up
        # Three times "8-bit mode" (works whatever state the LCD was in), then 4-bit.
        # These are mode-setting commands only: they don't change what's displayed.
        for delay in (0.0045, 0.0002, 0.0002):
            w(self._nibble(0x3, rs=False))
            self._sleep(delay)
        w(self._nibble(0x2, rs=False))
        self._sleep(0.0002)

        if full:
            w(self._byte(_FUNCTION_SET, rs=False) + self._byte(_DISPLAY_OFF, rs=False))
            w(self._byte(_CLEAR, rs=False))
            self._sleep(0.002)          # clear takes ~1.5 ms
            setup = b""
        else:
            setup = self._byte(_FUNCTION_SET, rs=False)
        w(setup + self._byte(_ENTRY_MODE, rs=False) + self._cgram_payload()
          + self._byte(_DISPLAY_ON, rs=False))

        self._needs_init = False
        self._last_init = self._clock()
        if full:
            log.info("LCD 0x%02x initialized", self.address)
        else:
            log.debug("LCD 0x%02x refreshed (soft re-init)", self.address)

    def _cgram_payload(self) -> bytes:
        """Load all custom characters (CGRAM is lost whenever the LCD loses power)."""
        out = bytearray(self._byte(_SET_CGRAM, rs=False))
        for _, rows in CUSTOM_CHARS:
            for pattern in rows:
                out += self._byte(pattern, rs=True)
        return bytes(out)

    # -- byte encoding -----------------------------------------------------

    def _bl(self) -> int:
        return self.pins.backlight if self._backlight else 0

    def _nibble(self, nibble: int, rs: bool) -> bytes:
        """One 4-bit transfer: data with E low, E high, E low (LCD latches on the fall)."""
        p = self.pins
        base = ((nibble & 0x0F) << p.data_shift) | (p.rs if rs else 0) | self._bl()
        return bytes((base, base | p.e, base))

    def _byte(self, value: int, rs: bool) -> bytes:
        return self._nibble(value >> 4, rs) + self._nibble(value, rs)


def changed_runs(old: bytes | None, new: bytes, merge_gap: int = 1) -> list[tuple[int, int]]:
    """Half-open [start, end) ranges of cells to rewrite.

    Runs separated by ``merge_gap`` or fewer unchanged cells are merged, since
    re-sending an unchanged cell costs the same as a cursor move.
    """
    if old is None or len(old) != len(new):
        return [(0, len(new))]
    runs: list[tuple[int, int]] = []
    start = last = None
    for i, (o, n) in enumerate(zip(old, new)):
        if o == n:
            continue
        if start is None:
            start = i
        elif i - last - 1 > merge_gap:
            runs.append((start, last + 1))
            start = i
        last = i
    if start is not None:
        runs.append((start, last + 1))
    return runs

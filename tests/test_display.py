"""Tests for the display layer, using a fake I2C bus and a small HD44780 emulator.

The emulator decodes the exact expander bytes the driver sends (E falling
edges, 4-bit nibble pairs, RS, commands) and keeps its own screen and CGRAM,
so these tests check what a real LCD would end up showing, not just which
methods were called.
"""

import io

import pytest

from panel.display.console import ConsoleDisplay, ConsolePanel
from panel.display.lcd1602 import (
    CUSTOM_CHARS,
    Lcd1602,
    PinMap,
    changed_runs,
    encode,
)

PINS = PinMap()


class FakeLcd:
    """Decodes PCF8574 output bytes the way an HD44780 would."""

    def __init__(self):
        self.power_cycle()
        self.ops = []            # (rs, value) for every LCD byte executed

    def power_cycle(self):
        self.eight_bit = True
        self.pending = None
        self.prev_e = False
        self.ddram = bytearray(b"#" * 0x80)     # garbage until cleared
        self.cgram = bytearray(64)
        self.addr = 0
        self.target = "dd"
        self.backlight_bits = []

    def feed(self, data: bytes):
        for b in data:
            self.backlight_bits.append(bool(b & PINS.backlight))
            e = bool(b & PINS.e)
            if self.prev_e and not e:              # falling edge latches
                self._nibble(bool(b & PINS.rs), (b >> PINS.data_shift) & 0x0F)
            self.prev_e = e

    def _nibble(self, rs, nib):
        if self.eight_bit:
            self._execute(rs, nib << 4)            # D0-D3 not wired: read as 0
        elif self.pending is None:
            self.pending = nib
        else:
            value, self.pending = (self.pending << 4) | nib, None
            self._execute(rs, value)

    def _execute(self, rs, value):
        self.ops.append((rs, value))
        if rs:
            if self.target == "cg":
                self.cgram[self.addr & 0x3F] = value
            else:
                self.ddram[self.addr & 0x7F] = value
            self.addr += 1
        elif value & 0x80:
            self.target, self.addr = "dd", value & 0x7F
        elif value & 0x40:
            self.target, self.addr = "cg", value & 0x3F
        elif value & 0x20:
            self.eight_bit = bool(value & 0x10)
        elif value == 0x01:
            self.ddram[:] = b" " * 0x80
            self.target, self.addr = "dd", 0

    def screen(self, cols=16):
        return [bytes(self.ddram[0x00:cols]), bytes(self.ddram[0x40:0x40 + cols])]

    def data_ops(self):
        return [v for rs, v in self.ops if rs]

    def command_ops(self):
        return [v for rs, v in self.ops if not rs]


class FakeBus:
    def __init__(self, lcd: FakeLcd):
        self.lcd = lcd
        self.writes = []
        self.fail_next = 0

    def write(self, address, data):
        if self.fail_next:
            self.fail_next -= 1
            raise OSError(121, "Remote I/O error")
        self.writes.append((address, bytes(data)))
        self.lcd.feed(data)


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(reinit_interval=300.0):
    lcd = FakeLcd()
    bus = FakeBus(lcd)
    clock = FakeClock()
    drv = Lcd1602(bus, 0x27, reinit_interval=reinit_interval, clock=clock, sleep=lambda s: None)
    return drv, bus, lcd, clock


LINES = ("OL 116.7V 59.9Hz", "BAT 100% LD  63%")


# ---------------------------------------------------------------------------
# encode / changed_runs
# ---------------------------------------------------------------------------

def test_encode_rom_custom_and_fallback():
    assert encode("29.9°C") == b"29.9\xdfC"
    assert encode("σ µs") == b"\xe5 \xe4s"
    assert encode("±↑↓") == bytes([0, 1, 2])          # custom character slots
    assert encode("a\\b~c€") == b"a?b?c?"            # not in the A00 ROM


@pytest.mark.parametrize("old, new, runs", [
    (None, b"abcd", [(0, 4)]),
    (b"abcd", b"abcd", []),
    (b"abcd", b"abXd", [(2, 3)]),
    (b"abcdef", b"XbXdef", [(0, 3)]),          # one unchanged cell between: merged
    (b"abcdef", b"XbcXef", [(0, 1), (3, 4)]),  # two between: separate runs
    (b"abcd", b"XXXX", [(0, 4)]),
])
def test_changed_runs(old, new, runs):
    assert changed_runs(old, new) == runs


# ---------------------------------------------------------------------------
# Lcd1602
# ---------------------------------------------------------------------------

def test_first_show_initializes_and_draws_everything():
    drv, bus, lcd, _ = make()
    drv.show(LINES)
    assert lcd.screen() == [l.encode() for l in LINES]
    assert not lcd.eight_bit                       # switched to 4-bit mode
    for slot, (_, pattern) in enumerate(CUSTOM_CHARS):
        assert bytes(lcd.cgram[slot * 8: slot * 8 + 8]) == bytes(pattern)
    assert 0x0C in lcd.command_ops()               # display on, cursor off


def test_unchanged_show_writes_nothing():
    drv, bus, lcd, _ = make()
    drv.show(LINES)
    count = len(bus.writes)
    drv.show(LINES)
    assert len(bus.writes) == count


def test_single_changed_cell_is_one_cursor_move_and_one_character():
    drv, bus, lcd, _ = make()
    drv.show(("  23:26:07 EST", ""))
    lcd.ops.clear()
    drv.show(("  23:26:08 EST", ""))
    assert lcd.command_ops() == [0x80 | 9]         # row 0, column 9
    assert lcd.data_ops() == [ord("8")]
    assert len(bus.writes[-1][1]) == 12            # 6 bytes per LCD byte, one I2C write


def test_nearby_changes_merge_distant_changes_dont():
    drv, bus, lcd, _ = make()
    drv.show(("abcdefghijklmnop", "abcdefghijklmnop"))
    lcd.ops.clear()
    drv.show(("XbXdefghijklmnop", "abcdefghijklmnoX"))
    # row 0: columns 0-2 merged into one run; row 1: column 15 on its own
    assert lcd.command_ops() == [0x80 | 0, 0x80 | 0x40 | 15]
    assert lcd.data_ops() == [ord("X"), ord("b"), ord("X"), ord("X")]
    assert lcd.screen() == [b"XbXdefghijklmnop", b"abcdefghijklmnoX"]


def test_whole_update_is_a_single_i2c_write():
    drv, bus, lcd, _ = make()
    drv.show(LINES)
    count = len(bus.writes)
    drv.show(("OB 12:34   12.9V", "BAT  87% LD  63%"))
    assert len(bus.writes) == count + 1


def test_special_characters_reach_the_lcd():
    drv, bus, lcd, _ = make()
    drv.show(("HOLD S1  ±38.2µs", "OL↑ 98.2V 59.9Hz"))
    assert lcd.screen() == [b"HOLD S1  \x0038.2\xe4s", b"OL\x01 98.2V 59.9Hz"]


def test_short_and_long_lines_are_padded_and_cut():
    drv, bus, lcd, _ = make()
    drv.show(("hi",))
    assert lcd.screen() == [b"hi".ljust(16), b" " * 16]
    drv.show(("x" * 20, "y"))
    assert lcd.screen() == [b"x" * 16, b"y".ljust(16)]


def test_io_error_is_swallowed_and_recovery_redraws_everything():
    drv, bus, lcd, _ = make()
    drv.show(LINES)
    # The LCD loses power (forgets everything) and the next write fails.
    lcd.power_cycle()
    bus.fail_next = 1
    drv.show(("OB 00:05   13.1V", "BAT 100% LD  63%"))      # must not raise
    # Next call re-initializes and redraws the whole screen, custom chars included.
    drv.show(("OB 00:06   13.1V", "BAT 100% LD  63%"))
    assert lcd.screen() == [b"OB 00:06   13.1V", b"BAT 100% LD  63%"]
    assert bytes(lcd.cgram[0:8]) == bytes(CUSTOM_CHARS[0][1])
    assert not lcd.eight_bit


def test_periodic_reinit_redraws_even_without_changes():
    drv, bus, lcd, clock = make(reinit_interval=300)
    drv.show(LINES)
    count = len(bus.writes)
    clock.t += 299
    drv.show(LINES)
    assert len(bus.writes) == count                  # not yet due: nothing sent
    # Simulate an unnoticed LCD reset; the periodic reinit should repair it.
    lcd.power_cycle()
    clock.t += 2
    drv.show(LINES)
    assert lcd.screen() == [l.encode() for l in LINES]


def test_periodic_reinit_is_soft_no_display_off_or_clear():
    drv, bus, lcd, clock = make(reinit_interval=300)
    drv.show(LINES)
    lcd.ops.clear()
    clock.t += 301
    drv.show(LINES)
    commands = lcd.command_ops()
    assert 0x01 not in commands                      # no clear
    assert 0x08 not in commands                      # no display off
    assert 0x0C in commands                          # display on resent
    assert 0x28 in commands                          # 4-bit, 2-line mode resent
    assert len(lcd.data_ops()) >= 32 + 3 * 8         # all cells + custom characters
    assert lcd.screen() == [l.encode() for l in LINES]


def test_error_recovery_uses_full_init():
    drv, bus, lcd, _ = make()
    drv.show(LINES)
    bus.fail_next = 1
    drv.show(("x", "y"))
    lcd.ops.clear()
    drv.show(LINES)
    assert 0x01 in lcd.command_ops()                 # clear: full init after an error


def test_backlight_bit_follows_setting():
    drv, bus, lcd, _ = make()
    drv.show(LINES)
    assert all(lcd.backlight_bits)
    drv.set_backlight(False)
    lcd.backlight_bits.clear()
    drv.show(("changed", ""))
    assert lcd.backlight_bits and not any(lcd.backlight_bits)


def test_explicit_reinit_forces_full_redraw():
    drv, bus, lcd, _ = make()
    drv.show(LINES)
    drv.reinit()
    lcd.ops.clear()
    drv.show(LINES)
    assert 0x01 in lcd.command_ops()                 # cleared during init
    assert len(lcd.data_ops()) >= 32                 # every cell rewritten


# ---------------------------------------------------------------------------
# Console
# ---------------------------------------------------------------------------

def test_console_panel_draws_side_by_side_and_redraws_in_place():
    a, b = ConsoleDisplay("UPS"), ConsoleDisplay("GPS")
    a.show(LINES)
    b.show(("3D+D 10/24 30dB",))
    out = io.StringIO()
    panel = ConsolePanel([a, b], out)
    panel.draw()
    first = out.getvalue()
    assert "|OL 116.7V 59.9Hz|  |3D+D 10/24 30dB |" in first
    panel.draw()
    assert out.getvalue()[len(first):].startswith("\x1b[5F")   # back up 5 lines

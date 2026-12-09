"""Tests for the button reader (panel/io/buttons.py) and the controller's button actions."""

import asyncio
import os
import sys

import pytest

from panel.config import Config
from panel.controller import Controller
from panel.display.console import ConsoleDisplay
from panel.io import buttons
from panel.io.buttons import EV_KEY, EVENT, KeyDispatcher, decode, find_devices, has_keys
from panel.render import fmt
from panel.state import PanelState

LIGHT, ZONE = 148, 149
EV_SYN = 0


def ev(etype, code, value):
    return EVENT.pack(0, 0, etype, code, value)


def press(code):
    """What the kernel sends for one press and release: key down, sync, key up, sync."""
    return ev(EV_KEY, code, 1) + ev(EV_SYN, 0, 0) + ev(EV_KEY, code, 0) + ev(EV_SYN, 0, 0)


# -- decoding -----------------------------------------------------------------

def test_decode_events_and_ignore_partial_tail():
    data = ev(EV_KEY, LIGHT, 1) + ev(EV_SYN, 0, 0) + b"\x01\x02"
    assert list(decode(data)) == [(EV_KEY, LIGHT, 1), (EV_SYN, 0, 0)]


# -- capability bitmaps -------------------------------------------------------

def test_has_keys_32_bit_words():
    # 148 = word 4, bit 20; 149 = word 4, bit 21. Most significant word first.
    bitmap = f"{(1 << 20) | (1 << 21):x} 0 0 0 0\n"
    assert has_keys(bitmap, [LIGHT, ZONE, 116], word_bits=32) == {LIGHT, ZONE}


def test_has_keys_64_bit_words_and_short_bitmap():
    bitmap = f"{1 << 21:x} 0 0"           # 149 = word 2, bit 21 with 64-bit words
    assert has_keys(bitmap, [LIGHT, ZONE], word_bits=64) == {ZONE}
    assert has_keys("0", [LIGHT]) == set()


def test_find_devices_matches_by_capability(tmp_path):
    def device(name, bitmap):
        d = tmp_path / name / "device" / "capabilities"
        d.mkdir(parents=True)
        (d / "key").write_text(bitmap)

    device("event0", "0")                                  # e.g. HDMI CEC, no keys of ours
    device("event1", f"{1 << 20:x} 0 0 0 0")               # panel-light: 148
    device("event2", f"{1 << 21:x} 0 0 0 0")               # panel-zone: 149
    (tmp_path / "event3").mkdir()                          # no capabilities file: skipped
    found = find_devices([LIGHT, ZONE], sys_root=tmp_path, dev_root="/dev/input", word_bits=32)
    assert found == {"/dev/input/event1": {LIGHT}, "/dev/input/event2": {ZONE}}


# -- dispatching ----------------------------------------------------------------

class FakeClock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_dispatcher_acts_on_press_only():
    calls = []
    d = KeyDispatcher({LIGHT: lambda: calls.append("light")}, clock=FakeClock())
    for event in decode(press(LIGHT) + ev(EV_KEY, LIGHT, 2) + press(ZONE)):
        d.handle(*event)
    assert calls == ["light"]          # release, auto-repeat and unknown keys ignored


def test_dispatcher_ignores_chatter_within_lockout():
    calls = []
    clock = FakeClock()
    d = KeyDispatcher({LIGHT: lambda: calls.append(clock.t)}, lockout=0.15, clock=clock)
    d.handle(EV_KEY, LIGHT, 1)
    clock.t += 0.05
    d.handle(EV_KEY, LIGHT, 1)         # bounce: ignored
    clock.t += 0.2
    d.handle(EV_KEY, LIGHT, 1)         # a real second press
    assert calls == [100.0, 100.25]


def test_dispatcher_survives_a_failing_action():
    calls = []

    def broken():
        raise RuntimeError("bug")

    d = KeyDispatcher({LIGHT: broken, ZONE: lambda: calls.append("zone")}, clock=FakeClock())
    d.handle(EV_KEY, LIGHT, 1)
    d.handle(EV_KEY, ZONE, 1)
    assert calls == ["zone"]


# -- the listener, end to end over a FIFO ---------------------------------------

@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="add_reader on pipes: Linux only")
def test_listener_reads_presses_and_rescans_when_device_goes(tmp_path):
    async def scenario():
        fifo = tmp_path / "event7"
        os.mkfifo(fifo)
        calls = []
        scans = []

        def find(codes):
            scans.append(sorted(codes))
            return {str(fifo): {LIGHT, ZONE}}

        task = asyncio.create_task(buttons.button_listener(
            {LIGHT: lambda: calls.append("light"), ZONE: lambda: calls.append("zone")},
            find=find, lockout=0))
        await asyncio.sleep(0.05)
        w = os.open(fifo, os.O_WRONLY)
        os.write(w, press(LIGHT) + press(ZONE))
        await asyncio.sleep(0.05)
        os.write(w, press(LIGHT))
        await asyncio.sleep(0.05)
        os.close(w)                        # "device unplugged": listener rescans after ~1 s
        await asyncio.sleep(1.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return calls, scans

    calls, scans = asyncio.run(scenario())
    assert calls == ["light", "zone", "light"]
    assert len(scans) >= 2


def test_listener_waits_when_no_device():
    async def scenario():
        scans = []
        task = asyncio.create_task(buttons.button_listener(
            {LIGHT: lambda: None}, find=lambda codes: scans.append(1) or {}, rescan=0.02))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return scans

    assert len(asyncio.run(scenario())) >= 3


# -- controller actions -----------------------------------------------------------

def make_controller():
    ups, clock, gps = (ConsoleDisplay(t) for t in ("ups", "clock", "gps"))
    return Controller(Config(), PanelState(), ups, clock, gps), (ups, clock, gps)


def test_press_light_toggles_all_backlights():
    ctl, displays = make_controller()
    ctl.press_light()
    assert [d.backlight for d in displays] == [False, False, False]
    ctl.press_light()
    assert [d.backlight for d in displays] == [True, True, True]


def test_press_zone_redraws_immediately_and_sticks():
    ctl, (_, clock, _) = make_controller()
    ctl.press_zone()
    assert clock.lines[1].rstrip().endswith("UTC")
    ctl.render(1_800_000_000)              # later ticks stay on UTC
    assert clock.lines[1].rstrip().endswith("UTC")
    ctl.press_zone()
    assert not clock.lines[1].rstrip().endswith("UTC")


def test_buttons_config_defaults_and_override():
    from panel.config import from_dict
    assert (Config().buttons.light, Config().buttons.zone) == (LIGHT, ZONE)
    cfg = from_dict({"buttons": {"enabled": False, "zone": 150}})
    assert (cfg.buttons.enabled, cfg.buttons.zone, cfg.buttons.light) == (False, 150, LIGHT)

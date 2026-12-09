"""Front-panel buttons, read as key presses from the kernel.

The buttons are handled by the kernel's ``gpio-key`` device-tree overlay, not
by polling GPIO pins from Python. Each overlay line in /boot/firmware/config.txt
turns one GPIO into a key on a small "keyboard" (an input device):

    dtoverlay=gpio-key,gpio=4,keycode=148,label=panel-light    # KEY_PROG1
    dtoverlay=gpio-key,gpio=22,keycode=149,label=panel-zone    # KEY_PROG2

The overlay enables the pin's internal pull-up and debounces the switch, and
the panel just reads key events from /dev/input/event*. That needs no GPIO
library (gpiozero and its pin back-ends are awkward to install in a venv on
this old ARMv6 Pi) and no threads: the event files are read with asyncio.

Important: the overlay's default keycode is 116 (KEY_POWER), which systemd
treats as "power off now". Always give an explicit keycode. KEY_PROG1/PROG2
mean nothing to anything else on the system.

Finding the devices: every input device lists the keys it can produce in
/sys/class/input/eventN/device/capabilities/key, as a bitmap. The panel opens
whichever devices can produce its keycodes, so it doesn't matter what the
kernel named them or in which order they appeared.

Reading /dev/input/event* needs the ``input`` group (the systemd unit adds it;
for manual runs: ``sudo usermod -aG input $USER``, then log in again).
"""

from __future__ import annotations

import asyncio
import logging
import os
import struct
import time
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping

log = logging.getLogger(__name__)

# struct input_event: struct timeval (two C longs), __u16 type, __u16 code, __s32 value.
# Native sizes match the kernel's on the Pi (32-bit) and on 64-bit Linux alike.
EVENT = struct.Struct("llHHi")
EV_KEY = 1
KEY_PRESS = 1          # 0 = release, 2 = auto-repeat
LONG_BITS = 8 * struct.calcsize("L")


def decode(buf: bytes) -> Iterator[tuple[int, int, int]]:
    """Yield (type, code, value) for each complete input_event in ``buf``."""
    usable = len(buf) - len(buf) % EVENT.size
    for (_sec, _usec, etype, code, value) in EVENT.iter_unpack(buf[:usable]):
        yield etype, code, value


def has_keys(bitmap: str, codes: Iterable[int], word_bits: int = LONG_BITS) -> set[int]:
    """Which of ``codes`` are set in a sysfs key-capability bitmap.

    The bitmap is hex words separated by spaces, most significant word first
    (e.g. "10000 0 0 0 0" has bit 4*word_bits + 16 set).
    """
    words = [int(w, 16) for w in bitmap.split()]
    words.reverse()                       # now words[i] holds bits i*word_bits ...
    found = set()
    for code in codes:
        i, bit = divmod(code, word_bits)
        if i < len(words) and words[i] >> bit & 1:
            found.add(code)
    return found


def find_devices(codes: Iterable[int], sys_root: str | Path = "/sys/class/input",
                 dev_root: str | Path = "/dev/input",
                 word_bits: int = LONG_BITS) -> dict[str, set[int]]:
    """Map /dev/input/eventN paths to the wanted keycodes each one produces."""
    codes = set(codes)
    found: dict[str, set[int]] = {}
    for entry in sorted(Path(sys_root).glob("event*")):
        try:
            bitmap = (entry / "device" / "capabilities" / "key").read_text()
        except OSError:
            continue
        keys = has_keys(bitmap, codes, word_bits)
        if keys:
            found[str(Path(dev_root) / entry.name)] = keys
    return found


class KeyDispatcher:
    """Turns key events into actions, ignoring releases, auto-repeat and chatter."""

    def __init__(self, actions: Mapping[int, Callable[[], None]], lockout: float = 0.15,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.actions = dict(actions)
        self.lockout = lockout            # seconds; a second press sooner is ignored
        self.clock = clock
        self._last: dict[int, float] = {}

    def handle(self, etype: int, code: int, value: int) -> None:
        if etype != EV_KEY or value != KEY_PRESS or code not in self.actions:
            return
        now = self.clock()
        if now - self._last.get(code, float("-inf")) < self.lockout:
            return
        self._last[code] = now
        log.debug("button keycode %d pressed", code)
        try:
            self.actions[code]()
        except Exception:                 # a bug in one action mustn't kill the listener
            log.exception("button action for keycode %d failed", code)


async def button_listener(actions: Mapping[int, Callable[[], None]], *,
                          rescan: float = 30.0,
                          find: Callable[[Iterable[int]], Mapping[str, set[int]]] = find_devices,
                          lockout: float = 0.15) -> None:
    """Run forever: find the button devices, dispatch presses, re-find if they vanish."""
    dispatcher = KeyDispatcher(actions, lockout=lockout)
    loop = asyncio.get_running_loop()
    reported_missing = False
    while True:
        devices = find(actions.keys())
        if not devices:
            if not reported_missing:
                log.info("buttons: no input device for keycodes %s (gpio-key overlays not set up?); "
                         "checking again every %.0f s", sorted(actions), rescan)
                reported_missing = True
            await asyncio.sleep(rescan)
            continue
        reported_missing = False

        lost = asyncio.Event()
        fds: list[int] = []

        def readable(fd: int) -> None:
            try:
                data = os.read(fd, EVENT.size * 64)
            except BlockingIOError:
                return
            except OSError as e:
                log.warning("buttons: input device read failed (%s); looking for it again", e)
                data = b""
            if not data:                  # device gone (or end of a test pipe)
                lost.set()
                return
            for event in decode(data):
                dispatcher.handle(*event)

        try:
            for path in devices:
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                except OSError as e:
                    log.warning("buttons: can't open %s (%s; is this user in the 'input' group?)",
                                path, e)
                    continue
                fds.append(fd)
                loop.add_reader(fd, readable, fd)
            if fds:
                log.info("buttons: listening on %s",
                         ", ".join(f"{p} (keycodes {sorted(k)})" for p, k in devices.items()))
                await lost.wait()
            else:
                await asyncio.sleep(rescan)
        finally:
            for fd in fds:
                loop.remove_reader(fd)
                os.close(fd)
        await asyncio.sleep(1.0)          # brief pause before looking again

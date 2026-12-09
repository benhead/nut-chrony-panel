"""Wires everything together and runs it.

    displays (LCDs or console) + PanelState + collectors (real or fake) + controller

All tasks run in one asyncio TaskGroup. Collectors handle their own errors and
never exit, so the group only ends when the program is stopped (Ctrl-C, or
SIGTERM from systemd), at which point every display shows "panel stopped" so
no frozen data is ever left on screen.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

from panel.config import Config
from panel.controller import Controller
from panel.state import PanelState

log = logging.getLogger(__name__)


def build_controller(cfg: Config, state: PanelState, console: bool) -> tuple[Controller, list]:
    """Create the displays and the controller. Returns (controller, things to close)."""
    if console:
        from panel.display.console import ConsoleDisplay, ConsolePanel

        d = cfg.display
        ups = ConsoleDisplay(f"UPS 0x{d.ups:02x}")
        clock = ConsoleDisplay(f"Clock 0x{d.clock:02x}")
        gps = ConsoleDisplay(f"GPS 0x{d.gps:02x}")
        panel = ConsolePanel([ups, clock, gps])
        return Controller(cfg, state, ups, clock, gps, after_draw=panel.draw), []

    from panel.display.lcd1602 import Lcd1602, SMBusI2C

    d = cfg.display
    bus = SMBusI2C(d.bus, batch=d.batch)
    make = lambda addr: Lcd1602(bus, addr, reinit_interval=d.reinit_interval)
    return Controller(cfg, state, make(d.ups), make(d.clock), make(d.gps)), [bus]


async def run(cfg: Config, *, fake: bool = False, console: bool = False) -> None:
    state = PanelState()
    controller, closables = build_controller(cfg, state, console)

    # Let systemd's SIGTERM stop us the same way Ctrl-C does (not available on Windows).
    main_task = asyncio.current_task()
    if sys.platform != "win32" and main_task is not None:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, main_task.cancel)

    controller.show_message("panel", "starting...")
    log.info("panel starting (%s data, %s displays)",
             "fake" if fake else "live", "console" if console else "LCD")
    try:
        async with asyncio.TaskGroup() as tg:
            if fake:
                from panel.sources.fake import fake_collector
                tg.create_task(fake_collector(state))
            else:
                from panel.sources.chrony import chrony_collector
                from panel.sources.gpsd import gpsd_collector
                from panel.sources.nut import nut_collector
                tg.create_task(nut_collector(cfg.nut, state))
                tg.create_task(chrony_collector(cfg.chrony, state))
                tg.create_task(gpsd_collector(cfg.gpsd, state))
            if cfg.buttons.enabled and sys.platform.startswith("linux"):
                from panel.io.buttons import button_listener
                tg.create_task(button_listener({
                    cfg.buttons.light: controller.press_light,
                    cfg.buttons.zone: controller.press_zone,
                }))
            tg.create_task(controller.run())
    except asyncio.CancelledError:
        pass
    finally:
        controller.set_backlight(True)    # so "stopped" is readable even if Light had them off
        controller.show_message("panel", "stopped")
        for c in closables:
            c.close()
        log.info("panel stopped")

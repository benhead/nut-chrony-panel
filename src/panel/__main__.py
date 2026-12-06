"""Entry point:  python -m panel [--config FILE] [--fake] [--console] [--debug]

    python -m panel --fake --console                  # on a PC: sample data, terminal "LCDs"
    python -m panel --config deploy/panel.toml        # on the Pi: live data, real LCDs
    python -m panel --config deploy/panel.toml --console   # live data, terminal (e.g. over SSH)
"""

from __future__ import annotations

import argparse
import asyncio
import logging

from panel import app, config


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m panel", description="1U front-panel displays")
    p.add_argument("--config", help="TOML config file (default: built-in defaults)")
    p.add_argument("--fake", action="store_true", help="sample data instead of NUT/chrony/gpsd")
    p.add_argument("--console", action="store_true", help="draw in the terminal instead of on LCDs")
    p.add_argument("--debug", action="store_true", help="more detailed logging")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if args.console:
        # Keep log lines from scrolling the console panel away: only warnings and up.
        logging.getLogger().setLevel(logging.WARNING)

    cfg = config.load(args.config)
    try:
        asyncio.run(app.run(cfg, fake=args.fake, console=args.console))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

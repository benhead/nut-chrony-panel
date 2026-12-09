"""Configuration: built-in defaults, optionally overridden by a TOML file.

Every setting has a sensible default, so the panel runs with no config file.
A file only needs the settings that differ, e.g.:

    [nut]
    ups = "tripplite"

See deploy/panel.toml for every setting with comments. TOML is parsed with
``tomllib`` (standard library since Python 3.11). TOML allows hex integers,
so I2C addresses can be written as 0x27.
"""

from __future__ import annotations

import dataclasses
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class DisplayConfig:
    bus: int = 1                    # I2C bus number (/dev/i2c-1)
    ups: int = 0x27                 # LCD addresses
    clock: int = 0x26
    gps: int = 0x25
    batch: bool = True              # one I2C transaction per update (see lcd1602.py)
    reinit_interval: float = 300.0  # seconds between soft re-inits


@dataclass(frozen=True)
class NutConfig:
    host: str = "127.0.0.1"
    port: int = 3493
    ups: str = "qnapups"            # UPS name (`upsc -l`); QNAP NAS clients hard-code "qnapups"
    interval: float = 2.0           # seconds between polls
    stale_after: float = 15.0       # show "UPS DATA STALE" after this long without data


@dataclass(frozen=True)
class ChronyConfig:
    command: tuple[str, ...] = ("chronyc", "-c", "-n", "tracking")
    interval: float = 2.0
    refclocks: tuple[str, ...] = ("PPS",)   # refids of local reference clocks
    holdover_after: float = 64.0            # refclock sample older than this = holdover
    stale_after: float = 15.0


@dataclass(frozen=True)
class GpsdConfig:
    host: str = "127.0.0.1"
    port: int = 2947
    stale_after: float = 10.0       # also: reconnect if gpsd is silent this long


@dataclass(frozen=True)
class ClockConfig:
    zone: str = "America/New_York"  # local time zone (IANA name)


@dataclass(frozen=True)
class ButtonsConfig:
    enabled: bool = True            # read the buttons (Linux only; see panel/io/buttons.py)
    light: int = 148                # keycodes set by the gpio-key overlays: KEY_PROG1
    zone: int = 149                 # KEY_PROG2


@dataclass(frozen=True)
class Config:
    display: DisplayConfig = field(default_factory=DisplayConfig)
    nut: NutConfig = field(default_factory=NutConfig)
    chrony: ChronyConfig = field(default_factory=ChronyConfig)
    gpsd: GpsdConfig = field(default_factory=GpsdConfig)
    clock: ClockConfig = field(default_factory=ClockConfig)
    buttons: ButtonsConfig = field(default_factory=ButtonsConfig)


def load(path: str | Path | None = None) -> Config:
    """Defaults, overridden by the TOML file at ``path`` if one is given."""
    cfg = Config()
    if path is None:
        return cfg
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return from_dict(data, source=str(path))


def from_dict(data: dict, source: str = "config") -> Config:
    cfg = Config()
    sections = {f.name: f for f in dataclasses.fields(Config)}
    updates = {}
    for name, values in data.items():
        if name not in sections:
            raise ValueError(f"{source}: unknown section [{name}] (expected one of {', '.join(sections)})")
        if not isinstance(values, dict):
            raise ValueError(f"{source}: [{name}] must be a table")
        default = getattr(cfg, name)
        known = {f.name: f for f in dataclasses.fields(default)}
        for key in values:
            if key not in known:
                raise ValueError(f"{source}: unknown setting {name}.{key} (expected one of {', '.join(known)})")
        # TOML arrays arrive as lists; the dataclasses use tuples (immutable).
        fixed = {k: tuple(v) if isinstance(v, list) else v for k, v in values.items()}
        updates[name] = dataclasses.replace(default, **fixed)
    return dataclasses.replace(cfg, **updates)

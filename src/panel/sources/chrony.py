"""chrony collector: runs `chronyc -c -n tracking` every few seconds.

Parsing and state classification (normal/holdover/fallback/...) live in
model.py; this module only runs the command. The command runner is a
parameter, so tests can substitute canned output, and a faster implementation
(long-running chronyc, or chronyd's binary protocol) could replace it later
without touching anything else.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable, Sequence

from panel.config import ChronyConfig
from panel.model import ChronySnapshot
from panel.sources import ProblemLog
from panel.state import PanelState

log = logging.getLogger(__name__)

CommandRunner = Callable[[Sequence[str], float], Awaitable[str]]


class ChronyError(Exception):
    pass


async def run_command(command: Sequence[str], timeout: float = 5.0) -> str:
    """Run a command and return its stdout; raise ChronyError on failure."""
    proc = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise ChronyError(f"{command[0]} timed out")
    if proc.returncode != 0:
        msg = err.decode(errors="replace").strip() or f"exit status {proc.returncode}"
        raise ChronyError(f"{command[0]}: {msg}")
    return out.decode(errors="replace")


async def read_tracking(cfg: ChronyConfig, run: CommandRunner = run_command) -> ChronySnapshot:
    output = await run(cfg.command, 5.0)
    lines = [l for l in output.splitlines() if l.strip()]
    if not lines:
        raise ChronyError("chronyc returned no output")
    return ChronySnapshot.from_tracking_csv(lines[0], time.time())


async def chrony_collector(
    cfg: ChronyConfig, state: PanelState, run: CommandRunner = run_command
) -> None:
    problems = ProblemLog(log, "chrony")
    while True:
        try:
            state.chrony = await read_tracking(cfg, run)
            problems.ok()
        except (OSError, ChronyError, ValueError) as e:
            # OSError: chronyc not installed; ValueError: unexpected output format.
            problems.failed(e)
        await asyncio.sleep(cfg.interval)

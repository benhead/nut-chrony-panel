"""Renderers: pure functions from snapshots to two 16-character lines."""

from panel.render.clock import render_clock
from panel.render.gps import render_gps
from panel.render.ups import render_ups

__all__ = ["render_clock", "render_gps", "render_ups"]

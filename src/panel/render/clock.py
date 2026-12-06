"""Clock screen, phase 1 (16x2 LCD): one zone at a time, Zone button toggles.

    Thu 03 Dec 2026
      23:26:07 EST

Date and time both follow the selected zone, so in the evening the UTC view
shows tomorrow's date. The time stays in a fixed position whatever the length
of the zone abbreviation.
"""

from __future__ import annotations

from datetime import datetime, tzinfo

from panel.render import fmt


def render_clock(now: datetime, zone: tzinfo) -> tuple[str, str]:
    """``now`` must be timezone-aware; ``zone`` is e.g. ZoneInfo('America/New_York') or UTC."""
    if now.tzinfo is None:
        raise ValueError("render_clock needs a timezone-aware datetime")
    local = now.astimezone(zone)
    # Built from fields rather than strftime('%a %b') so the output is English
    # whatever the system locale is.
    day = _DAYS[local.weekday()]
    month = _MONTHS[local.month - 1]
    date_line = f"{day} {local.day:02d} {month} {local.year}"
    time_line = f"  {local:%H:%M:%S} {local.tzname() or ''}"
    return fmt.line(date_line.center(fmt.WIDTH)), fmt.line(time_line)


_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

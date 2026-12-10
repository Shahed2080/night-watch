"""Datetime helpers.

All incoming timestamps are Bangladesh Standard Time (UTC+06:00) in the
format ``YYYY-MM-DDTHH:MM:SS+06:00``.  Internally everything is normalised to
timezone-aware UTC ``datetime`` objects while the *wall clock* hour (used for
analyst capacity buckets) is always computed in BST.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.config import BST, TZ_OFFSET

_TS_RE = re.compile(
    r"^(?P<naive>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?)"
    r"(?P<off>Z|[+-]\d{2}:?\d{2})?$"
)

DST_FIXED = timezone(timedelta(hours=6))


def parse_timestamp(value: object) -> Optional[datetime]:
    """Parse a BST timestamp string into an aware UTC datetime.

    Returns ``None`` when the value cannot be parsed.
    """
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=DST_FIXED).astimezone(timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None

    match = _TS_RE.match(text)
    if not match:
        # Last resort: fromisoformat handles most variants.
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=DST_FIXED)
        return parsed.astimezone(timezone.utc)

    naive = match.group("naive").replace(" ", "T")
    off = match.group("off")
    try:
        base = datetime.fromisoformat(naive)
    except ValueError:
        return None

    if off in (None, ""):
        # Bare timestamp: documented format always carries +06:00.
        base = base.replace(tzinfo=DST_FIXED)
    elif off == "Z":
        base = base.replace(tzinfo=timezone.utc)
    else:
        sign = 1 if off[0] == "+" else -1
        digits = off[1:].replace(":", "")
        hours = int(digits[:2])
        minutes = int(digits[2:4])
        base = base.replace(tzinfo=timezone(sign * timedelta(hours=hours, minutes=minutes)))

    return base.astimezone(timezone.utc)


def to_bst(dt: datetime) -> datetime:
    """Convert an aware datetime into the BST wall clock."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=DST_FIXED)
    return dt.astimezone(DST_FIXED)


def format_bst(dt: datetime) -> str:
    """Render an aware datetime in the documented BST string format."""
    local = to_bst(dt)
    return f"{local.strftime('%Y-%m-%dT%H:%M:%S')}{TZ_OFFSET}"


def bst_hour(dt: datetime) -> int:
    """Clock hour (0-23) in Dhaka time."""
    return to_bst(dt).hour


def bst_hour_key(dt: datetime) -> str:
    """Bucket key for hourly analyst capacity, e.g. ``2024-01-01T14``."""
    local = to_bst(dt)
    return f"{local.strftime('%Y-%m-%dT%H')}"


def elapsed_minutes(later: datetime, earlier: datetime) -> float:
    """Minutes between two aware datetimes."""
    return (later - earlier).total_seconds() / 60.0


def now_utc() -> datetime:
    return datetime.now(timezone.utc)

"""Application configuration constants for Night Watch."""

from __future__ import annotations

from datetime import timedelta, timezone

# Bangladesh Standard Time (UTC+06:00)
BST = timezone(timedelta(hours=6), "BST")
TZ_OFFSET = "+06:00"

# Sequencing / reliability
GAP_TIMEOUT_MS = 1500
HTTP_TIMEOUT_SECONDS = 8
OUT_OF_ORDER_WAVE_STAGGER_MS = 100

# Analyst capacity: how many HOLD decisions may be opened per clock hour.
DEFAULT_HOLD_CAPACITY_PER_HOUR = 5

# Maximum number of rules a single ruleset may contain.
MAX_RULES = 500

# Maximum events retained per session history.
MAX_HISTORY_EVENTS = 100_000

# Error codes
ERR_PAYLOAD_MISMATCH = "PAYLOAD_MISMATCH"
ERR_STALE_SEQUENCE = "STALE_SEQUENCE"
ERR_VALIDATION = "VALIDATION_ERROR"
ERR_UNKNOWN_SESSION = "UNKNOWN_SESSION"
ERR_INTERNAL = "INTERNAL_ERROR"

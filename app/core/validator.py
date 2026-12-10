"""Event validation.

Validates the envelope and the per-type payload.  Errors are returned as
``(error_code, message)`` pairs; the HTTP layer turns them into the documented
status codes.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from app.utils.datetime_utils import parse_timestamp

VALID_TYPES = {
    "SESSION_START",
    "SESSION_END",
    "RULES_UPDATE",
    "LOGIN",
    "SIM_SWAP",
    "DEVICE_CHANGE",
    "PASSWORD_RESET",
    "BENEFICIARY_ADD",
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
    "SALARY_CREDIT",
    "REMITTANCE_IN",
    "ANALYST_VERDICT",
}

MONEY_EVENT_TYPES = {
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
    "SALARY_CREDIT",
    "REMITTANCE_IN",
}

REQUIRED_FIELDS: Dict[str, List[str]] = {
    "LOGIN": ["account_id"],
    "SIM_SWAP": ["account_id"],
    "DEVICE_CHANGE": ["account_id"],
    "PASSWORD_RESET": ["account_id"],
    "BENEFICIARY_ADD": ["account_id"],
    "TRANSFER": ["account_id", "amount"],
    "MFS_CASHOUT": ["account_id", "amount"],
    "CARD_TXN": ["account_id", "amount"],
    "BILL_PAY": ["account_id", "amount"],
    "SALARY_CREDIT": ["account_id", "amount"],
    "REMITTANCE_IN": ["account_id", "amount"],
    "ANALYST_VERDICT": ["verdict"],
}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_event(event: Any) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[str, str]]]:
    """Validate one incoming event.

    Returns ``(event, None)`` on success or ``(None, (code, message))`` on
    failure.
    """
    if not isinstance(event, dict):
        return None, ("VALIDATION_ERROR", "event must be a JSON object")

    for field in ("session_id", "seq", "type", "ts"):
        if field not in event:
            return None, ("VALIDATION_ERROR", f"missing required field: {field}")

    session_id = event.get("session_id")
    if not isinstance(session_id, str) or not session_id.strip():
        return None, ("VALIDATION_ERROR", "session_id must be a non-empty string")

    seq = event.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        return None, ("VALIDATION_ERROR", "seq must be an integer")
    if seq < 0:
        return None, ("VALIDATION_ERROR", "seq must be non-negative")

    etype = event.get("type")
    if not isinstance(etype, str) or etype not in VALID_TYPES:
        return None, ("VALIDATION_ERROR", f"unsupported event type: {etype!r}")

    ts = parse_timestamp(event.get("ts"))
    if ts is None:
        return None, ("VALIDATION_ERROR", "ts must be an ISO-8601 timestamp")

    received_at = event.get("received_at")
    if received_at is not None:
        if parse_timestamp(received_at) is None:
            return None, (
                "VALIDATION_ERROR",
                "received_at must be an ISO-8601 timestamp",
            )

    # ---- per-type requirements ----------------------------------------
    required = REQUIRED_FIELDS.get(etype, [])
    for field in required:
        if event.get(field) is None:
            return None, (
                "VALIDATION_ERROR",
                f"{etype} requires field: {field}",
            )

    if etype in MONEY_EVENT_TYPES:
        amount = event.get("amount")
        if not _is_number(amount):
            return None, ("VALIDATION_ERROR", "amount must be a number")
        if amount < 0:
            return None, ("VALIDATION_ERROR", "amount must be non-negative")
        if not isinstance(event.get("account_id"), str) or not event.get("account_id"):
            return None, ("VALIDATION_ERROR", "account_id must be a non-empty string")

    if etype == "ANALYST_VERDICT":
        verdict = str(event.get("verdict", "")).upper()
        if verdict not in ("FRAUD", "LEGIT"):
            return None, (
                "VALIDATION_ERROR",
                "ANALYST_VERDICT verdict must be FRAUD or LEGIT",
            )

    return event, None

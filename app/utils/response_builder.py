"""Response construction helpers.

Response shapes are fixed by the specification:

* Non-money events -> ``{"decision": "ACK", "reason_codes": ["NONE"],
  "matched_rules": [], "actions": []}``
* Money events -> decision, reason_codes, matched_rules, actions,
  balance_after, facts, explanation.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional


def ack_response() -> Dict[str, Any]:
    """Canonical ACK response for non-money events."""
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def money_response(
    decision: str,
    reason_codes: Iterable[str],
    matched_rules: Iterable[str],
    actions: Iterable[str],
    balance_after: Optional[float],
    facts: Dict[str, Any],
    explanation: str,
) -> Dict[str, Any]:
    """Canonical money-event response."""
    return {
        "decision": decision,
        "reason_codes": list(reason_codes),
        "matched_rules": list(matched_rules),
        "actions": list(actions),
        "balance_after": balance_after,
        "facts": facts,
        "explanation": explanation,
    }


def error_response(code: str, message: str = "") -> Dict[str, Any]:
    """Canonical error body."""
    body: Dict[str, Any] = {"error": code}
    if message:
        body["message"] = message
    return body


def clean_facts(facts: Dict[str, Any]) -> Dict[str, Any]:
    """Return facts sorted by key with ``None`` preserved for missing values."""
    return {key: facts[key] for key in sorted(facts)}


def unique(items: Iterable[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out

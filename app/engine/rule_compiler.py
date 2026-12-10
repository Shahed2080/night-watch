"""Natural-language fraud rule compiler.

Rules arrive as English text.  This module turns them into a deterministic,
executable structure::

    {
        "id": "R1",
        "priority": 10,
        "enabled": True,
        "when": {...condition...},
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        "stop": True,
    }

Condition grammar
-----------------
* ``{"fact": "<name>", "op": "<operator>", "value": <literal>}``  - single fact
* ``{"all": [cond, ...]}``  - every child must match
* ``{"any": [cond, ...]}``  - at least one child must match
* ``{"not": cond}``         - negation

The compiler is intentionally conservative: anything it cannot parse is
skipped rather than guessed, and a rule that fails to compile is disabled
rather than silently changing behaviour.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from app.config import MAX_RULES

# --------------------------------------------------------------------------
# Vocabulary
# --------------------------------------------------------------------------

OPERATORS = {
    "eq",
    "neq",
    "gt",
    "gte",
    "lt",
    "lte",
    "in",
    "not_in",
    "contains_any",
    "is_missing",
}

REASONS = {
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
    "NONE",
}

DECISIONS = {"APPROVE", "HOLD", "DECLINE"}

# Canonical fact names exposed by the feature engine.
KNOWN_FACTS = {
    # Event level
    "event_type",
    "amount",
    "channel",
    "account_id",
    "customer_id",
    "beneficiary_id",
    "beneficiary_name",
    "device_id",
    "ip_address",
    "location",
    "merchant_category",
    "card_last4",
    "transfer_type",
    "direction",
    "hour_bst",
    "day_of_week",
    "payee_id",
    "payee_name",
    "bank",
    "fund_source",
    "device_fingerprint",
    # History / features
    "failed_logins_24h",
    "failed_logins_count",
    "outgoing_payments_24h",
    "outgoing_payments_count",
    "sim_swaps_24h",
    "sim_swaps_count",
    "device_changes_24h",
    "device_changes_count",
    "password_resets_24h",
    "password_resets_count",
    "last_login_minutes_ago",
    "minutes_since_last_login",
    "minutes_since_last_transfer",
    "minutes_since_last_event",
    "elapsed_minutes",
    "new_beneficiary",
    "is_new_beneficiary",
    "beneficiary_age_minutes",
    "first_time_beneficiary",
    "known_counterparty",
    "counterparty_seen",
    "fraudulent_counterparty",
    "confirmed_fraud",
    "previous_transfer_max",
    "max_transfer_amount",
    "max_txn_amount",
    "previous_transfer_sum",
    "transfer_sum_24h",
    "txn_sum_24h",
    "total_transfer_amount",
    "account_frozen",
    "is_frozen",
    "available_balance",
    "balance",
    "session_hour",
}

# Patterns are tried in the order listed below, most specific first.
# Explicit ordering matters: "contains any of" must win over plain
# "contains", and "greater than or equal to" over "greater than".
OP_PHRASES: List[Tuple[str, str]] = [
    (r"^(?:is|are|was|were)\s+not\s+one\s+of(?=\s|$)", "not_in"),
    (r"^(?:is|are|was|were)\s+not\s+in(?=\s|$)", "not_in"),
    (r"^(?:is|are|was|were)\s+not\s+equal\s+to(?=\s|$)", "neq"),
    (r"^(?:is|are|was|were)\s+not(?=\s|$)", "neq"),
    (r"^(?:is|are|was|were)\s+one\s+of(?=\s|$)", "in"),
    (r"^(?:is|are|was|were)\s+in(?=\s|$)", "in"),
    (r"^contains\s+any\s+of(?=\s|$)", "contains_any"),
    (r"^contains\s+one\s+of(?=\s|$)", "contains_any"),
    (r"^(?:is|are|was|were)\s+missing(?=\s|$)", "is_missing"),
    (r"^(?:is|are|was|were)\s+absent(?=\s|$)", "is_missing"),
    (r"^(?:is|are|was|were)\s+null(?=\s|$)", "is_missing"),
    (r"^(?:is|are|was|were)\s+not\s+null(?=\s|$)", "neq_null"),
    (r"^(?:is|are|was|were)\s+equal\s+to(?=\s|$)", "eq"),
    (r"^(?:is|are|was|were)\s+equal\s+to(?=\s|$)", "eq"),
    (r"^(?:does\s+not\s+equal|not\s+equal)(?=\s|$)", "neq"),
    (r"^(?:equals|equal)(?=\s|$)", "eq"),
    (
        r"^(?:is\s+)?(?:greater\s+than\s+or\s+equal\s+to|at\s+least|minimum\s+of|min)(?=\s|$)",
        "gte",
    ),
    (
        r"^(?:is\s+)?(?:less\s+than\s+or\s+equal\s+to|at\s+most|maximum\s+of|max)(?=\s|$)",
        "lte",
    ),
    (r"^(?:is\s+)?(?:not\s+greater\s+than)(?=\s|$)", "lte"),
    (r"^(?:is\s+)?(?:not\s+less\s+than)(?=\s|$)", "gte"),
    (r"^(?:is\s+)?(?:greater\s+than|more\s+than|above|over|exceeds?)(?=\s|$)", "gt"),
    (r"^(?:is\s+)?(?:less\s+than|below|under|fewer\s+than)(?=\s|$)", "lt"),
    (r"^(?:contains|includes)(?=\s|$)", "contains_any"),
    (r"^(?:is|are|was|were)(?=\s|$)", "eq"),
]

# Truthiness operators - a fact compared directly against true/false.
BOOL_PHRASES = [
    (r"^is\s+true(?=\s|$)", True),
    (r"^is\s+false(?=\s|$)", False),
    (r"^equals?\s+true(?=\s|$)", True),
    (r"^equals?\s+false(?=\s|$)", False),
]

# Multi-word operator phrases that must never be split as conjunctions.
PROTECTED_PHRASES = [
    "greater than or equal to",
    "less than or equal to",
    "greater than",
    "less than",
    "more than",
    "fewer than",
    "at least",
    "at most",
    "equal to",
    "not equal to",
    "one of",
    "not one of",
    "contains any of",
]

# Reason wording -> canonical reason code.
# Both the spelled-out and the underscore/coded forms are recognised.
REASON_PHRASES = [
    (r"account[\s_]*takeover|\bato\b", "ACCOUNT_TAKEOVER"),
    (r"mule[\s_]*activity|\bmules?\b", "MULE_ACTIVITY"),
    (
        r"social[\s_]*engineering(?:[\s_]*scam)?|\bscam\b",
        "SOCIAL_ENGINEERING_SCAM",
    ),
    (r"card[\s_]*test(?:ing)?", "CARD_TESTING"),
    (r"dormant[\s_]*reactivation|\bdormant\b", "DORMANT_REACTIVATION"),
    (r"\bnone\b|\bno\s+reason\b", "NONE"),
]

# Decision wording.
DECISION_PHRASES = [
    (r"^approve\b|^auto[- ]?approve", "APPROVE"),
    (r"^hold\b|^place\s+a\s+hold|^put\s+.*\bhold", "HOLD"),
    (r"^decline\b|^reject\b|^block\b", "DECLINE"),
]

_NORM_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def normalize_text(text: str) -> str:
    """NFC-normalise and collapse whitespace, lower-cased."""
    if not isinstance(text, str):
        return ""
    return _NORM_RE.sub(" ", unicodedata.normalize("NFC", text).strip()).lower()


def nfc(text: str) -> str:
    """Unicode NFC normalisation preserving case."""
    if not isinstance(text, str):
        return ""
    return unicodedata.normalize("NFC", text)


def _split_top_level(text: str, separator: str = ",") -> List[str]:
    """Split on a separator that is not inside parentheses or quotes."""
    parts: List[str] = []
    depth = 0
    quote: Optional[str] = None
    current: List[str] = []
    for ch in text:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            current.append(ch)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == separator and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(ch)
    if current:
        parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def _strip_outer_parens(text: str) -> str:
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        inner = text[1:-1].strip()
        depth = 0
        balanced = True
        for ch in inner:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    balanced = False
                    break
        if not balanced or depth != 0:
            break
        text = inner
    return text.strip()


def _find_top_level(text: str, needles: List[str]) -> Tuple[int, int]:
    """Find the earliest top-level occurrence of any needle.

    Returns ``(index, length)`` of the match, or ``(-1, 0)`` when nothing is
    found.  The length is the full matched marker including trailing spaces so
    callers can slice with ``text[index + length:]``.
    """
    depth = 0
    quote: Optional[str] = None
    best = (-1, 0)
    lowered = text.lower()
    for idx, ch in enumerate(lowered):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            continue
        if ch == "(":
            depth += 1
            continue
        if ch == ")":
            depth -= 1
            continue
        if depth != 0:
            continue
        for needle in needles:
            if lowered.startswith(needle, idx):
                if best[0] == -1 or idx < best[0]:
                    best = (idx, len(needle))
                break
    return best


# --------------------------------------------------------------------------
# Value parsing
# --------------------------------------------------------------------------

_NUM_RE = re.compile(r"^[-+]?\d+(?:\.\d+)?$")


def parse_literal(raw: str) -> Any:
    """Parse a literal token into a Python value."""
    text = raw.strip()
    if not text:
        return None
    if (text.startswith('"') and text.endswith('"') and len(text) >= 2) or (
        text.startswith("'") and text.endswith("'") and len(text) >= 2
    ):
        return nfc(text[1:-1])
    lowered = text.lower()
    if lowered in ("true", "yes"):
        return True
    if lowered in ("false", "no"):
        return False
    if lowered in ("null", "none", "nil"):
        return None
    if _NUM_RE.match(text):
        if "." in text:
            return float(text)
        return int(text)
    # Bare word -> string
    return nfc(text)


def _parse_list(raw: str) -> List[Any]:
    text = raw.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    return [parse_literal(part) for part in _split_top_level(text, ",")]


# --------------------------------------------------------------------------
# Fact name resolution
# --------------------------------------------------------------------------

_FACT_ALIASES = {
    "failed logins": "failed_logins_24h",
    "failed login count": "failed_logins_count",
    "failed logins in last 24 hours": "failed_logins_24h",
    "failed logins in last hour": "failed_logins_1h",
    "failed logins in the last 24 hours": "failed_logins_24h",
    "failed logins in the last hour": "failed_logins_1h",
    "number of failed logins": "failed_logins_24h",
    "outgoing payments": "outgoing_payments_24h",
    "outgoing payment count": "outgoing_payments_count",
    "outgoing payments in last 24 hours": "outgoing_payments_24h",
    "outgoing payments in the last 24 hours": "outgoing_payments_24h",
    "number of outgoing payments": "outgoing_payments_24h",
    "sim swaps": "sim_swaps_24h",
    "sim swap count": "sim_swaps_count",
    "sim swaps in last 24 hours": "sim_swaps_24h",
    "sim swaps in the last 24 hours": "sim_swaps_24h",
    "number of sim swaps": "sim_swaps_24h",
    "device changes": "device_changes_24h",
    "device change count": "device_changes_count",
    "device changes in last 24 hours": "device_changes_24h",
    "device changes in the last 24 hours": "device_changes_24h",
    "number of device changes": "device_changes_24h",
    "password resets": "password_resets_24h",
    "password reset count": "password_resets_count",
    "password resets in last 24 hours": "password_resets_24h",
    "password resets in the last 24 hours": "password_resets_24h",
    "number of password resets": "password_resets_24h",
    "minutes since last login": "minutes_since_last_login",
    "minutes since previous login": "minutes_since_last_login",
    "time since last login": "minutes_since_last_login",
    "minutes since last transfer": "minutes_since_last_transfer",
    "minutes since last event": "minutes_since_last_event",
    "elapsed minutes": "elapsed_minutes",
    "new beneficiary": "new_beneficiary",
    "first time beneficiary": "new_beneficiary",
    "previously unseen beneficiary": "new_beneficiary",
    "beneficiary is new": "new_beneficiary",
    "known counterparty": "known_counterparty",
    "counterparty seen before": "known_counterparty",
    "fraudulent counterparty": "fraudulent_counterparty",
    "previously fraudulent counterparty": "fraudulent_counterparty",
    "confirmed fraud": "confirmed_fraud",
    "account is frozen": "account_frozen",
    "frozen": "account_frozen",
    "available balance": "available_balance",
    "account balance": "balance",
    "transfer amount": "amount",
    "transaction amount": "amount",
    "amount": "amount",
    "event type": "event_type",
    "channel": "channel",
    "beneficiary": "beneficiary_id",
    "beneficiary id": "beneficiary_id",
    "beneficiary name": "beneficiary_name",
    "payee": "payee_id",
    "payee id": "payee_id",
    "payee name": "payee_name",
    "device": "device_id",
    "device id": "device_id",
    "ip": "ip_address",
    "ip address": "ip_address",
    "location": "location",
    "merchant category": "merchant_category",
    "merchant": "merchant_category",
    "card last4": "card_last4",
    "card last 4": "card_last4",
    "transfer type": "transfer_type",
    "direction": "direction",
    "hour": "hour_bst",
    "hour of day": "hour_bst",
    "day of week": "day_of_week",
    "previous transfer maximum": "max_transfer_amount",
    "previous maximum transfer": "max_transfer_amount",
    "historical maximum transfer": "max_transfer_amount",
    "previous transaction maximum": "max_txn_amount",
    "historical maximum transaction": "max_txn_amount",
    "previous transfer sum": "transfer_sum_24h",
    "total transfer amount": "transfer_sum_24h",
    "total transaction amount": "txn_sum_24h",
}


def resolve_fact(name: str) -> Optional[str]:
    """Map an English fact phrase onto a canonical fact name."""
    cleaned = _strip_outer_parens(str(name).strip())
    cleaned = re.sub(r"^(?:the|a|an)\s+", "", cleaned.lower())
    cleaned = cleaned.strip()
    if not cleaned:
        return None
    if cleaned in KNOWN_FACTS:
        return cleaned
    snake = cleaned.replace(" ", "_")
    if snake in KNOWN_FACTS:
        return snake
    if cleaned in _FACT_ALIASES:
        return _FACT_ALIASES[cleaned]
    if snake in _FACT_ALIASES:
        return _FACT_ALIASES[snake]
    return None


# --------------------------------------------------------------------------
# Condition parsing
# --------------------------------------------------------------------------

_CONJ_KEYWORDS = ("all", "any", "not", "and", "or")


def parse_condition(text: str) -> Optional[Dict[str, Any]]:
    """Parse a condition fragment into a condition dict, or ``None``."""
    if text is None:
        return None
    raw = _strip_outer_parens(str(text).strip())
    if not raw:
        return None

    # ---- all / any / not with grouped members ---------------------------
    # These are checked before the generic conjunction split so that
    # "all of X and Y" keeps its grouping.
    for key in ("all", "any"):
        for marker in (f"{key} of ", f"{key} ", f"{key}(", f"{key}:"):
            idx, length = _find_top_level(raw, [marker])
            if idx == -1:
                continue
            body = _strip_outer_parens(raw[idx + length:].strip())
            if not body:
                continue
            # Members are separated by commas or by the group's own joiner.
            members = _split_top_level(body, ",")
            if len(members) == 1:
                members = _split_conjunction(body, "and" if key == "all" else "or")
            children = [parse_condition(part) for part in members]
            children = [c for c in children if c]
            if not children:
                continue
            return {key: children}

    # ---- "not" structure -------------------------------------------------
    # The "not" marker only introduces a negation when it is *not* part of a
    # comparison operator such as "is not 100" or "is not in [...]".
    idx, length = _find_top_level(raw, ["not ", "not(", "!"])
    if idx != -1:
        body = raw[idx + length:].strip()
        # "not in" / "not one of" / "not equal" are comparison operators.
        if not re.match(r"^(?:in\b|one\s+of\b|equal\b|equal\s+to\b)", body.lower()):
            child = parse_condition(body)
            if child is not None:
                return {"not": child}

    # ---- conjunction splitting (implicit "and" between clauses) -----------
    parts = _split_conjunction(raw)
    if len(parts) > 1:
        children = [parse_condition(part) for part in parts]
        children = [c for c in children if c]
        if children:
            return {"all": children}

    # ---- single comparison -------------------------------------------------
    return parse_comparison(raw)


def _split_conjunction(raw: str, joiner: str = "and") -> List[str]:
    """Split on top-level ``and``/``or`` keywords.

    Multi-word operator phrases such as ``greater than or equal to`` are
    protected: the ``or`` inside them is not a conjunction.

    Returns the original text unchanged when no top-level joiner exists.
    """
    for candidate in (joiner, "or", "and"):
        if candidate not in ("and", "or"):
            continue
        for match in re.finditer(r"\b" + candidate + r"\b", raw, flags=re.IGNORECASE):
            # Only split on joiners outside parentheses.
            depth = raw[: match.start()].count("(") - raw[: match.start()].count(")")
            if depth != 0:
                continue
            if _inside_protected_phrase(raw, match.start()):
                continue
            left = raw[: match.start()].strip()
            right = raw[match.end():].strip()
            if not left or not right:
                continue
            parts = _split_conjunction(left, joiner) + _split_conjunction(right, joiner)
            if candidate == "or" and joiner == "and":
                # "or" inside an "all" group is ambiguous; keep as separate
                # members rather than silently changing semantics.
                return parts
            return parts
    return [raw]


def _inside_protected_phrase(raw: str, index: int) -> bool:
    """True when ``index`` falls inside a protected operator phrase."""
    lowered = raw.lower()
    for phrase in PROTECTED_PHRASES:
        start = 0
        while True:
            found = lowered.find(phrase, start)
            if found == -1:
                break
            if found <= index < found + len(phrase):
                return True
            start = found + 1
    return False


def parse_comparison(raw: str, lowered: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Parse ``<fact> <operator> <value>`` into a condition dict."""
    if lowered is None:
        lowered = raw.lower()

    # Explicit separator forms: "fact: value", "fact = value"
    for sep in ("===", ":", "="):
        idx = raw.find(sep)
        if idx != -1 and (sep != ":" or ":" in raw):
            left = raw[:idx].strip()
            right = raw[idx + len(sep):].strip()
            fact = resolve_fact(left)
            if fact and right:
                return {"fact": fact, "op": "eq", "value": parse_literal(right)}
            break

    # Operator phrase matching.
    #
    # The operator sits between the fact name and the value, so the search is
    # anchored to the start of the text *after* the fact name.  We therefore
    # try each candidate fact prefix, then match the operator at that point.
    for prefix, fact in _candidate_facts(raw):
        remainder = raw[len(prefix):].lstrip()
        for pattern, op in OP_PHRASES:
            match = re.match(pattern, remainder.lower())
            if not match:
                continue
            value_text = remainder[match.end():].strip()
            if not value_text:
                continue
            return _build_comparison(fact, op, value_text)
        for pattern, boolean in BOOL_PHRASES:
            match = re.match(pattern, remainder.lower())
            if not match:
                continue
            return {"fact": fact, "op": "eq", "value": boolean}

    return None


def _candidate_facts(raw: str) -> List[Tuple[str, str]]:
    """Candidate ``(prefix_length, fact_name)`` pairs for a raw comparison.

    Longest prefixes are tried first so that ``failed logins in last 24 hours``
    wins over the shorter ``failed logins``.
    """
    results: List[Tuple[str, str]] = []
    words = raw.split()
    for count in range(len(words), 0, -1):
        prefix = " ".join(words[:count])
        # Preserve the original spacing by matching against the raw text.
        index = raw.find(prefix)
        if index != 0:
            continue
        fact = resolve_fact(prefix)
        if fact:
            results.append((prefix, fact))
    return results


def _build_comparison(fact: str, op: str, value_text: str) -> Optional[Dict[str, Any]]:
    """Build a condition dict from a resolved fact, operator and raw value."""
    if op == "neq_null":
        return {"fact": fact, "op": "neq", "value": None}
    if op == "is_missing":
        return {"fact": fact, "op": "is_missing", "value": None}
    if op in ("in", "not_in"):
        return {"fact": fact, "op": op, "value": _parse_list(value_text)}
    if op == "contains_any":
        return {"fact": fact, "op": op, "value": _parse_list(value_text)}
    return {"fact": fact, "op": op, "value": parse_literal(value_text)}


# --------------------------------------------------------------------------
# Rule compilation
# --------------------------------------------------------------------------

_WHEN_MARKERS = ["when ", "if ", "whenever "]
_THEN_MARKERS = ["then ", "otherwise ", "action:"]


def _extract_reason(text: str) -> str:
    lowered = text.lower()
    for pattern, reason in REASON_PHRASES:
        if re.search(pattern, lowered):
            return reason
    return "NONE"


def _extract_decision(text: str) -> Tuple[str, bool]:
    """Return ``(decision, freeze_requested)`` from the 'then' clause."""
    lowered = text.lower()
    decision = "HOLD"
    for pattern, value in DECISION_PHRASES:
        if re.search(pattern, lowered):
            decision = value
            break
    freeze = bool(re.search(r"\bfreeze\b", lowered)) and not re.search(
        r"\b(?:do not|don't|dont|without|no)\s+freeze\b", lowered
    )
    return decision, freeze


def _extract_stop(text: str) -> bool:
    """`stop=true` unless the text explicitly asks to continue."""
    lowered = text.lower()
    if re.search(r"\bstop\s*=\s*false\b", lowered):
        return False
    if re.search(r"\bcontinue\s+evaluating\b", lowered):
        return False
    if re.search(r"\bdo\s+not\s+stop\b", lowered):
        return False
    if re.search(r"\bstop\b", lowered):
        return True
    return True


def compile_rule_text(text: str) -> Dict[str, Any]:
    """Compile a single rule's English text.

    Returns a dict with ``when``/``then``/``stop`` plus a ``compile_error``
    key when the condition could not be parsed.
    """
    raw = nfc(str(text or "")).strip()
    result: Dict[str, Any] = {
        "when": None,
        "then": {"decision": "HOLD", "reason": "NONE", "freeze": False},
        "stop": True,
    }
    if not raw:
        result["compile_error"] = "empty rule text"
        return result

    # Split "when <condition> then <outcome>" (case-insensitive, top level).
    when_idx, when_len = _find_top_level(raw, _WHEN_MARKERS)
    then_idx, then_len = _find_top_level(raw, _THEN_MARKERS)

    if when_idx != -1:
        condition_text = raw[when_idx + when_len:].strip()
        if then_idx != -1 and then_idx > when_idx:
            condition_text = raw[when_idx + when_len: then_idx].strip()
            outcome_text = raw[then_idx + then_len:].strip()
        else:
            outcome_text = ""
    else:
        # No explicit "when" - assume the whole text before "then" is the
        # condition, or that the whole rule is a condition.
        if then_idx != -1:
            condition_text = raw[:then_idx].strip()
            outcome_text = raw[then_idx + then_len:].strip()
        else:
            condition_text = raw
            outcome_text = ""

    condition = parse_condition(condition_text)
    result["when"] = condition
    if condition is None:
        result["compile_error"] = "could not parse condition"

    decision, freeze = _extract_decision(outcome_text) if outcome_text else ("HOLD", False)
    result["then"] = {
        "decision": decision,
        "reason": _extract_reason(outcome_text or raw),
        "freeze": freeze,
    }
    result["stop"] = _extract_stop(outcome_text or raw)
    return result


def compile_ruleset(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Compile a full ruleset payload into the internal representation.

    ``payload`` mirrors the documented ruleset shape:
    ``{"version": ..., "default": ..., "rules": [...]}``
    """
    payload = payload or {}
    version = str(payload.get("version", "1"))

    default_raw = payload.get("default")
    default_decision = "APPROVE"
    default_reason = "NONE"
    default_freeze = False
    if isinstance(default_raw, dict):
        default_decision = str(default_raw.get("decision", "APPROVE")).upper()
        default_reason = str(default_raw.get("reason", "NONE")).upper()
        default_freeze = bool(default_raw.get("freeze", False))
    elif isinstance(default_raw, str):
        default_decision = default_raw.upper()

    raw_rules = payload.get("rules") or []
    if not isinstance(raw_rules, list):
        raw_rules = []

    compiled: List[Dict[str, Any]] = []
    for index, raw_rule in enumerate(raw_rules[:MAX_RULES]):
        if not isinstance(raw_rule, dict):
            continue
        rule_id = str(raw_rule.get("id", f"R{index + 1}"))
        try:
            priority = int(raw_rule.get("priority", 100))
        except (TypeError, ValueError):
            priority = 100
        enabled = bool(raw_rule.get("enabled", True))
        text = raw_rule.get("text", "")

        compiled_rule = compile_rule_text(text)
        compiled_rule.update(
            {
                "id": rule_id,
                "priority": priority,
                "enabled": enabled,
                "text": nfc(str(text)),
                "compile_error": compiled_rule.get("compile_error"),
            }
        )
        # A rule whose condition failed to compile must never fire.
        if compiled_rule.get("compile_error"):
            compiled_rule["enabled"] = False
        compiled.append(compiled_rule)

    # Deterministic ordering: ascending priority, then ascending rule id.
    compiled.sort(key=lambda rule: (rule["priority"], _rule_sort_key(rule["id"])))

    return {
        "version": version,
        "default_decision": default_decision,
        "default_reason": default_reason,
        "default_freeze": default_freeze,
        "rules": compiled,
        "hold_capacity_per_hour": int(
            payload.get("hold_capacity_per_hour", payload.get("hold_capacity", 5)) or 5
        ),
    }


def _rule_sort_key(rule_id: str) -> Tuple[int, Any]:
    """Natural sort key so ``R2`` sorts before ``R10``."""
    match = re.match(r"^([^0-9]*)(\d+)(.*)$", str(rule_id))
    if match:
        return (0, (match.group(1), int(match.group(2)), match.group(3)))
    return (1, (str(rule_id),))


def collect_facts(condition: Optional[Dict[str, Any]]) -> List[str]:
    """Collect the canonical fact names referenced by a condition tree."""
    found: List[str] = []
    if not isinstance(condition, dict):
        return found
    if "fact" in condition:
        name = condition.get("fact")
        if isinstance(name, str) and name not in found:
            found.append(name)
    for key in ("all", "any"):
        for child in condition.get(key, []) or []:
            for name in collect_facts(child):
                if name not in found:
                    found.append(name)
    if "not" in condition:
        for name in collect_facts(condition.get("not")):
            if name not in found:
                found.append(name)
    return found

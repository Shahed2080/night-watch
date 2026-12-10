"""Rule evaluation engine.

Evaluates compiled rules against a flat fact dictionary.  Strict typing is
enforced: numeric operators never coerce strings, and missing facts (``None``)
only satisfy ``is_missing`` / ``eq None`` style comparisons.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from app.engine.rule_compiler import collect_facts, nfc


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def compare(op: str, left: Any, right: Any) -> bool:
    """Evaluate a single comparison with strict typing semantics."""
    if op == "is_missing":
        return left is None
    if op == "eq":
        if left is None or right is None:
            return left is None and right is None
        if _is_number(left) and _is_number(right):
            return float(left) == float(right)
        if isinstance(left, str) and isinstance(right, str):
            return nfc(left) == nfc(right)
        if isinstance(left, bool) or isinstance(right, bool):
            return bool(left) == bool(right)
        return False
    if op == "neq":
        return not compare("eq", left, right)
    if op in ("gt", "gte", "lt", "lte"):
        if left is None or right is None:
            return False
        if not (_is_number(left) and _is_number(right)):
            return False
        a, b = float(left), float(right)
        if op == "gt":
            return a > b
        if op == "gte":
            return a >= b
        if op == "lt":
            return a < b
        return a <= b
    if op in ("in", "not_in"):
        if right is None:
            return False
        if not isinstance(right, (list, tuple, set)):
            right = [right]
        found = False
        for candidate in right:
            if compare("eq", left, candidate):
                found = True
                break
        return found if op == "in" else not found
    if op == "contains_any":
        if left is None or right is None:
            return False
        if not isinstance(right, (list, tuple, set)):
            right = [right]
        if isinstance(left, str):
            haystack = nfc(left).lower()
            needles = [nfc(str(item)).lower() for item in right if item is not None]
            return any(needle in haystack for needle in needles)
        if isinstance(left, (list, tuple, set)):
            values = {nfc(str(item)) for item in left if item is not None}
            needles = {nfc(str(item)) for item in right if item is not None}
            return bool(values & needles)
        return False
    return False


def evaluate_condition(condition: Optional[Dict[str, Any]], facts: Dict[str, Any]) -> bool:
    """Evaluate a (possibly nested) condition tree."""
    if not isinstance(condition, dict):
        return False
    if "all" in condition:
        children = condition.get("all") or []
        return all(evaluate_condition(child, facts) for child in children)
    if "any" in condition:
        children = condition.get("any") or []
        return any(evaluate_condition(child, facts) for child in children)
    if "not" in condition:
        return not evaluate_condition(condition.get("not"), facts)
    if "fact" in condition:
        name = condition.get("fact")
        op = condition.get("op", "eq")
        value = condition.get("value")
        return compare(op, facts.get(name), value)
    return False


def required_facts(rules: List[Dict[str, Any]]) -> List[str]:
    """Canonical facts referenced by any enabled rule."""
    names: List[str] = []
    for rule in rules:
        if not rule.get("enabled", True):
            continue
        for name in collect_facts(rule.get("when")):
            if name not in names:
                names.append(name)
    return names


def evaluate_rules(
    rules: List[Dict[str, Any]], facts: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], List[str], Optional[Dict[str, Any]], bool]:
    """Evaluate the ruleset.

    Returns ``(matched_rules, matched_rule_ids, last_outcome, stopped)``.

    * ``matched_rules`` - the outcome dicts of every matching rule, in the
      order they were evaluated.
    * ``matched_rule_ids`` - the ids of every matching rule.
    * ``last_outcome`` - the outcome of the final matching rule (this is the
      decision that applies when the last match did not stop evaluation).
    * ``stopped`` - whether evaluation was halted by a ``stop`` rule.
    """
    matched: List[Dict[str, Any]] = []
    matched_ids: List[str] = []
    last_outcome: Optional[Dict[str, Any]] = None
    stopped = False

    for rule in rules:
        if not rule.get("enabled", True):
            continue
        if evaluate_condition(rule.get("when"), facts):
            matched_ids.append(rule.get("id"))
            matched.append(rule.get("then") or {})
            last_outcome = rule.get("then") or {}
            if rule.get("stop", True):
                stopped = True
                break

    return matched, matched_ids, last_outcome, stopped


def collect_reason_codes(
    matched: List[Dict[str, Any]], default_reason: str = "NONE"
) -> List[str]:
    """Reason codes derived from matched rules."""
    reasons: List[str] = []
    for outcome in matched:
        reason = (outcome or {}).get("reason") or "NONE"
        if reason not in reasons:
            reasons.append(reason)
    if not reasons:
        reasons = [default_reason]
    return reasons

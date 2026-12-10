"""Event processing engine.

Applies one event to a session: updates history, runs the decision pipeline
and stores the original response for idempotent replay.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.core.state import SessionState
from app.engine.decision_engine import DecisionEngine
from app.engine.feature_engine import FeatureEngine
from app.engine.rule_compiler import compile_ruleset
from app.utils.datetime_utils import parse_timestamp
from app.utils.response_builder import ack_response

MONEY_EVENT_TYPES = {
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
    "SALARY_CREDIT",
    "REMITTANCE_IN",
}


class EventProcessor:
    """Processes a single event against a session state."""

    def __init__(self, state: SessionState) -> None:
        self.state = state
        self.features = FeatureEngine(state)
        self.decision_engine = DecisionEngine(state)

    # ------------------------------------------------------------------
    def process(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Process an event and return its response body."""
        etype = str(event.get("type", ""))
        ts = parse_timestamp(event.get("ts")) or datetime.now().astimezone()

        if etype == "SESSION_START":
            response = self._session_start(event)
        elif etype == "SESSION_END":
            response = self._session_end(event)
        elif etype == "RULES_UPDATE":
            response = self._rules_update(event)
        elif etype == "ANALYST_VERDICT":
            response = self._analyst_verdict(event, ts)
        elif etype in MONEY_EVENT_TYPES:
            response = self.decision_engine.decide(event, ts)
        else:
            response = ack_response()

        # Record history and update features for stateful events.
        if etype not in ("SESSION_START", "SESSION_END"):
            self.features.record_event(event, ts)

        return response

    # ------------------------------------------------------------------
    def _session_start(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Initialise accounts, balances and rules for a new night."""
        accounts = event.get("accounts")
        if isinstance(accounts, dict):
            account_items = accounts.items()
        elif isinstance(accounts, list):
            account_items = []
            for entry in accounts:
                if isinstance(entry, dict):
                    key = entry.get("account_id") or entry.get("id")
                    if key:
                        account_items.append((key, entry))
        else:
            account_items = []

        from app.core.state import Account

        for account_id, spec in account_items:
            if not isinstance(spec, dict):
                spec = {}
            customer_id = str(
                spec.get("customer_id")
                or spec.get("customer")
                or spec.get("owner")
                or event.get("customer_id")
                or account_id
            )
            opening = spec.get("opening_balance")
            if opening is None:
                opening = spec.get("balance", 0.0)
            try:
                balance = float(opening)
            except (TypeError, ValueError):
                balance = 0.0
            self.state.accounts[account_id] = Account(
                account_id=account_id,
                customer_id=customer_id,
                balance=round(balance, 2),
            )
            self.state.customers[customer_id] = customer_id
            bucket = self.state.customer_accounts.setdefault(customer_id, [])
            if account_id not in bucket:
                bucket.append(account_id)

        # Ruleset may arrive with the session start.
        rules_payload = event.get("rules") or event.get("ruleset")
        if isinstance(rules_payload, dict):
            self.state.ruleset = _ruleset_from_payload(rules_payload)

        capacity = event.get("hold_capacity_per_hour") or event.get("hold_capacity")
        if capacity is not None:
            try:
                self.state.ruleset.hold_capacity_per_hour = int(capacity)
            except (TypeError, ValueError):
                pass

        return ack_response()

    def _session_end(self, event: Dict[str, Any]) -> Dict[str, Any]:
        return ack_response()

    def _rules_update(self, event: Dict[str, Any]) -> Dict[str, Any]:
        payload = event.get("rules") or event.get("ruleset") or event
        if not isinstance(payload, dict):
            payload = {}
        self.state.ruleset = _ruleset_from_payload(payload)
        return ack_response()

    def _analyst_verdict(self, event: Dict[str, Any], ts: datetime) -> Dict[str, Any]:
        from app.banking.hold_manager import AnalystManager

        analyst = AnalystManager(self.state, self.decision_engine.ledger, self.decision_engine.holds)
        result = analyst.resolve(event, ts)
        response = ack_response()
        actions = result.get("actions") or []
        if actions:
            response["actions"] = list(actions)
            response["reason_codes"] = [result.get("reason") or "NONE"]
            if result.get("resolved"):
                response["decision"] = "ACK"
        return response


def _ruleset_from_payload(payload: Dict[str, Any]) -> Any:
    """Compile a ruleset payload into the internal representation."""
    from app.core.state import Ruleset

    compiled = compile_ruleset(payload)
    return Ruleset(
        version=compiled["version"],
        default_decision=compiled["default_decision"],
        default_reason=compiled["default_reason"],
        default_freeze=compiled["default_freeze"],
        rules=compiled["rules"],
        hold_capacity_per_hour=compiled["hold_capacity_per_hour"],
    )

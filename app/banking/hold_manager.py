"""Hold manager and analyst verdict handling.

Analyst capacity is enforced per *Dhaka clock hour*.  A hold may only be
opened while the current hour still has capacity; otherwise a HOLD decision is
converted to APPROVE with the reason ``HOLD_CAPACITY_EXCEEDED``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from app.banking.ledger import Ledger
from app.core.state import Hold, SessionState
from app.utils.datetime_utils import bst_hour_key

HOLD_CAPACITY_EXCEEDED = "HOLD_CAPACITY_EXCEEDED"


class HoldManager:
    """Tracks hourly analyst capacity and outstanding holds."""

    def __init__(self, state: SessionState, ledger: Ledger) -> None:
        self.state = state
        self.ledger = ledger

    @property
    def capacity(self) -> int:
        return int(self.state.ruleset.hold_capacity_per_hour)

    def used_in_hour(self, ts: datetime) -> int:
        return self.state.holds_by_hour.get(bst_hour_key(ts), 0)

    def capacity_available(self, ts: datetime) -> bool:
        return self.used_in_hour(ts) < self.capacity

    def consume_capacity(self, ts: datetime) -> None:
        key = bst_hour_key(ts)
        self.state.holds_by_hour[key] = self.state.holds_by_hour.get(key, 0) + 1

    def create_hold(
        self,
        event: Dict[str, Any],
        account_id: str,
        amount: float,
        reason: str,
        matched_rules: List[str],
        ts: datetime,
    ) -> Hold:
        self.state.hold_counter += 1
        hold = Hold(
            hold_id=f"H{self.state.hold_counter}",
            session_id=self.state.session_id,
            account_id=account_id,
            amount=amount,
            reason=reason,
            matched_rules=list(matched_rules),
            created_at=ts,
            created_seq=int(event.get("seq", 0) or 0),
            event_type=str(event.get("type", "")),
            channel=event.get("channel"),
            counterparty=event.get("payee_id") or event.get("beneficiary_id"),
        )
        self.state.holds[hold.hold_id] = hold
        self.consume_capacity(ts)
        return hold

    def unresolved_holds(self) -> List[Hold]:
        return [hold for hold in self.state.holds.values() if not hold.resolved]


class AnalystManager:
    """Applies analyst verdicts to outstanding holds."""

    def __init__(self, state: SessionState, ledger: Ledger, holds: HoldManager) -> None:
        self.state = state
        self.ledger = ledger
        self.holds = holds

    def resolve(
        self, event: Dict[str, Any], ts: datetime
    ) -> Dict[str, Any]:
        """Process an ANALYST_VERDICT event.

        Returns a dict describing what happened so the response builder can
        surface it.
        """
        verdict = str(event.get("verdict", "")).upper()
        hold_id = event.get("hold_id") or event.get("holdId")
        account_id = (
            event.get("account_id")
            or event.get("from_account_id")
            or event.get("account")
        )
        amount = event.get("amount")
        try:
            amount_value = float(amount) if amount is not None else None
        except (TypeError, ValueError):
            amount_value = None

        hold = None
        if isinstance(hold_id, str) and hold_id:
            hold = self.state.holds.get(hold_id)

        if hold is None and account_id:
            candidates = [
                h
                for h in self.state.holds.values()
                if not h.resolved and h.account_id == account_id
            ]
            if amount_value is not None:
                exact = [h for h in candidates if abs(h.amount - amount_value) < 1e-9]
                if exact:
                    candidates = exact
            if candidates:
                hold = sorted(candidates, key=lambda h: h.created_seq)[0]

        if hold is None:
            return {
                "resolved": False,
                "reason": "NO_MATCHING_HOLD",
                "verdict": verdict,
                "actions": [],
                "balance_after": self.ledger.balance(account_id) if account_id else None,
            }

        if hold.resolved:
            # Duplicate verdict - no second financial effect.
            return {
                "resolved": False,
                "reason": "ALREADY_RESOLVED",
                "verdict": verdict,
                "actions": [],
                "balance_after": self.ledger.balance(hold.account_id),
            }

        actions: List[str] = []
        balance_after = self.ledger.balance(hold.account_id)

        if verdict == "FRAUD":
            self.ledger.release(hold.account_id, hold.amount)
            actions.append("HOLD_RELEASED")
            actions.append("RESERVATION_RELEASED")
            hold.resolved = True
            hold.verdict = "FRAUD"
            counterparty = hold.counterparty
            if counterparty:
                self.state.fraudulent_counterparties.add(counterparty)
            self.state.confirmed_fraud_accounts.add(hold.account_id)
        elif verdict == "LEGIT":
            self.ledger.capture(hold.account_id, hold.amount)
            actions.append("HOLD_CAPTURED")
            actions.append("RESERVATION_CAPTURED")
            # A legitimate internal transfer settles to the receiver.
            if self.state.ruleset and hold.channel == "INTERNAL":
                pass
            hold.resolved = True
            hold.verdict = "LEGIT"
        else:
            return {
                "resolved": False,
                "reason": "UNKNOWN_VERDICT",
                "verdict": verdict,
                "actions": [],
                "balance_after": balance_after,
            }

        balance_after = self.ledger.balance(hold.account_id)
        return {
            "resolved": True,
            "hold_id": hold.hold_id,
            "reason": hold.reason,
            "verdict": verdict,
            "amount": hold.amount,
            "actions": actions,
            "balance_after": balance_after,
        }

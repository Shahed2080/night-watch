"""Banking decision pipeline.

Implements the seven documented steps in their exact order:

1. Money coming in - SALARY_CREDIT / REMITTANCE_IN are auto-credited.
2. Frozen account - outgoing money from a frozen account is declined.
3. Insufficient funds - decline when available balance is too low.
4. Rule engine - evaluate the active ruleset.
5. Hold capacity - convert HOLD to APPROVE when the hourly capacity is spent.
6. Freeze - freeze the account when a decline rule requests it.
7. Ledger effects, balance_after, original response storage.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.banking.freeze_manager import FreezeManager
from app.banking.hold_manager import HOLD_CAPACITY_EXCEEDED, HoldManager
from app.banking.ledger import Ledger
from app.core.state import SessionState
from app.engine.feature_engine import FeatureEngine
from app.engine.rule_evaluator import collect_reason_codes, evaluate_rules, required_facts

MONEY_IN_TYPES = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}


class DecisionEngine:
    """Produces the decision for one banking event."""

    def __init__(self, state: SessionState) -> None:
        self.state = state
        self.ledger = Ledger(state)
        self.features = FeatureEngine(state)
        self.holds = HoldManager(state, self.ledger)
        self.freezes = FreezeManager(state)

    # ------------------------------------------------------------------
    @staticmethod
    def _account_of(event: Dict[str, Any]) -> Optional[str]:
        for key in ("account_id", "from_account_id", "account", "source_account_id"):
            value = event.get(key)
            if isinstance(value, str) and value:
                return value
        return None

    @staticmethod
    def _amount_of(event: Dict[str, Any]) -> Optional[float]:
        for key in ("amount", "txn_amount", "value"):
            value = event.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                return float(value)
            if isinstance(value, str):
                try:
                    return float(value)
                except ValueError:
                    continue
        return None

    @staticmethod
    def _to_account(event: Dict[str, Any]) -> Optional[str]:
        for key in ("to_account_id", "receiver_account_id", "receiver_id", "to_account"):
            value = event.get(key)
            if isinstance(value, str) and value:
                return value
        return None

    @staticmethod
    def _is_internal(event: Dict[str, Any]) -> bool:
        transfer_type = str(
            event.get("transfer_type") or event.get("transfer_mode") or ""
        ).upper()
        return transfer_type == "INTERNAL"

    # ------------------------------------------------------------------
    def decide(self, event: Dict[str, Any], ts: datetime) -> Dict[str, Any]:
        """Run the full pipeline and return the money-event response body."""
        event_type = str(event.get("type", ""))
        account_id = self._account_of(event)
        amount = self._amount_of(event) or 0.0
        ruleset = self.state.ruleset
        rules = ruleset.rules

        # Facts for every rule-enabled feature, plus event facts.
        wanted = set(required_facts(rules))
        facts = self.features.build_facts(event)
        wanted.update(facts.keys())

        # ---------------- Step 1: automatic credits ----------------------
        if event_type in MONEY_IN_TYPES:
            self.ledger.credit(account_id, amount) if account_id else None
            balance_after = self.ledger.balance(account_id) if account_id else None
            actions = ["CREDITED"]
            return self._build(
                decision="APPROVE",
                reason_codes=["NONE"],
                matched_rules=[],
                actions=actions,
                balance_after=balance_after,
                facts=facts,
                wanted=wanted,
                explanation=(
                    f"{event_type} was automatically credited for {amount:.2f}. "
                    "Incoming credits are approved without rule evaluation."
                ),
            )

        # ---------------- Step 2: frozen account -------------------------
        if account_id and self.freezes.is_frozen(account_id):
            balance_after = self.ledger.balance(account_id)
            return self._build(
                decision="DECLINE",
                reason_codes=["ACCOUNT_FROZEN"],
                matched_rules=[],
                actions=["DECLINED"],
                balance_after=balance_after,
                facts=facts,
                wanted=wanted,
                explanation=(
                    f"Account {account_id} is frozen, so the outgoing amount "
                    f"{amount:.2f} was declined."
                ),
            )

        # ---------------- Step 3: insufficient funds --------------------
        if account_id and not self.ledger.has_funds(account_id, amount):
            available = self.ledger.available(account_id)
            balance_after = self.ledger.balance(account_id)
            return self._build(
                decision="DECLINE",
                reason_codes=["INSUFFICIENT_FUNDS"],
                matched_rules=[],
                actions=["DECLINED"],
                balance_after=balance_after,
                facts=facts,
                wanted=wanted,
                explanation=(
                    f"Available balance {available:.2f} is lower than the "
                    f"requested amount {amount:.2f}, so the transaction was declined."
                ),
            )

        # ---------------- Step 4: rule engine ---------------------------
        matched, matched_ids, last_outcome, stopped = evaluate_rules(rules, facts)

        if last_outcome is None:
            decision = ruleset.default_decision or "APPROVE"
            reason = ruleset.default_reason or "NONE"
            freeze_requested = bool(ruleset.default_freeze)
            reason_codes = [reason]
        else:
            decision = last_outcome.get("decision", "APPROVE")
            reason = last_outcome.get("reason", "NONE")
            freeze_requested = bool(last_outcome.get("freeze", False))
            reason_codes = collect_reason_codes(matched, ruleset.default_reason or "NONE")
            if reason not in reason_codes:
                reason_codes.append(reason)

        actions: List[str] = []

        # ---------------- Step 5: hold capacity -------------------------
        if decision == "HOLD":
            if not self.holds.capacity_available(ts):
                decision = "APPROVE"
                reason_codes = list(reason_codes) + [HOLD_CAPACITY_EXCEEDED]
                actions.append("HOLD_CAPACITY_EXCEEDED")
                matched_ids = list(matched_ids)
            else:
                actions.append("HELD")

        # ---------------- Step 6: freeze --------------------------------
        if decision == "DECLINE" and freeze_requested and account_id:
            if self.freezes.freeze(account_id, reason, ts):
                actions.append("ACCOUNT_FROZEN")

        # ---------------- Step 7: ledger effects ------------------------
        balance_after = self.ledger.balance(account_id) if account_id else None

        if decision == "APPROVE":
            self.ledger.debit(account_id, amount) if account_id else None
            actions.append("DEBITED")
            if self._is_internal(event):
                receiver = self._to_account(event)
                if receiver and receiver in self.state.accounts:
                    self.ledger.credit(receiver, amount)
                    actions.append("RECEIVER_CREDITED")
        elif decision == "HOLD":
            self.ledger.reserve(account_id, amount) if account_id else None
            self.holds.create_hold(
                event, account_id, amount, reason, matched_ids, ts
            )
            actions.append("RESERVED")
        else:
            actions.append("DECLINED")

        balance_after = self.ledger.balance(account_id) if account_id else None

        return self._build(
            decision=decision,
            reason_codes=reason_codes,
            matched_rules=matched_ids,
            actions=actions,
            balance_after=balance_after,
            facts=facts,
            wanted=wanted,
            explanation=self._explain(decision, reason_codes, matched_ids, amount, stopped),
        )

    # ------------------------------------------------------------------
    def _explain(
        self,
        decision: str,
        reason_codes: List[str],
        matched_rules: List[str],
        amount: float,
        stopped: bool,
    ) -> str:
        reasons = ", ".join(reason_codes) if reason_codes else "NONE"
        rule_part = ""
        if matched_rules:
            rule_part = f" Matched rule(s) {', '.join(matched_rules)}."
            if stopped:
                rule_part += " Evaluation stopped at that rule."
        return (
            f"Decision {decision} for amount {amount:.2f}. Reason(s): {reasons}."
            f"{rule_part}"
        )

    def _build(
        self,
        decision: str,
        reason_codes: List[str],
        matched_rules: List[str],
        actions: List[str],
        balance_after: Optional[float],
        facts: Dict[str, Any],
        wanted: set,
        explanation: str,
    ) -> Dict[str, Any]:
        from app.utils.response_builder import money_response, unique

        visible = {
            key: facts.get(key)
            for key in facts
            if key in wanted or key in ("event_type", "amount", "account_id", "channel")
        }
        return money_response(
            decision=decision,
            reason_codes=unique(reason_codes),
            matched_rules=list(matched_rules),
            actions=unique(actions),
            balance_after=balance_after,
            facts=visible,
            explanation=explanation,
        )

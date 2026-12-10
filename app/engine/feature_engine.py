"""Feature engine.

Builds the fact dictionary used by the rule evaluator.  Facts are either
"event level" (read directly off the incoming event) or "historical"
(computed from the session history with an exact time window).

Missing values are ``None`` - never ``0`` and never ``False`` - unless the
feature genuinely has a zero count.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from app.core.state import SessionState
from app.utils.datetime_utils import elapsed_minutes, parse_timestamp, to_bst

# Window sizes (minutes) for the "recent" history features.
WINDOW_24H = 24 * 60
WINDOW_1H = 60
WINDOW_30M = 30
WINDOW_10M = 10

# Event types that count as "money out" activity.
MONEY_OUT_TYPES = {
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
}

MONEY_IN_TYPES = {"SALARY_CREDIT", "REMITTANCE_IN"}

TRANSFER_TYPES = {"TRANSFER", "MFS_CASHOUT"}


class FeatureEngine:
    """Computes built-in facts and historical features for a session."""

    def __init__(self, state: SessionState) -> None:
        self.state = state

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _event_account(event: Dict[str, Any]) -> Optional[str]:
        for key in ("account_id", "from_account_id", "account", "source_account_id"):
            value = event.get(key)
            if isinstance(value, str) and value:
                return value
        return None

    @staticmethod
    def _event_amount(event: Dict[str, Any]) -> Optional[float]:
        for key in ("amount", "txn_amount", "value", "amount_bdt"):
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
    def _event_ts(event: Dict[str, Any]) -> Optional[datetime]:
        cached = event.get("_ts")
        if isinstance(cached, datetime):
            return cached
        return parse_timestamp(event.get("ts"))

    def _recent(
        self,
        events: List[Dict[str, Any]],
        account_id: Optional[str],
        now: datetime,
        window_minutes: int,
        types: Optional[set] = None,
    ) -> List[Dict[str, Any]]:
        """Events of the given types for the account inside the window."""
        out: List[Dict[str, Any]] = []
        threshold = now - timedelta(minutes=window_minutes)
        for event in events:
            if types is not None and event.get("type") not in types:
                continue
            if account_id is not None:
                acct = self._event_account(event)
                if acct != account_id:
                    continue
            ts = self._event_ts(event)
            if ts is None:
                continue
            if ts < threshold or ts > now:
                continue
            out.append(event)
        return out

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def build_facts(
        self, event: Dict[str, Any], extra: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Build the complete fact dictionary for one event."""
        state = self.state
        account_id = self._event_account(event)
        amount = self._event_amount(event)
        ts = self._event_ts(event)
        now = ts or datetime.now().astimezone()

        facts: Dict[str, Any] = {}

        # ---- event-level facts -----------------------------------------
        facts["event_type"] = event.get("type")
        facts["amount"] = amount
        facts["channel"] = event.get("channel")
        facts["account_id"] = account_id
        facts["beneficiary_id"] = event.get("beneficiary_id")
        facts["beneficiary_name"] = event.get("beneficiary_name")
        facts["device_id"] = event.get("device_id")
        facts["ip_address"] = event.get("ip_address")
        facts["location"] = event.get("location")
        facts["merchant_category"] = event.get("merchant_category") or event.get("mcc")
        facts["card_last4"] = event.get("card_last4") or event.get("last4")
        facts["transfer_type"] = event.get("transfer_type") or event.get("transfer_mode")
        facts["payee_id"] = event.get("payee_id") or event.get("beneficiary_id")
        facts["payee_name"] = event.get("payee_name") or event.get("beneficiary_name")
        facts["bank"] = event.get("bank")
        facts["fund_source"] = event.get("fund_source")
        facts["device_fingerprint"] = event.get("device_fingerprint") or event.get("device_id")
        facts["customer_id"] = event.get("customer_id") or state.customer_of(account_id or "")

        if event.get("direction"):
            facts["direction"] = event.get("direction")
        elif event.get("type") in MONEY_IN_TYPES:
            facts["direction"] = "IN"
        elif event.get("type") in MONEY_OUT_TYPES:
            facts["direction"] = "OUT"

        if ts is not None:
            local = to_bst(ts)
            facts["hour_bst"] = local.hour
            facts["day_of_week"] = local.weekday()
            facts["session_hour"] = local.hour
        else:
            facts["hour_bst"] = None
            facts["day_of_week"] = None
            facts["session_hour"] = None

        # ---- account facts ---------------------------------------------
        account = state.get_account(account_id) if account_id else None
        facts["balance"] = account.balance if account else None
        facts["available_balance"] = account.available if account else None
        facts["account_frozen"] = bool(account.frozen) if account else False

        # ---- counter / history features --------------------------------
        failed_24h = self._count_recent("failed_logins", account_id, now, WINDOW_24H)
        failed_1h = self._count_recent("failed_logins", account_id, now, WINDOW_1H)
        facts["failed_logins_24h"] = failed_24h
        facts["failed_logins_1h"] = failed_1h
        facts["failed_logins_count"] = state.failed_logins.get(account_id or "", 0)

        outgoing_24h = self._count_recent_outgoing(account_id, now, WINDOW_24H)
        facts["outgoing_payments_24h"] = outgoing_24h
        facts["outgoing_payments_count"] = state.outgoing_payments.get(account_id or "", 0)

        sim_24h = self._count_recent("sim_swaps", account_id, now, WINDOW_24H)
        facts["sim_swaps_24h"] = sim_24h
        facts["sim_swaps_count"] = state.sim_swaps.get(account_id or "", 0)

        dev_24h = self._count_recent("device_changes", account_id, now, WINDOW_24H)
        facts["device_changes_24h"] = dev_24h
        facts["device_changes_count"] = state.device_changes.get(account_id or "", 0)

        reset_24h = self._count_recent("password_resets", account_id, now, WINDOW_24H)
        facts["password_resets_24h"] = reset_24h
        facts["password_resets_count"] = state.password_resets.get(account_id or "", 0)

        # minutes since previous events
        facts["minutes_since_last_login"] = self._minutes_since(state.last_login_at.get(account_id or ""), now)
        facts["minutes_since_last_transfer"] = self._minutes_since(state.last_transfer_at.get(account_id or ""), now)
        facts["minutes_since_last_event"] = self._minutes_since(state.last_event_at.get(account_id or ""), now)
        facts["elapsed_minutes"] = facts["minutes_since_last_event"]

        # ---- beneficiaries ------------------------------------------------
        facts["new_beneficiary"] = self._is_new_beneficiary(event, account_id)
        facts["is_new_beneficiary"] = facts["new_beneficiary"]
        facts["beneficiary_age_minutes"] = self._beneficiary_age(event, account_id)

        # ---- counterparties ------------------------------------------------
        counterparty = self._counterparty_id(event)
        facts["known_counterparty"] = self._is_known_counterparty(counterparty)
        facts["counterparty_seen"] = facts["known_counterparty"]
        facts["fraudulent_counterparty"] = (
            counterparty in state.fraudulent_counterparties if counterparty else False
        )
        facts["confirmed_fraud"] = (
            (account_id in state.confirmed_fraud_accounts) if account_id else False
        )

        # ---- aggregate amounts --------------------------------------------
        facts["max_transfer_amount"] = state.max_transfer.get(account_id or "")
        facts["max_txn_amount"] = state.max_txn.get(account_id or "")
        facts["transfer_sum_24h"] = self._sum_recent_transfers(account_id, now, WINDOW_24H)
        facts["txn_sum_24h"] = self._sum_recent_txns(account_id, now, WINDOW_24H)
        facts["previous_transfer_sum"] = facts["transfer_sum_24h"]
        facts["total_transfer_amount"] = facts["transfer_sum_24h"]

        if extra:
            facts.update(extra)

        return facts

    # ------------------------------------------------------------------
    # individual feature helpers
    # ------------------------------------------------------------------
    def _count_recent(
        self, counter: str, account_id: Optional[str], now: datetime, window: int
    ) -> int:
        state = self.state
        if not account_id:
            return 0
        key = f"{counter}|{account_id}"
        entries = state.event_by_type.get(
            {"failed_logins": "LOGIN", "sim_swaps": "SIM_SWAP", "device_changes": "DEVICE_CHANGE", "password_resets": "PASSWORD_RESET"}.get(counter, ""),
            [],
        )
        threshold = now - timedelta(minutes=window)
        count = 0
        for event in entries:
            if self._event_account(event) != account_id:
                continue
            ts = self._event_ts(event)
            if ts is None or ts < threshold or ts > now:
                continue
            if counter == "failed_logins" and event.get("result") not in (None, "failed", "failure", "FAIL"):
                continue
            count += 1
        return count

    def _count_recent_outgoing(
        self, account_id: Optional[str], now: datetime, window: int
    ) -> int:
        if not account_id:
            return 0
        threshold = now - timedelta(minutes=window)
        count = 0
        for event in self.state.history:
            if event.get("type") not in MONEY_OUT_TYPES:
                continue
            if self._event_account(event) != account_id:
                continue
            ts = self._event_ts(event)
            if ts is None or ts < threshold or ts > now:
                continue
            count += 1
        return count

    def _sum_recent_transfers(
        self, account_id: Optional[str], now: datetime, window: int
    ) -> Optional[float]:
        if not account_id:
            return None
        threshold = now - timedelta(minutes=window)
        total = 0.0
        seen = False
        for event in self.state.history:
            if event.get("type") not in TRANSFER_TYPES:
                continue
            if self._event_account(event) != account_id:
                continue
            ts = self._event_ts(event)
            if ts is None or ts < threshold or ts > now:
                continue
            amount = self._event_amount(event)
            if amount is None:
                continue
            total += amount
            seen = True
        return round(total, 2) if seen else None

    def _sum_recent_txns(
        self, account_id: Optional[str], now: datetime, window: int
    ) -> Optional[float]:
        if not account_id:
            return None
        threshold = now - timedelta(minutes=window)
        total = 0.0
        seen = False
        for event in self.state.history:
            if event.get("type") not in MONEY_OUT_TYPES:
                continue
            if self._event_account(event) != account_id:
                continue
            ts = self._event_ts(event)
            if ts is None or ts < threshold or ts > now:
                continue
            amount = self._event_amount(event)
            if amount is None:
                continue
            total += amount
            seen = True
        return round(total, 2) if seen else None

    @staticmethod
    def _minutes_since(previous: Optional[datetime], now: datetime) -> Optional[float]:
        if previous is None:
            return None
        delta = elapsed_minutes(now, previous)
        return round(delta, 2)

    def _beneficiary_key(self, event: Dict[str, Any], account_id: Optional[str]) -> Optional[str]:
        beneficiary = event.get("beneficiary_id") or event.get("payee_id")
        if isinstance(beneficiary, str) and beneficiary:
            return f"{account_id}|{beneficiary}"
        return None

    def _is_new_beneficiary(self, event: Dict[str, Any], account_id: Optional[str]) -> Optional[bool]:
        key = self._beneficiary_key(event, account_id)
        if key is None:
            return None
        registry = self.state.beneficiaries.get(account_id or "", {})
        if key in registry:
            return False
        # Not yet registered -> new unless the event itself is the add event.
        if event.get("type") == "BENEFICIARY_ADD":
            return True
        return True

    def _beneficiary_age(self, event: Dict[str, Any], account_id: Optional[str]) -> Optional[float]:
        key = self._beneficiary_key(event, account_id)
        if key is None:
            return None
        record = self.state.beneficiaries.get(account_id or "", {}).get(key)
        if record is None:
            return None
        now = self._event_ts(event) or datetime.now().astimezone()
        return round(elapsed_minutes(now, record.added_at), 2)

    def _counterparty_id(self, event: Dict[str, Any]) -> Optional[str]:
        for key in ("payee_id", "beneficiary_id", "counterparty_id", "merchant_id"):
            value = event.get(key)
            if isinstance(value, str) and value:
                return value
        return None

    def _is_known_counterparty(self, counterparty: Optional[str]) -> Optional[bool]:
        if counterparty is None:
            return None
        seen = self.state.counterparties.get(counterparty)
        if seen:
            return True
        if counterparty in self.state.fraudulent_counterparties:
            return True
        return False

    # ------------------------------------------------------------------
    # history updates
    # ------------------------------------------------------------------
    def record_event(self, event: Dict[str, Any], ts: Optional[datetime] = None) -> None:
        """Update the session history and the derived counters."""
        state = self.state
        account_id = self._event_account(event)
        etype = event.get("type")
        event_ts = ts or self._event_ts(event)
        amount = self._event_amount(event)

        # Store the event in the ordered history (and the per-type index).
        history_entry = dict(event)
        history_entry["_ts"] = event_ts
        state.record(history_entry)

        if event_ts is not None and account_id:
            state.last_event_at[account_id] = event_ts

        if etype == "LOGIN":
            if account_id:
                state.logins.setdefault(account_id, []).append(event)
                if event_ts is not None:
                    state.last_login_at[account_id] = event_ts
                if str(event.get("result", "success")).lower() in ("failed", "failure", "fail"):
                    state.failed_logins[account_id] = state.failed_logins.get(account_id, 0) + 1
            device = event.get("device_id")
            if account_id and isinstance(device, str):
                state.devices[account_id] = device

        elif etype == "SIM_SWAP":
            if account_id:
                state.sim_swaps[account_id] = state.sim_swaps.get(account_id, 0) + 1

        elif etype == "DEVICE_CHANGE":
            if account_id:
                state.device_changes[account_id] = state.device_changes.get(account_id, 0) + 1
                device = event.get("device_id")
                if isinstance(device, str):
                    state.devices[account_id] = device

        elif etype == "PASSWORD_RESET":
            if account_id:
                state.password_resets[account_id] = state.password_resets.get(account_id, 0) + 1

        elif etype == "BENEFICIARY_ADD":
            if account_id:
                key = self._beneficiary_key(event, account_id)
                if key:
                    registry = state.beneficiaries.setdefault(account_id, {})
                    registry[key] = _make_beneficiary(
                        key, event, event_ts, int(event.get("seq", 0) or 0)
                    )

        elif etype in MONEY_OUT_TYPES:
            if account_id:
                state.outgoing_payments[account_id] = state.outgoing_payments.get(account_id, 0) + 1
                if amount is not None:
                    if etype in TRANSFER_TYPES:
                        current = state.max_transfer.get(account_id)
                        state.max_transfer[account_id] = (
                            amount if current is None else max(current, amount)
                        )
                    current_txn = state.max_txn.get(account_id)
                    state.max_txn[account_id] = (
                        amount if current_txn is None else max(current_txn, amount)
                    )
                if event_ts is not None:
                    state.last_transfer_at[account_id] = event_ts
            counterparty = self._counterparty_id(event)
            if counterparty:
                seen = state.counterparties.setdefault(counterparty, [])
                if account_id and account_id not in seen:
                    seen.append(account_id)

        elif etype == "ANALYST_VERDICT":
            self._record_verdict(event)

    def _record_verdict(self, event: Dict[str, Any]) -> None:
        state = self.state
        verdict = str(event.get("verdict", "")).upper()
        account_id = self._event_account(event)
        counterparty = self._counterparty_id(event)
        if verdict == "FRAUD":
            if counterparty:
                state.fraudulent_counterparties.add(counterparty)
            if account_id:
                state.confirmed_fraud_accounts.add(account_id)


def _make_beneficiary(key: str, event: Dict[str, Any], ts: Optional[datetime], seq: int):
    from app.core.state import Beneficiary

    beneficiary_id = event.get("beneficiary_id") or event.get("payee_id") or key
    name = event.get("beneficiary_name") or event.get("payee_name") or ""
    return Beneficiary(
        beneficiary_id=str(beneficiary_id),
        name=str(name),
        added_at=ts or datetime.now().astimezone(),
        added_seq=seq,
        is_new=True,
    )

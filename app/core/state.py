"""Session state model.

Everything for one simulated banking night lives inside :class:`SessionState`.
No state is ever shared between sessions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from app.config import DEFAULT_HOLD_CAPACITY_PER_HOUR


@dataclass
class Account:
    """A single bank account within a session."""

    account_id: str
    customer_id: str
    balance: float = 0.0
    reserved: float = 0.0
    frozen: bool = False
    frozen_reason: Optional[str] = None
    frozen_at: Optional[datetime] = None

    @property
    def available(self) -> float:
        """Balance that can still be spent (balance minus held reservations)."""
        return round(self.balance - self.reserved, 2)

    def debit(self, amount: float) -> None:
        self.balance = round(self.balance - amount, 2)

    def credit(self, amount: float) -> None:
        self.balance = round(self.balance + amount, 2)

    def reserve(self, amount: float) -> None:
        self.reserved = round(self.reserved + amount, 2)

    def release(self, amount: float) -> None:
        self.reserved = round(max(0.0, self.reserved - amount), 2)

    def capture(self, amount: float) -> None:
        """Turn a reservation into a real debit."""
        self.release(amount)
        self.debit(amount)


@dataclass
class Beneficiary:
    beneficiary_id: str
    name: str
    added_at: datetime
    added_seq: int
    is_new: bool = True


@dataclass
class Hold:
    """A pending analyst review."""

    hold_id: str
    session_id: str
    account_id: str
    amount: float
    reason: str
    matched_rules: List[str]
    created_at: datetime
    created_seq: int
    event_type: str = "TRANSFER"
    channel: Optional[str] = None
    counterparty: Optional[str] = None
    resolved: bool = False
    verdict: Optional[str] = None
    balance_after: Optional[float] = None


@dataclass
class Ruleset:
    version: str = "1"
    default_decision: str = "APPROVE"
    default_reason: str = "NONE"
    default_freeze: bool = False
    rules: List[Dict[str, Any]] = field(default_factory=list)
    hold_capacity_per_hour: int = DEFAULT_HOLD_CAPACITY_PER_HOUR


@dataclass
class SessionState:
    """Isolated state for one ``session_id`` (one simulated night)."""

    session_id: str
    accounts: Dict[str, Account] = field(default_factory=dict)
    customers: Dict[str, str] = field(default_factory=dict)
    ruleset: Ruleset = field(default_factory=Ruleset)

    # Ordering / idempotency
    next_seq: int = 1
    last_processed_seq: int = 0
    processed: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    buffer: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    abandoned_seqs: Set[int] = field(default_factory=set)

    # History
    history: List[Dict[str, Any]] = field(default_factory=list)
    event_by_type: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)

    # Features
    failed_logins: Dict[str, int] = field(default_factory=dict)
    outgoing_payments: Dict[str, int] = field(default_factory=dict)
    sim_swaps: Dict[str, int] = field(default_factory=dict)
    device_changes: Dict[str, int] = field(default_factory=dict)
    password_resets: Dict[str, int] = field(default_factory=dict)
    logins: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)
    beneficiaries: Dict[str, Dict[str, Beneficiary]] = field(default_factory=dict)
    counterparties: Dict[str, List[str]] = field(default_factory=dict)
    fraudulent_counterparties: Set[str] = field(default_factory=set)
    confirmed_fraud_accounts: Set[str] = field(default_factory=set)
    transfer_totals: Dict[str, float] = field(default_factory=dict)
    txn_totals: Dict[str, float] = field(default_factory=dict)
    max_transfer: Dict[str, float] = field(default_factory=dict)
    max_txn: Dict[str, float] = field(default_factory=dict)
    last_event_at: Dict[str, datetime] = field(default_factory=dict)
    last_login_at: Dict[str, datetime] = field(default_factory=dict)
    last_transfer_at: Dict[str, datetime] = field(default_factory=dict)
    devices: Dict[str, str] = field(default_factory=dict)
    customer_accounts: Dict[str, List[str]] = field(default_factory=dict)

    # Holds / analysts
    holds: Dict[str, Hold] = field(default_factory=dict)
    hold_counter: int = 0
    holds_by_hour: Dict[str, int] = field(default_factory=dict)

    # Freezes
    frozen_accounts: Set[str] = field(default_factory=set)

    def get_account(self, account_id: str) -> Optional[Account]:
        return self.accounts.get(account_id)

    def record(self, event: Dict[str, Any]) -> None:
        """Append an event to the ordered history and per-type index."""
        self.history.append(event)
        etype = event.get("type")
        self.event_by_type.setdefault(etype, []).append(event)

    def customer_of(self, account_id: str) -> Optional[str]:
        account = self.accounts.get(account_id)
        return account.customer_id if account else None

    def accounts_for_customer(self, customer_id: str) -> List[str]:
        return list(self.customer_accounts.get(customer_id, []))

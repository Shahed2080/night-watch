"""Banking ledger.

Owns account balances, reservations and internal transfer credits.  The ledger
never decides policy - the decision engine calls into it after a decision has
been reached.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.core.state import Account, SessionState


class Ledger:
    """Balance and reservation operations for one session."""

    def __init__(self, state: SessionState) -> None:
        self.state = state

    # ------------------------------------------------------------------
    # account access
    # ------------------------------------------------------------------
    def get_account(self, account_id: str) -> Optional[Account]:
        return self.state.get_account(account_id)

    def available(self, account_id: str) -> Optional[float]:
        account = self.get_account(account_id)
        return account.available if account else None

    def balance(self, account_id: str) -> Optional[float]:
        account = self.get_account(account_id)
        return account.balance if account else None

    def has_funds(self, account_id: str, amount: float) -> bool:
        account = self.get_account(account_id)
        if account is None:
            return False
        return account.available + 1e-9 >= amount

    # ------------------------------------------------------------------
    # money movements
    # ------------------------------------------------------------------
    def credit(self, account_id: str, amount: float) -> None:
        """Credit money into an account (balance increases)."""
        account = self.get_account(account_id)
        if account is None:
            return
        account.credit(amount)

    def debit(self, account_id: str, amount: float) -> None:
        """Apply an approved outgoing amount."""
        account = self.get_account(account_id)
        if account is None:
            return
        account.debit(amount)

    def reserve(self, account_id: str, amount: float) -> None:
        """Hold an amount without removing it from the balance."""
        account = self.get_account(account_id)
        if account is None:
            return
        account.reserve(amount)

    def release(self, account_id: str, amount: float) -> None:
        """Release a reservation (fraud verdict)."""
        account = self.get_account(account_id)
        if account is None:
            return
        account.release(amount)

    def capture(self, account_id: str, amount: float) -> None:
        """Capture a reservation (legitimate verdict)."""
        account = self.get_account(account_id)
        if account is None:
            return
        account.capture(amount)

    # ------------------------------------------------------------------
    # internal transfers
    # ------------------------------------------------------------------
    @staticmethod
    def internal_transfer(event: Dict[str, Any]) -> Optional[str]:
        """Return the receiver account for an INTERNAL transfer."""
        transfer_type = str(event.get("transfer_type") or event.get("type_detail") or "").upper()
        if transfer_type != "INTERNAL":
            return None
        for key in ("to_account_id", "receiver_account_id", "receiver_id", "to_account"):
            value = event.get(key)
            if isinstance(value, str) and value:
                return value
        return None

    def credit_internal_receiver(self, event: Dict[str, Any], amount: float) -> Optional[str]:
        """Credit the receiver of an internal transfer, if it applies."""
        receiver = self.internal_transfer(event)
        if receiver is None:
            return None
        if receiver not in self.state.accounts:
            return None
        self.credit(receiver, amount)
        return receiver

    def balance_snapshot(self, account_id: str) -> Optional[float]:
        return self.balance(account_id)

    def account_states(self) -> Dict[str, Dict[str, Any]]:
        """Debug snapshot of every account."""
        out: Dict[str, Dict[str, Any]] = {}
        for account_id, account in self.state.accounts.items():
            out[account_id] = {
                "balance": account.balance,
                "reserved": account.reserved,
                "available": account.available,
                "frozen": account.frozen,
            }
        return out

    def all_accounts(self) -> List[str]:
        return list(self.state.accounts)

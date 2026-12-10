"""Account freeze manager.

A freeze is triggered when a DECLINE decision comes from a rule that requests
freezing.  While an account is frozen:

* all outgoing money is declined,
* incoming credits are still accepted,
* the freeze stays active until the end of the night (the session ends).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from app.core.state import SessionState


class FreezeManager:
    """Tracks frozen accounts for one session."""

    def __init__(self, state: SessionState) -> None:
        self.state = state

    def is_frozen(self, account_id: Optional[str]) -> bool:
        if not account_id:
            return False
        account = self.state.get_account(account_id)
        return bool(account.frozen) if account else account_id in self.state.frozen_accounts

    def freeze(self, account_id: str, reason: str, ts: Optional[datetime] = None) -> bool:
        """Freeze an account.  Returns True if the state changed."""
        account = self.state.get_account(account_id)
        if account is None:
            return False
        if account.frozen:
            return False
        account.frozen = True
        account.frozen_reason = reason
        account.frozen_at = ts
        self.state.frozen_accounts.add(account_id)
        return True

    def frozen_accounts(self) -> List[str]:
        return sorted(self.state.frozen_accounts)

    def freeze_reason(self, account_id: str) -> Optional[str]:
        account = self.state.get_account(account_id)
        return account.frozen_reason if account else None

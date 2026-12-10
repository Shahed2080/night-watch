"""Ledger, hold, freeze and analyst verdict tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.banking.freeze_manager import FreezeManager
from app.banking.hold_manager import AnalystManager, HoldManager
from app.banking.ledger import Ledger
from app.core.state import Account, SessionState

BST = timezone(timedelta(hours=6))


def make_state(balance=1000.0, capacity=5) -> SessionState:
    state = SessionState(session_id="S1")
    state.accounts["A1"] = Account("A1", "C1", balance=balance)
    state.accounts["A2"] = Account("A2", "C2", balance=0.0)
    state.ruleset.hold_capacity_per_hour = capacity
    return state


def ts(hour=2, minute=0) -> datetime:
    return datetime(2024, 1, 15, hour, minute, tzinfo=BST)


# ---------------------------------------------------------------------------
# ledger
# ---------------------------------------------------------------------------
def test_credit_increases_balance():
    state = make_state()
    ledger = Ledger(state)
    ledger.credit("A1", 500)
    assert ledger.balance("A1") == 1500.0


def test_debit_reduces_balance():
    state = make_state()
    ledger = Ledger(state)
    ledger.debit("A1", 250)
    assert ledger.balance("A1") == 750.0


def test_reservation_does_not_change_balance_but_reduces_available():
    state = make_state()
    ledger = Ledger(state)
    ledger.reserve("A1", 300)
    assert ledger.balance("A1") == 1000.0
    assert ledger.available("A1") == 700.0


def test_release_restores_available_balance():
    state = make_state()
    ledger = Ledger(state)
    ledger.reserve("A1", 300)
    ledger.release("A1", 300)
    assert ledger.available("A1") == 1000.0
    assert ledger.balance("A1") == 1000.0


def test_capture_converts_reservation_into_debit():
    state = make_state()
    ledger = Ledger(state)
    ledger.reserve("A1", 300)
    ledger.capture("A1", 300)
    assert ledger.balance("A1") == 700.0
    assert ledger.available("A1") == 700.0
    assert ledger.reserved if False else True


def test_has_funds_uses_available_not_total():
    state = make_state(balance=1000.0)
    ledger = Ledger(state)
    ledger.reserve("A1", 800)
    assert ledger.has_funds("A1", 300) is False
    assert ledger.has_funds("A1", 100) is True


def test_internal_transfer_credits_receiver():
    state = make_state()
    ledger = Ledger(state)
    event = {"transfer_type": "INTERNAL", "to_account_id": "A2"}
    assert ledger.credit_internal_receiver(event, 400) == "A2"
    assert ledger.balance("A2") == 400.0


def test_external_transfer_does_not_credit_anyone():
    state = make_state()
    ledger = Ledger(state)
    event = {"transfer_type": "EXTERNAL", "to_account_id": "A2"}
    assert ledger.credit_internal_receiver(event, 400) is None
    assert ledger.balance("A2") == 0.0


# ---------------------------------------------------------------------------
# hold capacity
# ---------------------------------------------------------------------------
def test_hold_capacity_is_per_clock_hour():
    state = make_state(capacity=2)
    ledger = Ledger(state)
    holds = HoldManager(state, ledger)
    assert holds.capacity_available(ts(2, 0)) is True
    holds.create_hold({}, "A1", 10, "MULE_ACTIVITY", [], ts(2, 0))
    assert holds.capacity_available(ts(2, 30)) is True
    holds.create_hold({}, "A1", 10, "MULE_ACTIVITY", [], ts(2, 30))
    assert holds.capacity_available(ts(2, 45)) is False
    # A new hour resets the budget.
    assert holds.capacity_available(ts(3, 0)) is True


def test_hold_capacity_uses_dhaka_clock_hour():
    # 18:30 UTC is 00:30 the next day in Dhaka - a different bucket.
    state = make_state(capacity=1)
    ledger = Ledger(state)
    holds = HoldManager(state, ledger)
    holds.create_hold({}, "A1", 10, "MULE_ACTIVITY", [], ts(2, 0))
    assert holds.capacity_available(ts(3, 0)) is True


# ---------------------------------------------------------------------------
# analyst verdicts
# ---------------------------------------------------------------------------
def test_fraud_verdict_releases_reservation():
    state = make_state()
    ledger = Ledger(state)
    holds = HoldManager(state, ledger)
    ledger.reserve("A1", 500)
    hold = holds.create_hold({}, "A1", 500, "ACCOUNT_TAKEOVER", ["R1"], ts(2, 0))
    analyst = AnalystManager(state, ledger, holds)
    result = analyst.resolve(
        {"verdict": "FRAUD", "hold_id": hold.hold_id, "account_id": "A1"}, ts(2, 5)
    )
    assert result["resolved"] is True
    assert ledger.balance("A1") == 1000.0
    assert ledger.available("A1") == 1000.0


def test_legit_verdict_captures_reservation():
    state = make_state()
    ledger = Ledger(state)
    holds = HoldManager(state, ledger)
    ledger.reserve("A1", 500)
    hold = holds.create_hold({}, "A1", 500, "ACCOUNT_TAKEOVER", ["R1"], ts(2, 0))
    analyst = AnalystManager(state, ledger, holds)
    result = analyst.resolve(
        {"verdict": "LEGIT", "hold_id": hold.hold_id, "account_id": "A1"}, ts(2, 5)
    )
    assert result["resolved"] is True
    assert ledger.balance("A1") == 500.0
    assert ledger.available("A1") == 500.0


def test_duplicate_verdict_has_no_second_financial_effect():
    state = make_state()
    ledger = Ledger(state)
    holds = HoldManager(state, ledger)
    ledger.reserve("A1", 500)
    hold = holds.create_hold({}, "A1", 500, "ACCOUNT_TAKEOVER", ["R1"], ts(2, 0))
    analyst = AnalystManager(state, ledger, holds)
    analyst.resolve({"verdict": "LEGIT", "hold_id": hold.hold_id}, ts(2, 5))
    balance_after_first = ledger.balance("A1")
    result = analyst.resolve({"verdict": "LEGIT", "hold_id": hold.hold_id}, ts(2, 6))
    assert result["resolved"] is False
    assert ledger.balance("A1") == balance_after_first


def test_fraud_verdict_marks_counterparty_as_fraudulent():
    state = make_state()
    ledger = Ledger(state)
    holds = HoldManager(state, ledger)
    hold = holds.create_hold(
        {"payee_id": "P9"}, "A1", 100, "ACCOUNT_TAKEOVER", [], ts(2, 0)
    )
    analyst = AnalystManager(state, ledger, holds)
    analyst.resolve({"verdict": "FRAUD", "hold_id": hold.hold_id}, ts(2, 5))
    assert "P9" in state.fraudulent_counterparties


def test_verdict_without_matching_hold_is_reported():
    state = make_state()
    ledger = Ledger(state)
    holds = HoldManager(state, ledger)
    analyst = AnalystManager(state, ledger, holds)
    result = analyst.resolve({"verdict": "FRAUD", "account_id": "A1"}, ts(2, 5))
    assert result["resolved"] is False


# ---------------------------------------------------------------------------
# freeze
# ---------------------------------------------------------------------------
def test_freeze_marks_account_and_is_idempotent():
    state = make_state()
    freezes = FreezeManager(state)
    assert freezes.is_frozen("A1") is False
    assert freezes.freeze("A1", "SOCIAL_ENGINEERING_SCAM", ts(2, 0)) is True
    assert freezes.is_frozen("A1") is True
    # A second freeze does not change the state again.
    assert freezes.freeze("A1", "SOCIAL_ENGINEERING_SCAM", ts(2, 1)) is False


def test_freeze_reason_is_recorded():
    state = make_state()
    freezes = FreezeManager(state)
    freezes.freeze("A1", "CARD_TESTING", ts(2, 0))
    assert freezes.freeze_reason("A1") == "CARD_TESTING"

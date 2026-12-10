"""Feature engine tests: historical counters, windows and beneficiaries."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.core.state import Account, SessionState
from app.engine.feature_engine import FeatureEngine

BST = timezone(timedelta(hours=6))


def ts(hour=2, minute=0, day=15) -> datetime:
    return datetime(2024, 1, day, hour, minute, tzinfo=BST)


def make_state() -> SessionState:
    state = SessionState(session_id="S1")
    state.accounts["A1"] = Account("A1", "C1", balance=100000)
    return state


@pytest.fixture()
def feature_engine():
    state = make_state()
    return FeatureEngine(state), state


def test_failed_logins_counted_only_for_failures(feature_engine):
    engine, state = feature_engine
    engine.record_event({"type": "LOGIN", "account_id": "A1", "result": "failed"}, ts(2, 0))
    engine.record_event({"type": "LOGIN", "account_id": "A1", "result": "failed"}, ts(2, 1))
    engine.record_event({"type": "LOGIN", "account_id": "A1", "result": "success"}, ts(2, 2))
    facts = engine.build_facts(
        {"type": "TRANSFER", "account_id": "A1", "amount": 10, "ts": "2024-01-15T02:03:00+06:00"}
    )
    assert facts["failed_logins_count"] == 2
    assert facts["failed_logins_24h"] == 2


def test_failed_logins_outside_window_are_excluded(feature_engine):
    engine, state = feature_engine
    engine.record_event({"type": "LOGIN", "account_id": "A1", "result": "failed"}, ts(2, 0))
    # 30 hours later - outside the 24 hour window.
    engine.record_event(
        {"type": "LOGIN", "account_id": "A1", "result": "failed"},
        ts(2, 0, day=16),
    )
    facts = engine.build_facts(
        {"type": "TRANSFER", "account_id": "A1", "amount": 10, "ts": "2024-01-16T02:05:00+06:00"}
    )
    assert facts["failed_logins_count"] == 2
    assert facts["failed_logins_24h"] == 1


def test_sim_swaps_device_changes_and_password_resets_counted(feature_engine):
    engine, state = feature_engine
    engine.record_event({"type": "SIM_SWAP", "account_id": "A1"}, ts(2, 0))
    engine.record_event({"type": "SIM_SWAP", "account_id": "A1"}, ts(2, 1))
    engine.record_event({"type": "DEVICE_CHANGE", "account_id": "A1"}, ts(2, 2))
    engine.record_event({"type": "PASSWORD_RESET", "account_id": "A1"}, ts(2, 3))
    facts = engine.build_facts(
        {"type": "TRANSFER", "account_id": "A1", "amount": 10, "ts": "2024-01-15T02:04:00+06:00"}
    )
    assert facts["sim_swaps_24h"] == 2
    assert facts["device_changes_24h"] == 1
    assert facts["password_resets_24h"] == 1


def test_outgoing_payments_counted(feature_engine):
    engine, state = feature_engine
    engine.record_event(
        {"type": "TRANSFER", "account_id": "A1", "amount": 100}, ts(2, 0)
    )
    engine.record_event(
        {"type": "CARD_TXN", "account_id": "A1", "amount": 50}, ts(2, 1)
    )
    facts = engine.build_facts(
        {"type": "TRANSFER", "account_id": "A1", "amount": 10, "ts": "2024-01-15T02:02:00+06:00"}
    )
    assert facts["outgoing_payments_24h"] == 2
    assert facts["outgoing_payments_count"] == 2


def test_historical_maximum_is_tracked(feature_engine):
    engine, state = feature_engine
    engine.record_event(
        {"type": "TRANSFER", "account_id": "A1", "amount": 500}, ts(2, 0)
    )
    engine.record_event(
        {"type": "TRANSFER", "account_id": "A1", "amount": 200}, ts(2, 1)
    )
    facts = engine.build_facts(
        {"type": "TRANSFER", "account_id": "A1", "amount": 10, "ts": "2024-01-15T02:02:00+06:00"}
    )
    assert facts["max_transfer_amount"] == 500
    assert facts["max_txn_amount"] == 500


def test_minutes_since_last_login(feature_engine):
    engine, state = feature_engine
    engine.record_event(
        {"type": "LOGIN", "account_id": "A1", "result": "success"}, ts(2, 0)
    )
    facts = engine.build_facts(
        {"type": "TRANSFER", "account_id": "A1", "amount": 10, "ts": "2024-01-15T02:30:00+06:00"}
    )
    assert facts["minutes_since_last_login"] == 30.0


def test_missing_feature_is_none_not_zero(feature_engine):
    engine, state = feature_engine
    facts = engine.build_facts(
        {"type": "TRANSFER", "account_id": "A1", "amount": 10, "ts": "2024-01-15T02:02:00+06:00"}
    )
    # No login has happened yet.
    assert facts["minutes_since_last_login"] is None
    # No transfer has happened yet.
    assert facts["max_transfer_amount"] is None
    assert facts["transfer_sum_24h"] is None


def test_new_beneficiary_detection(feature_engine):
    engine, state = feature_engine
    facts = engine.build_facts(
        {
            "type": "TRANSFER",
            "account_id": "A1",
            "amount": 10,
            "beneficiary_id": "B1",
            "ts": "2024-01-15T02:00:00+06:00",
        }
    )
    assert facts["new_beneficiary"] is True

    engine.record_event(
        {
            "type": "BENEFICIARY_ADD",
            "account_id": "A1",
            "beneficiary_id": "B1",
            "beneficiary_name": "Known",
        },
        ts(2, 1),
    )
    facts = engine.build_facts(
        {
            "type": "TRANSFER",
            "account_id": "A1",
            "amount": 10,
            "beneficiary_id": "B1",
            "ts": "2024-01-15T02:02:00+06:00",
        }
    )
    assert facts["new_beneficiary"] is False


def test_known_counterparty_detection(feature_engine):
    engine, state = feature_engine
    facts = engine.build_facts(
        {
            "type": "TRANSFER",
            "account_id": "A1",
            "amount": 10,
            "payee_id": "P1",
            "ts": "2024-01-15T02:00:00+06:00",
        }
    )
    assert facts["known_counterparty"] is False

    engine.record_event(
        {"type": "TRANSFER", "account_id": "A1", "amount": 10, "payee_id": "P1"},
        ts(2, 1),
    )
    facts = engine.build_facts(
        {
            "type": "TRANSFER",
            "account_id": "A1",
            "amount": 10,
            "payee_id": "P1",
            "ts": "2024-01-15T02:02:00+06:00",
        }
    )
    assert facts["known_counterparty"] is True


def test_event_level_facts_are_exposed(feature_engine):
    engine, state = feature_engine
    facts = engine.build_facts(
        {
            "type": "CARD_TXN",
            "account_id": "A1",
            "amount": 250,
            "channel": "POS",
            "merchant_category": "gambling",
            "ts": "2024-01-15T02:00:00+06:00",
        }
    )
    assert facts["event_type"] == "CARD_TXN"
    assert facts["amount"] == 250.0
    assert facts["channel"] == "POS"
    assert facts["merchant_category"] == "gambling"
    assert facts["hour_bst"] == 2
    assert facts["direction"] == "OUT"


def test_incoming_credit_direction(feature_engine):
    engine, state = feature_engine
    facts = engine.build_facts(
        {
            "type": "SALARY_CREDIT",
            "account_id": "A1",
            "amount": 250,
            "ts": "2024-01-15T02:00:00+06:00",
        }
    )
    assert facts["direction"] == "IN"

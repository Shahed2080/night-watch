"""Decision pipeline tests: the seven steps in their documented order."""

from __future__ import annotations

import httpx
import pytest

from app.main import create_app


def event(seq, etype, ts="2024-01-15T02:00:00+06:00", **extra):
    payload = {
        "session_id": "S1",
        "seq": seq,
        "type": etype,
        "ts": ts,
        "received_at": ts,
    }
    payload.update(extra)
    return payload


RULES = {
    "version": "1",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R_FREEZE",
            "priority": 10,
            "enabled": True,
            "text": (
                'when beneficiary name contains any of "casino" '
                "then DECLINE with reason SOCIAL_ENGINEERING_SCAM and freeze"
            ),
        },
        {
            "id": "R_BIG",
            "priority": 20,
            "enabled": True,
            "text": (
                "when amount is greater than 50000 "
                "then HOLD with reason SOCIAL_ENGINEERING_SCAM and stop"
            ),
        },
    ],
}


@pytest.fixture()
def client():
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def start(client, balance=200000, capacity=5, rules=None):
    return await client.post(
        "/decide",
        json=event(
            1,
            "SESSION_START",
            accounts={
                "ACC1": {"customer_id": "C1", "opening_balance": balance},
                "ACC2": {"customer_id": "C2", "opening_balance": 100000},
            },
            rules=rules if rules is not None else RULES,
            hold_capacity_per_hour=capacity,
        ),
    )


# ---------------------------------------------------------------------------
# step 1 - automatic credits
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_incoming_credit_is_approved_without_rule_evaluation(client):
    await start(client)
    response = await client.post(
        "/decide",
        json=event(2, "SALARY_CREDIT", account_id="ACC1", amount=50000),
    )
    body = response.json()
    assert body["decision"] == "APPROVE"
    assert body["matched_rules"] == []
    assert body["balance_after"] == 250000


@pytest.mark.asyncio
async def test_remittance_is_approved_without_rule_evaluation(client):
    await start(client)
    response = await client.post(
        "/decide",
        json=event(2, "REMITTANCE_IN", account_id="ACC1", amount=5000),
    )
    assert response.json()["decision"] == "APPROVE"
    assert response.json()["matched_rules"] == []


# ---------------------------------------------------------------------------
# step 2 - frozen account
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_frozen_account_declines_outgoing_but_accepts_incoming(client):
    await start(client)
    await client.post(
        "/decide",
        json=event(
            2,
            "TRANSFER",
            account_id="ACC1",
            amount=100,
            beneficiary_id="B1",
            beneficiary_name="Total Casino Betting",
        ),
    )
    outgoing = await client.post(
        "/decide", json=event(3, "TRANSFER", account_id="ACC1", amount=100)
    )
    assert outgoing.json()["decision"] == "DECLINE"
    assert "ACCOUNT_FROZEN" in outgoing.json()["reason_codes"]

    incoming = await client.post(
        "/decide", json=event(4, "SALARY_CREDIT", account_id="ACC1", amount=1000)
    )
    assert incoming.json()["decision"] == "APPROVE"


# ---------------------------------------------------------------------------
# step 3 - insufficient funds
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_insufficient_funds_declines_before_rules_run(client):
    await start(client, balance=100)
    response = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=50000)
    )
    body = response.json()
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert body["matched_rules"] == []
    assert body["balance_after"] == 100


@pytest.mark.asyncio
async def test_reserved_amount_is_not_spendable(client):
    await start(client, balance=100000)
    await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=60000)
    )
    # 100000 - 60000 reserved leaves 40000 available.
    response = await client.post(
        "/decide", json=event(3, "TRANSFER", account_id="ACC1", amount=50000)
    )
    assert response.json()["decision"] == "DECLINE"
    assert response.json()["reason_codes"] == ["INSUFFICIENT_FUNDS"]


# ---------------------------------------------------------------------------
# step 4 - rule engine
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_matching_rule_sets_decision_and_reason(client):
    await start(client)
    response = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=60000)
    )
    body = response.json()
    assert body["decision"] == "HOLD"
    assert body["matched_rules"] == ["R_BIG"]
    assert "SOCIAL_ENGINEERING_SCAM" in body["reason_codes"]


@pytest.mark.asyncio
async def test_no_matching_rule_uses_the_default(client):
    await start(client)
    response = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=100)
    )
    body = response.json()
    assert body["decision"] == "APPROVE"
    assert body["matched_rules"] == []
    assert body["reason_codes"] == ["NONE"]


@pytest.mark.asyncio
async def test_rules_update_changes_behaviour(client):
    await start(client)
    await client.post(
        "/decide",
        json=event(
            2,
            "RULES_UPDATE",
            rules={
                "version": "2",
                "default": {"decision": "DECLINE", "reason": "MULE_ACTIVITY"},
                "rules": [],
            },
        ),
    )
    response = await client.post(
        "/decide", json=event(3, "TRANSFER", account_id="ACC1", amount=100)
    )
    body = response.json()
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["MULE_ACTIVITY"]


# ---------------------------------------------------------------------------
# step 5 - hold capacity
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_hold_capacity_exceeded_converts_hold_to_approve(client):
    await start(client, capacity=1)
    first = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=60000)
    )
    assert first.json()["decision"] == "HOLD"

    second = await client.post(
        "/decide", json=event(3, "TRANSFER", account_id="ACC2", amount=60000)
    )
    body = second.json()
    assert body["decision"] == "APPROVE"
    assert "HOLD_CAPACITY_EXCEEDED" in body["reason_codes"]
    # The matched rules are preserved.
    assert body["matched_rules"] == ["R_BIG"]


@pytest.mark.asyncio
async def test_hold_capacity_resets_in_the_next_clock_hour(client):
    await start(client, capacity=1)
    first = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=60000)
    )
    assert first.json()["decision"] == "HOLD"

    second = await client.post(
        "/decide",
        json=event(
            3,
            "TRANSFER",
            ts="2024-01-15T03:05:00+06:00",
            account_id="ACC2",
            amount=60000,
        ),
    )
    assert second.json()["decision"] == "HOLD"


# ---------------------------------------------------------------------------
# step 6 - freeze
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_freeze_requested_by_a_decline_rule(client):
    await start(client)
    response = await client.post(
        "/decide",
        json=event(
            2,
            "TRANSFER",
            account_id="ACC1",
            amount=100,
            beneficiary_id="B1",
            beneficiary_name="Total Casino Betting",
        ),
    )
    body = response.json()
    assert body["decision"] == "DECLINE"
    assert "ACCOUNT_FROZEN" in body["actions"]
    # A declined transaction does not change the balance.
    assert body["balance_after"] == 200000


# ---------------------------------------------------------------------------
# step 7 - ledger effects
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_approve_debits_the_amount(client):
    await start(client)
    response = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=1000)
    )
    assert response.json()["balance_after"] == 199000


@pytest.mark.asyncio
async def test_hold_reserves_without_debiting(client):
    await start(client)
    response = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=60000)
    )
    assert response.json()["balance_after"] == 200000


@pytest.mark.asyncio
async def test_approved_internal_transfer_credits_the_receiver(client):
    await start(client)
    response = await client.post(
        "/decide",
        json=event(
            2,
            "TRANSFER",
            account_id="ACC1",
            amount=5000,
            transfer_type="INTERNAL",
            to_account_id="ACC2",
        ),
    )
    body = response.json()
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 195000
    assert "RECEIVER_CREDITED" in body["actions"]

    # The receiver saw the credit.
    receiver = await client.post(
        "/decide", json=event(3, "TRANSFER", account_id="ACC2", amount=1)
    )
    assert receiver.json()["balance_after"] == 104999


# ---------------------------------------------------------------------------
# analyst verdicts
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_legit_verdict_captures_the_reservation(client):
    await start(client)
    await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=60000)
    )
    await client.post(
        "/decide",
        json=event(
            3,
            "ANALYST_VERDICT",
            account_id="ACC1",
            verdict="LEGIT",
            amount=60000,
        ),
    )
    response = await client.post(
        "/decide", json=event(4, "TRANSFER", account_id="ACC1", amount=0)
    )
    assert response.json()["balance_after"] == 140000


@pytest.mark.asyncio
async def test_fraud_verdict_releases_the_reservation(client):
    await start(client)
    await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=60000)
    )
    await client.post(
        "/decide",
        json=event(
            3,
            "ANALYST_VERDICT",
            account_id="ACC1",
            verdict="FRAUD",
            amount=60000,
        ),
    )
    response = await client.post(
        "/decide", json=event(4, "TRANSFER", account_id="ACC1", amount=0)
    )
    assert response.json()["balance_after"] == 200000


# ---------------------------------------------------------------------------
# facts exposure
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_facts_include_null_for_missing_values(client):
    await start(client)
    response = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=100)
    )
    facts = response.json()["facts"]
    assert facts["amount"] == 100.0
    assert facts["event_type"] == "TRANSFER"
    # No device has been seen, so the fact is null rather than a guess.
    assert "device_id" in facts
    assert facts["device_id"] is None


@pytest.mark.asyncio
async def test_explanation_is_present_and_mentions_the_decision(client):
    await start(client)
    response = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=100)
    )
    explanation = response.json()["explanation"]
    assert isinstance(explanation, str)
    assert "APPROVE" in explanation

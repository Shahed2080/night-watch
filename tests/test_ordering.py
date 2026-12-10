"""Event ordering, idempotency and concurrency tests."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.main import create_app


def event(seq, etype="TRANSFER", ts="2024-01-15T02:00:00+06:00", session="S1", **extra):
    payload = {
        "session_id": session,
        "seq": seq,
        "type": etype,
        "ts": ts,
        "received_at": ts,
    }
    payload.update(extra)
    return payload


def session_start(seq=1, session="S1", balance=100000, **extra):
    return event(
        seq,
        "SESSION_START",
        session=session,
        accounts={"ACC1": {"customer_id": "C1", "opening_balance": balance}},
        rules={"version": "1", "default": {"decision": "APPROVE"}, "rules": []},
        **extra,
    )


@pytest.fixture()
def client():
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


# ---------------------------------------------------------------------------
# idempotency
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_duplicate_returns_identical_response(client):
    await client.post("/decide", json=session_start())
    payload = event(2, account_id="ACC1", amount=100)
    first = await client.post("/decide", json=payload)
    second = await client.post("/decide", json=payload)
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()


@pytest.mark.asyncio
async def test_duplicate_does_not_apply_financial_effect_twice(client):
    await client.post("/decide", json=session_start())
    payload = event(2, account_id="ACC1", amount=100)
    await client.post("/decide", json=payload)
    await client.post("/decide", json=payload)
    response = await client.post("/decide", json=event(3, account_id="ACC1", amount=1))
    assert response.json()["balance_after"] == 100000 - 100 - 1


@pytest.mark.asyncio
async def test_same_seq_different_payload_returns_payload_mismatch(client):
    await client.post("/decide", json=session_start())
    await client.post("/decide", json=event(2, account_id="ACC1", amount=100))
    response = await client.post(
        "/decide", json=event(2, account_id="ACC1", amount=999)
    )
    assert response.status_code == 409
    assert response.json()["error"] == "PAYLOAD_MISMATCH"


# ---------------------------------------------------------------------------
# ordering
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_out_of_order_event_waits_for_predecessor(client):
    await client.post("/decide", json=session_start())
    follower = asyncio.create_task(
        client.post("/decide", json=event(3, account_id="ACC1", amount=100))
    )
    await asyncio.sleep(0.05)
    predecessor = await client.post(
        "/decide", json=event(2, "LOGIN", account_id="ACC1")
    )
    assert predecessor.status_code == 200
    result = await follower
    assert result.status_code == 200
    assert result.json()["balance_after"] == 99900


@pytest.mark.asyncio
async def test_events_are_processed_in_seq_order_not_arrival_order(client):
    await client.post("/decide", json=session_start())
    await client.post("/decide", json=event(2, "LOGIN", account_id="ACC1"))
    response = await client.post(
        "/decide", json=event(3, account_id="ACC1", amount=500)
    )
    assert response.json()["balance_after"] == 99500


@pytest.mark.asyncio
async def test_seq_is_authoritative_not_timestamp(client):
    await client.post("/decide", json=session_start())
    # A later seq carries an earlier ts - order still follows seq.
    await client.post(
        "/decide",
        json=event(2, "LOGIN", ts="2024-01-15T05:00:00+06:00", account_id="ACC1"),
    )
    response = await client.post(
        "/decide",
        json=event(3, ts="2024-01-15T01:00:00+06:00", account_id="ACC1", amount=10),
    )
    assert response.status_code == 200
    assert response.json()["balance_after"] == 99990


@pytest.mark.asyncio
async def test_session_start_resets_an_existing_session(client):
    await client.post("/decide", json=session_start(balance=100000))
    await client.post("/decide", json=event(2, account_id="ACC1", amount=100))
    # A new night on the same session id starts clean.
    response = await client.post("/decide", json=session_start(balance=5000))
    assert response.status_code == 200
    response = await client.post(
        "/decide", json=event(2, account_id="ACC1", amount=100)
    )
    assert response.json()["balance_after"] == 4900


# ---------------------------------------------------------------------------
# session isolation
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sessions_do_not_share_state(client):
    await client.post("/decide", json=session_start(session="S1", balance=100000))
    await client.post("/decide", json=session_start(session="S2", balance=50))
    await client.post("/decide", json=event(2, session="S1", account_id="ACC1", amount=10))
    response = await client.post(
        "/decide", json=event(2, session="S2", account_id="ACC1", amount=10)
    )
    assert response.json()["balance_after"] == 40


# ---------------------------------------------------------------------------
# concurrency
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_thirty_concurrent_duplicates_are_idempotent(client):
    await client.post("/decide", json=session_start())
    payload = event(2, account_id="ACC1", amount=100)
    responses = await asyncio.gather(
        *[client.post("/decide", json=payload) for _ in range(30)]
    )
    assert all(r.status_code == 200 for r in responses)
    bodies = {r.json()["balance_after"] for r in responses}
    assert bodies == {99900}


@pytest.mark.asyncio
async def test_concurrent_burst_is_applied_exactly_once_per_event(client):
    await client.post("/decide", json=session_start())
    payloads = [
        event(2 + i, account_id="ACC1", amount=10) for i in range(30)
    ]
    responses = await asyncio.gather(
        *[client.post("/decide", json=payload) for payload in payloads]
    )
    assert all(r.status_code == 200 for r in responses)
    final = await client.post(
        "/decide", json=event(32, account_id="ACC1", amount=0)
    )
    assert final.json()["balance_after"] == 100000 - 300

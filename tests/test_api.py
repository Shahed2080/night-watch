"""API-level tests: health, decide, validation and error handling."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.main import create_app


@pytest.fixture()
def client():
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


def event(seq=1, etype="LOGIN", ts="2024-01-15T02:00:00+06:00", **extra):
    payload = {
        "session_id": "S1",
        "seq": seq,
        "type": etype,
        "ts": ts,
        "received_at": ts,
    }
    payload.update(extra)
    return payload


@pytest.mark.asyncio
async def test_health_returns_ok(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_session_start_returns_ack(client):
    response = await client.post(
        "/decide",
        json=event(
            1,
            "SESSION_START",
            accounts={"ACC1": {"customer_id": "C1", "opening_balance": 1000}},
            rules={"version": "1", "default": {"decision": "APPROVE"}, "rules": []},
        ),
    )
    assert response.status_code == 200
    assert response.json() == {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


@pytest.mark.asyncio
async def test_non_money_event_returns_ack(client):
    await client.post(
        "/decide",
        json=event(
            1,
            "SESSION_START",
            accounts={"ACC1": {"customer_id": "C1", "opening_balance": 1000}},
        ),
    )
    response = await client.post("/decide", json=event(2, "LOGIN", account_id="ACC1"))
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "ACK"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []
    assert body["actions"] == []


@pytest.mark.asyncio
async def test_money_event_has_full_response_shape(client):
    await client.post(
        "/decide",
        json=event(
            1,
            "SESSION_START",
            accounts={"ACC1": {"customer_id": "C1", "opening_balance": 1000}},
            rules={"version": "1", "default": {"decision": "APPROVE"}, "rules": []},
        ),
    )
    response = await client.post(
        "/decide", json=event(2, "TRANSFER", account_id="ACC1", amount=100)
    )
    assert response.status_code == 200
    body = response.json()
    for key in (
        "decision",
        "reason_codes",
        "matched_rules",
        "actions",
        "balance_after",
        "facts",
        "explanation",
    ):
        assert key in body, f"missing {key}"
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 900


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"session_id": "S1"},
        {"session_id": "S1", "seq": 1, "type": "LOGIN"},
        {"session_id": "S1", "seq": "x", "type": "LOGIN", "ts": "2024-01-15T02:00:00+06:00"},
        {"session_id": "S1", "seq": 1, "type": "NOPE", "ts": "2024-01-15T02:00:00+06:00"},
        {"session_id": "S1", "seq": 1, "type": "LOGIN", "ts": "not-a-timestamp"},
        {"session_id": "", "seq": 1, "type": "LOGIN", "ts": "2024-01-15T02:00:00+06:00"},
    ],
)
async def test_invalid_events_return_400(client, payload):
    response = await client.post("/decide", json=payload)
    assert response.status_code == 400
    assert "error" in response.json()


@pytest.mark.asyncio
async def test_money_event_requires_amount(client):
    await client.post(
        "/decide",
        json=event(1, "SESSION_START", accounts={"ACC1": {"opening_balance": 1000}}),
    )
    response = await client.post("/decide", json=event(2, "TRANSFER", account_id="ACC1"))
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_event_before_session_start_is_rejected(client):
    response = await client.post("/decide", json=event(1, "LOGIN", account_id="ACC1"))
    assert response.status_code == 404
    assert response.json()["error"] == "UNKNOWN_SESSION"


@pytest.mark.asyncio
async def test_invalid_json_body_returns_400(client):
    response = await client.post(
        "/decide", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_analyst_verdict_requires_valid_verdict(client):
    await client.post(
        "/decide",
        json=event(1, "SESSION_START", accounts={"ACC1": {"opening_balance": 1000}}),
    )
    response = await client.post(
        "/decide", json=event(2, "ANALYST_VERDICT", account_id="ACC1", verdict="MAYBE")
    )
    assert response.status_code == 400

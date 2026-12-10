"""Generate the Night 0 practice fixture.

Replays a representative night through the engine and records every request
together with the response the engine produced.  The resulting file is used
by ``tests/test_night0.py`` as a regression baseline.

Run with::

    python tests/make_fixture.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from app.main import create_app  # noqa: E402

OUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "fixtures",
    "Night_Watch_Night_0.json",
)

RULES = {
    "version": "1",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R_ATO",
            "priority": 10,
            "enabled": True,
            "text": (
                "when failed logins in last 24 hours is greater than or equal to 3 "
                "then HOLD with reason ACCOUNT_TAKEOVER and stop"
            ),
        },
        {
            "id": "R_NEWPAYEE",
            "priority": 15,
            "enabled": True,
            "text": (
                "when new beneficiary is true and amount is greater than 20000 "
                "then HOLD with reason SOCIAL_ENGINEERING_SCAM and stop"
            ),
        },
        {
            "id": "R_CASINO",
            "priority": 20,
            "enabled": True,
            "text": (
                'when beneficiary name contains any of "casino", "bet", "loto" '
                "then DECLINE with reason SOCIAL_ENGINEERING_SCAM and freeze"
            ),
        },
        {
            "id": "R_MULE",
            "priority": 30,
            "enabled": True,
            "text": (
                "when outgoing payments in last 24 hours is greater than or equal to 5 "
                "then HOLD with reason MULE_ACTIVITY and stop"
            ),
        },
        {
            "id": "R_CARDTEST",
            "priority": 40,
            "enabled": True,
            "text": (
                "when event type is CARD_TXN and amount is less than 10 "
                "then HOLD with reason CARD_TESTING and stop"
            ),
        },
    ],
}


def ev(seq, etype, ts, **extra):
    payload = {
        "session_id": "night0",
        "seq": seq,
        "type": etype,
        "ts": ts,
        "received_at": ts,
    }
    payload.update(extra)
    return payload


EVENTS = [
    ev(
        1,
        "SESSION_START",
        "2024-03-10T01:00:00+06:00",
        accounts={
            "ACC1001": {"customer_id": "CUS001", "opening_balance": 250000},
            "ACC1002": {"customer_id": "CUS002", "opening_balance": 80000},
            "ACC1003": {"customer_id": "CUS003", "opening_balance": 15000},
        },
        rules=RULES,
        hold_capacity_per_hour=3,
    ),
    ev(2, "LOGIN", "2024-03-10T01:02:00+06:00", account_id="ACC1001", device_id="DEV-A", result="success"),
    ev(3, "LOGIN", "2024-03-10T01:03:00+06:00", account_id="ACC1001", device_id="DEV-A", result="failed"),
    ev(4, "LOGIN", "2024-03-10T01:04:00+06:00", account_id="ACC1001", device_id="DEV-A", result="failed"),
    ev(5, "LOGIN", "2024-03-10T01:05:00+06:00", account_id="ACC1001", device_id="DEV-B", result="failed"),
    ev(6, "SIM_SWAP", "2024-03-10T01:06:00+06:00", account_id="ACC1001", new_sim="+88017"),
    ev(7, "DEVICE_CHANGE", "2024-03-10T01:07:00+06:00", account_id="ACC1001", device_id="DEV-C"),
    ev(8, "PASSWORD_RESET", "2024-03-10T01:08:00+06:00", account_id="ACC1001", channel="SMS"),
    ev(9, "SALARY_CREDIT", "2024-03-10T01:10:00+06:00", account_id="ACC1001", amount=60000, source="EMPLOYER"),
    ev(
        10,
        "TRANSFER",
        "2024-03-10T01:15:00+06:00",
        account_id="ACC1001",
        amount=75000,
        channel="MOBILE",
        transfer_type="EXTERNAL",
        beneficiary_id="BNF-77",
        beneficiary_name="Rahim Uddin",
    ),
    ev(
        11,
        "ANALYST_VERDICT",
        "2024-03-10T01:20:00+06:00",
        account_id="ACC1001",
        verdict="FRAUD",
        amount=75000,
    ),
    ev(
        12,
        "BENEFICIARY_ADD",
        "2024-03-10T01:25:00+06:00",
        account_id="ACC1002",
        beneficiary_id="BNF-12",
        beneficiary_name="Karim Textile",
    ),
    ev(
        13,
        "TRANSFER",
        "2024-03-10T01:30:00+06:00",
        account_id="ACC1002",
        amount=15000,
        channel="WEB",
        transfer_type="EXTERNAL",
        beneficiary_id="BNF-12",
        beneficiary_name="Karim Textile",
    ),
    ev(
        14,
        "TRANSFER",
        "2024-03-10T01:35:00+06:00",
        account_id="ACC1002",
        amount=30000,
        channel="MOBILE",
        transfer_type="EXTERNAL",
        beneficiary_id="BNF-91",
        beneficiary_name="Total Casino Betting",
    ),
    ev(
        15,
        "TRANSFER",
        "2024-03-10T01:40:00+06:00",
        account_id="ACC1002",
        amount=5000,
        channel="MOBILE",
        transfer_type="EXTERNAL",
        beneficiary_id="BNF-12",
        beneficiary_name="Karim Textile",
    ),
    ev(
        16,
        "TRANSFER",
        "2024-03-10T01:45:00+06:00",
        account_id="ACC1003",
        amount=90000,
        channel="MOBILE",
        transfer_type="EXTERNAL",
        beneficiary_id="BNF-55",
        beneficiary_name="Unknown",
    ),
    ev(17, "REMITTANCE_IN", "2024-03-10T02:05:00+06:00", account_id="ACC1003", amount=25000, source="FAMILY"),
    ev(18, "CARD_TXN", "2024-03-10T02:10:00+06:00", account_id="ACC1003", amount=5, merchant_category="test", card_last4="9911"),
    ev(19, "CARD_TXN", "2024-03-10T02:11:00+06:00", account_id="ACC1003", amount=5, merchant_category="test", card_last4="9911"),
    ev(
        20,
        "TRANSFER",
        "2024-03-10T02:20:00+06:00",
        account_id="ACC1001",
        amount=1000,
        channel="WEB",
        transfer_type="INTERNAL",
        to_account_id="ACC1002",
        beneficiary_id="BNF-12",
        beneficiary_name="Karim Textile",
    ),
    ev(21, "SESSION_END", "2024-03-10T03:00:00+06:00"),
]


async def main() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    steps = []
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for event in EVENTS:
            response = await client.post("/decide", json=event)
            steps.append(
                {
                    "request": event,
                    "expected_status": response.status_code,
                    "expected_response": response.json(),
                }
            )

    fixture = {
        "name": "Night 0",
        "session_id": "night0",
        "generated_by": "tests/make_fixture.py",
        "steps": steps,
    }
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as handle:
        json.dump(fixture, handle, indent=2, ensure_ascii=False)
    print(f"Wrote {len(steps)} steps to {OUT_PATH}")


if __name__ == "__main__":
    asyncio.run(main())

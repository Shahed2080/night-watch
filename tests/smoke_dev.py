"""End-to-end behaviour checks used during development.

Covers ordering, concurrency, duplicates, holds, freezes, analyst verdicts
and ledger effects.  Run with:

    python tests/smoke_dev.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time

sys.path.insert(0, "/home/shahed/Downloads/night-watch")

import httpx  # noqa: E402

from app.main import create_app  # noqa: E402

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
            "id": "R_BIG",
            "priority": 20,
            "enabled": True,
            "text": (
                "when amount is greater than 50000 "
                "then HOLD with reason SOCIAL_ENGINEERING_SCAM and stop"
            ),
        },
        {
            "id": "R_FREEZE",
            "priority": 30,
            "enabled": True,
            "text": (
                "when beneficiary name contains any of \"casino\",\"bet\" "
                "then DECLINE with reason SOCIAL_ENGINEERING_SCAM and freeze"
            ),
        },
    ],
}

FAILURES: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    status = "PASS" if condition else "FAIL"
    if not condition:
        FAILURES.append(f"{label}: {detail}")
    print(f"[{status}] {label}" + (f"  -- {detail}" if detail and not condition else ""))


def ev(seq, etype, ts, **extra):
    payload = {
        "session_id": "S1",
        "seq": seq,
        "type": etype,
        "ts": ts,
        "received_at": ts,
    }
    payload.update(extra)
    return payload


async def main() -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        # ---------------- health -----------------------------------
        r = await client.get("/health")
        check("health status 200", r.status_code == 200, str(r.status_code))
        check("health body", r.json() == {"status": "ok"}, str(r.json()))

        # ---------------- session start -----------------------------
        r = await client.post(
            "/decide",
            json=ev(
                1,
                "SESSION_START",
                "2024-01-15T02:00:00+06:00",
                accounts={
                    "ACC1": {"customer_id": "C1", "opening_balance": 200000},
                    "ACC2": {"customer_id": "C2", "opening_balance": 500000},
                    "ACC3": {"customer_id": "C3", "opening_balance": 1000},
                },
                rules=RULES,
                hold_capacity_per_hour=2,
            ),
        )
        check("session_start 200", r.status_code == 200, str(r.status_code))
        check(
            "session_start ACK",
            r.json()
            == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []},
            str(r.json()),
        )

        # ---------------- non money event ACK ------------------------
        r = await client.post(
            "/decide",
            json=ev(2, "LOGIN", "2024-01-15T02:01:00+06:00", account_id="ACC1", result="success"),
        )
        check("login ACK", r.json()["decision"] == "ACK", str(r.json()))

        # ---------------- automatic credit --------------------------
        r = await client.post(
            "/decide",
            json=ev(
                3,
                "SALARY_CREDIT",
                "2024-01-15T02:02:00+06:00",
                account_id="ACC1",
                amount=25000,
            ),
        )
        body = r.json()
        check("salary approve", body["decision"] == "APPROVE", str(body))
        check("salary balance_after 225000", body["balance_after"] == 225000, str(body["balance_after"]))
        check("salary no matched rules", body["matched_rules"] == [], str(body))

        # ---------------- insufficient funds -------------------------
        r = await client.post(
            "/decide",
            json=ev(
                4,
                "TRANSFER",
                "2024-01-15T02:03:00+06:00",
                account_id="ACC3",
                amount=90000,
            ),
        )
        body = r.json()
        check("insufficient decline", body["decision"] == "DECLINE", str(body))
        check(
            "insufficient reason",
            "INSUFFICIENT_FUNDS" in body["reason_codes"],
            str(body["reason_codes"]),
        )
        check("insufficient balance unchanged", body["balance_after"] == 1000, str(body))

        # ---------------- duplicate replay ---------------------------
        r = await client.post(
            "/decide",
            json=ev(
                4,
                "TRANSFER",
                "2024-01-15T02:03:00+06:00",
                account_id="ACC3",
                amount=90000,
            ),
        )
        check("duplicate same response", r.json()["decision"] == "DECLINE", str(r.json()))

        # ---------------- payload mismatch ---------------------------
        r = await client.post(
            "/decide",
            json=ev(
                4,
                "TRANSFER",
                "2024-01-15T02:03:00+06:00",
                account_id="ACC3",
                amount=95000,
            ),
        )
        check("mismatch 409", r.status_code == 409, str(r.status_code))
        check("mismatch code", r.json().get("error") == "PAYLOAD_MISMATCH", str(r.json()))

        # ---------------- hold on large amount -----------------------
        r = await client.post(
            "/decide",
            json=ev(
                5,
                "TRANSFER",
                "2024-01-15T02:04:00+06:00",
                account_id="ACC1",
                amount=60000,
                channel="MOBILE",
            ),
        )
        body = r.json()
        check("big transfer HOLD", body["decision"] == "HOLD", str(body))
        check("big transfer matched R_BIG", body["matched_rules"] == ["R_BIG"], str(body))
        check(
            "big transfer reason",
            "SOCIAL_ENGINEERING_SCAM" in body["reason_codes"],
            str(body["reason_codes"]),
        )
        check("hold keeps balance", body["balance_after"] == 225000, str(body))

        # ---------------- analyst FRAUD verdict -----------------------
        r = await client.post(
            "/decide",
            json=ev(
                6,
                "ANALYST_VERDICT",
                "2024-01-15T02:05:00+06:00",
                account_id="ACC1",
                verdict="FRAUD",
                amount=60000,
            ),
        )
        check("verdict 200", r.status_code == 200, str(r.status_code))
        check("verdict ACK", r.json()["decision"] == "ACK", str(r.json()))

        # available balance must be restored after release
        r = await client.post(
            "/decide",
            json=ev(
                7,
                "TRANSFER",
                "2024-01-15T02:06:00+06:00",
                account_id="ACC1",
                amount=100,
                channel="WEB",
            ),
        )
        check(
            "after release balance 224900",
            r.json()["balance_after"] == 224900,
            str(r.json()["balance_after"]),
        )

        # ---------------- freeze on decline --------------------------
        r = await client.post(
            "/decide",
            json=ev(
                8,
                "TRANSFER",
                "2024-01-15T02:07:00+06:00",
                account_id="ACC1",
                amount=500,
                beneficiary_id="B77",
                beneficiary_name="Total Casino Betting",
            ),
        )
        body = r.json()
        check("freeze decline", body["decision"] == "DECLINE", str(body))
        check("freeze action", "ACCOUNT_FROZEN" in body["actions"], str(body["actions"]))

        # ---------------- frozen account blocks outgoing --------------
        r = await client.post(
            "/decide",
            json=ev(
                9,
                "TRANSFER",
                "2024-01-15T02:08:00+06:00",
                account_id="ACC1",
                amount=100,
            ),
        )
        check("frozen decline", r.json()["decision"] == "DECLINE", str(r.json()))
        check(
            "frozen reason",
            "ACCOUNT_FROZEN" in r.json()["reason_codes"],
            str(r.json()["reason_codes"]),
        )

        # ---------------- frozen account still receives ----------------
        r = await client.post(
            "/decide",
            json=ev(
                10,
                "REMITTANCE_IN",
                "2024-01-15T02:09:00+06:00",
                account_id="ACC1",
                amount=1000,
            ),
        )
        check("frozen credit approve", r.json()["decision"] == "APPROVE", str(r.json()))
        check(
            "frozen credit balance",
            r.json()["balance_after"] == 225900,
            str(r.json()["balance_after"]),
        )

        # ---------------- hold capacity --------------------------------
        # capacity 2 per hour; the first hold consumed one slot.
        r = await client.post(
            "/decide",
            json=ev(
                11,
                "TRANSFER",
                "2024-01-15T02:10:00+06:00",
                account_id="ACC2",
                amount=70000,
                channel="MOBILE",
            ),
        )
        check("second hold HOLD", r.json()["decision"] == "HOLD", str(r.json()))

        r = await client.post(
            "/decide",
            json=ev(
                12,
                "TRANSFER",
                "2024-01-15T02:11:00+06:00",
                account_id="ACC2",
                amount=71000,
                channel="MOBILE",
            ),
        )
        body = r.json()
        check("third exceeds capacity", body["decision"] == "APPROVE", str(body))
        check(
            "capacity reason",
            "HOLD_CAPACITY_EXCEEDED" in body["reason_codes"],
            str(body["reason_codes"]),
        )
        check("capacity preserves rules", body["matched_rules"] == ["R_BIG"], str(body))

        # ---------------- session isolation ----------------------------
        r = await client.post(
            "/decide",
            json={
                "session_id": "S2",
                "seq": 1,
                "type": "SESSION_START",
                "ts": "2024-01-15T02:00:00+06:00",
                "received_at": "2024-01-15T02:00:00+06:00",
                "accounts": {"ACC1": {"customer_id": "C9", "opening_balance": 10}},
                "rules": RULES,
            },
        )
        check("session2 start", r.status_code == 200, str(r.status_code))
        r = await client.post(
            "/decide",
            json={
                "session_id": "S2",
                "seq": 2,
                "type": "TRANSFER",
                "ts": "2024-01-15T02:01:00+06:00",
                "received_at": "2024-01-15T02:01:00+06:00",
                "account_id": "ACC1",
                "amount": 5,
            },
        )
        check(
            "session2 isolated balance",
            r.json()["balance_after"] == 5,
            str(r.json()["balance_after"]),
        )

        # ---------------- validation errors ---------------------------
        r = await client.post("/decide", json={"session_id": "S3", "seq": 1})
        check("validation 400", r.status_code == 400, str(r.status_code))

        r = await client.post(
            "/decide",
            json={
                "session_id": "S3",
                "seq": 1,
                "type": "NOT_A_TYPE",
                "ts": "2024-01-15T02:00:00+06:00",
                "received_at": "2024-01-15T02:00:00+06:00",
            },
        )
        check("bad type 400", r.status_code == 400, str(r.status_code))

        # ---------------- out of order --------------------------------
        r = await client.post(
            "/decide",
            json={
                "session_id": "S4",
                "seq": 1,
                "type": "SESSION_START",
                "ts": "2024-01-15T04:00:00+06:00",
                "received_at": "2024-01-15T04:00:00+06:00",
                "accounts": {"ACC9": {"customer_id": "C1", "opening_balance": 1000}},
                "rules": {"version": "1", "default": {"decision": "APPROVE"}, "rules": []},
            },
        )
        check("ooo session start", r.status_code == 200, str(r.status_code))

        # Send seq 3 before seq 2 - seq 3 must wait then resolve.
        task3 = asyncio.create_task(
            client.post(
                "/decide",
                json={
                    "session_id": "S4",
                    "seq": 3,
                    "type": "TRANSFER",
                    "ts": "2024-01-15T04:02:00+06:00",
                    "received_at": "2024-01-15T04:02:00+06:00",
                    "account_id": "ACC9",
                    "amount": 100,
                },
            )
        )
        await asyncio.sleep(0.05)
        r = await client.post(
            "/decide",
            json={
                "session_id": "S4",
                "seq": 2,
                "type": "LOGIN",
                "ts": "2024-01-15T04:01:00+06:00",
                "received_at": "2024-01-15T04:01:00+06:00",
                "account_id": "ACC9",
                "result": "success",
            },
        )
        check("ooo predecessor ok", r.status_code == 200, str(r.status_code))
        r3 = await task3
        check("ooo follower ok", r3.status_code == 200, str(r3.status_code))
        check(
            "ooo follower balance",
            r3.json().get("balance_after") == 900,
            str(r3.json()),
        )

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S):")
        for failure in FAILURES:
            print("  -", failure)
        sys.exit(1)
    print("All checks passed.")


if __name__ == "__main__":
    asyncio.run(main())

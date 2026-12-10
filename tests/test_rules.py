"""Rule compiler and evaluator tests."""

from __future__ import annotations

import pytest

from app.engine.rule_compiler import compile_rule_text, compile_ruleset
from app.engine.rule_evaluator import compare, evaluate_condition, evaluate_rules


# ---------------------------------------------------------------------------
# compiler
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,fact,op,value",
    [
        ("when amount is greater than 50000", "amount", "gt", 50000),
        ("when amount is less than 50000", "amount", "lt", 50000),
        (
            "when amount is greater than or equal to 100",
            "amount",
            "gte",
            100,
        ),
        ("when amount is less than or equal to 100", "amount", "lte", 100),
        ("when amount equals 100", "amount", "eq", 100),
        ("when amount is 100", "amount", "eq", 100),
        ("when amount is not 100", "amount", "neq", 100),
        (
            "when failed logins in last 24 hours is greater than or equal to 3",
            "failed_logins_24h",
            "gte",
            3,
        ),
        (
            "when channel is one of \"MOBILE\", \"ATM\"",
            "channel",
            "in",
            ["MOBILE", "ATM"],
        ),
        (
            "when channel is not in \"MOBILE\", \"ATM\"",
            "channel",
            "not_in",
            ["MOBILE", "ATM"],
        ),
        (
            "when beneficiary name contains any of \"casino\", \"bet\"",
            "beneficiary_name",
            "contains_any",
            ["casino", "bet"],
        ),
    ],
)
def test_compiles_single_comparisons(text, fact, op, value):
    compiled = compile_rule_text(text)
    assert compiled.get("compile_error") is None, compiled
    assert compiled["when"] == {"fact": fact, "op": op, "value": value}


def test_compiles_all_structure():
    compiled = compile_rule_text(
        "when all of amount is greater than 100 and channel is MOBILE"
    )
    assert compiled.get("compile_error") is None
    assert compiled["when"] == {
        "all": [
            {"fact": "amount", "op": "gt", "value": 100},
            {"fact": "channel", "op": "eq", "value": "MOBILE"},
        ]
    }


def test_compiles_any_structure():
    compiled = compile_rule_text(
        "when any of amount is greater than 100 or channel is ATM"
    )
    assert compiled.get("compile_error") is None
    assert compiled["when"] == {
        "any": [
            {"fact": "amount", "op": "gt", "value": 100},
            {"fact": "channel", "op": "eq", "value": "ATM"},
        ]
    }


def test_compiles_not_structure():
    compiled = compile_rule_text("when not channel is WEB")
    assert compiled.get("compile_error") is None
    assert compiled["when"] == {"not": {"fact": "channel", "op": "eq", "value": "WEB"}}


@pytest.mark.parametrize(
    "text,decision,reason,freeze",
    [
        (
            "when amount is greater than 50000 then HOLD with reason SOCIAL_ENGINEERING_SCAM",
            "HOLD",
            "SOCIAL_ENGINEERING_SCAM",
            False,
        ),
        (
            "when amount is greater than 50000 then DECLINE with reason CARD_TESTING",
            "DECLINE",
            "CARD_TESTING",
            False,
        ),
        (
            "when amount is greater than 50000 then APPROVE with reason NONE",
            "APPROVE",
            "NONE",
            False,
        ),
        (
            "when amount is greater than 50000 then DECLINE with reason MULE_ACTIVITY and freeze",
            "DECLINE",
            "MULE_ACTIVITY",
            True,
        ),
        (
            "when amount is greater than 50000 then HOLD with reason ACCOUNT_TAKEOVER",
            "HOLD",
            "ACCOUNT_TAKEOVER",
            False,
        ),
        (
            "when amount is greater than 50000 then HOLD with reason DORMANT_REACTIVATION",
            "HOLD",
            "DORMANT_REACTIVATION",
            False,
        ),
    ],
)
def test_compiles_outcomes(text, decision, reason, freeze):
    compiled = compile_rule_text(text)
    assert compiled["then"]["decision"] == decision
    assert compiled["then"]["reason"] == reason
    assert compiled["then"]["freeze"] is freeze


def test_stop_false_continues_evaluation():
    compiled = compile_rule_text(
        "when amount is greater than 1 then HOLD with reason MULE_ACTIVITY and stop = false"
    )
    assert compiled["stop"] is False


def test_unicode_is_normalised_to_nfc():
    # "cafe" + combining acute accent must match a precomposed literal.
    compiled = compile_rule_text(
        'when beneficiary name contains any of "café"'
    )
    assert compiled["when"]["value"] == ["café"]


# ---------------------------------------------------------------------------
# evaluator
# ---------------------------------------------------------------------------
def test_compare_is_strictly_typed():
    # A string never satisfies a numeric comparison.
    assert compare("gt", "100", 50) is False
    assert compare("gt", 100, 50) is True
    # A string never equals a number.
    assert compare("eq", "100", 100) is False


def test_missing_fact_is_not_zero():
    assert compare("eq", None, 0) is False
    assert compare("gt", None, 0) is False
    assert compare("is_missing", None, None) is True
    assert compare("eq", None, None) is True


def test_contains_any_is_case_insensitive():
    assert compare("contains_any", "Total CASINO Betting", ["casino"]) is True
    assert compare("contains_any", "Total Casino Betting", ["poker"]) is False


def test_evaluate_condition_respects_missing_values():
    condition = {"fact": "amount", "op": "gt", "value": 100}
    assert evaluate_condition(condition, {"amount": 500}) is True
    assert evaluate_condition(condition, {"amount": 50}) is False
    assert evaluate_condition(condition, {}) is False


def test_evaluate_condition_nested_logic():
    condition = {
        "all": [
            {"fact": "amount", "op": "gt", "value": 100},
            {"any": [
                {"fact": "channel", "op": "eq", "value": "MOBILE"},
                {"fact": "channel", "op": "eq", "value": "ATM"},
            ]},
            {"not": {"fact": "account_frozen", "op": "eq", "value": True}},
        ]
    }
    facts = {"amount": 500, "channel": "ATM", "account_frozen": False}
    assert evaluate_condition(condition, facts) is True
    facts["account_frozen"] = True
    assert evaluate_condition(condition, facts) is False


def test_rules_sorted_by_priority_then_id():
    ruleset = compile_ruleset(
        {
            "version": "1",
            "default": {"decision": "APPROVE"},
            "rules": [
                {"id": "R10", "priority": 5, "enabled": True, "text": "when amount is greater than 100 then HOLD"},
                {"id": "R2", "priority": 5, "enabled": True, "text": "when amount is greater than 200 then HOLD"},
                {"id": "R1", "priority": 1, "enabled": True, "text": "when amount is greater than 300 then HOLD"},
            ],
        }
    )
    assert [rule["id"] for rule in ruleset["rules"]] == ["R1", "R2", "R10"]


def test_disabled_rules_are_skipped():
    ruleset = compile_ruleset(
        {
            "version": "1",
            "default": {"decision": "APPROVE"},
            "rules": [
                {"id": "R1", "priority": 1, "enabled": False, "text": "when amount is greater than 100 then DECLINE"},
                {"id": "R2", "priority": 2, "enabled": True, "text": "when amount is greater than 200 then HOLD"},
            ],
        }
    )
    matched, ids, outcome, _ = evaluate_rules(ruleset["rules"], {"amount": 500})
    assert ids == ["R2"]
    assert outcome["decision"] == "HOLD"


def test_stop_true_halts_evaluation():
    ruleset = compile_ruleset(
        {
            "version": "1",
            "default": {"decision": "APPROVE"},
            "rules": [
                {"id": "R1", "priority": 1, "enabled": True, "text": "when amount is greater than 100 then HOLD and stop"},
                {"id": "R2", "priority": 2, "enabled": True, "text": "when amount is greater than 50 then DECLINE"},
            ],
        }
    )
    matched, ids, outcome, stopped = evaluate_rules(ruleset["rules"], {"amount": 500})
    assert ids == ["R1"]
    assert stopped is True
    assert outcome["decision"] == "HOLD"


def test_stop_false_continues_evaluation():
    ruleset = compile_ruleset(
        {
            "version": "1",
            "default": {"decision": "APPROVE"},
            "rules": [
                {"id": "R1", "priority": 1, "enabled": True, "text": "when amount is greater than 100 then HOLD and stop = false"},
                {"id": "R2", "priority": 2, "enabled": True, "text": "when amount is greater than 50 then DECLINE"},
            ],
        }
    )
    assert ruleset["rules"][0]["stop"] is False
    matched, ids, outcome, stopped = evaluate_rules(ruleset["rules"], {"amount": 500})
    assert ids == ["R1", "R2"]
    # R1 has stop=false so evaluation continued to R2, which does stop.
    assert stopped is True
    # The last matching outcome wins when evaluation does not stop.
    assert outcome["decision"] == "DECLINE"


def test_stop_false_alone_does_not_halt_evaluation():
    ruleset = compile_ruleset(
        {
            "version": "1",
            "default": {"decision": "APPROVE"},
            "rules": [
                {"id": "R1", "priority": 1, "enabled": True, "text": "when amount is greater than 100 then HOLD and stop = false"},
                {"id": "R2", "priority": 2, "enabled": True, "text": "when amount is greater than 500 then DECLINE"},
            ],
        }
    )
    matched, ids, outcome, stopped = evaluate_rules(ruleset["rules"], {"amount": 200})
    # R2 does not match (200 is not greater than 500), so R1's non-stopping
    # behaviour let evaluation run to the end.
    assert ids == ["R1"]
    assert stopped is False
    assert outcome["decision"] == "HOLD"


def test_unparseable_rule_is_disabled():
    ruleset = compile_ruleset(
        {
            "version": "1",
            "default": {"decision": "APPROVE"},
            "rules": [
                {"id": "R1", "priority": 1, "enabled": True, "text": "gibberish nonsense"},
            ],
        }
    )
    assert ruleset["rules"][0]["enabled"] is False
    matched, ids, _, _ = evaluate_rules(ruleset["rules"], {"amount": 1})
    assert ids == []

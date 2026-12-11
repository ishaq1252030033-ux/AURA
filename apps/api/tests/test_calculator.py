"""Unit tests for deterministic allowlisted-AST calculator tool."""

from __future__ import annotations

import uuid

from app.tools.calculator import evaluate_calculator


def test_calculator_precedence_negatives_decimals_and_exponents() -> None:
    run_id = uuid.uuid4()

    calc, rec = evaluate_calculator("(18 * 42) + 75 - 3 / 2", run_id=run_id)
    assert rec.status == "success"
    assert rec.tool_name == "calculator"
    assert rec.run_id == run_id
    assert calc.value == 829.5
    assert calc.formatted_value == "829.5"

    # Unary +/- and operator precedence over exponentiation
    c2, r2 = evaluate_calculator("2 + 3 * 4 ** 2 - -5")
    assert r2.status == "success"
    assert c2.value == 55
    assert c2.formatted_value == "55"

    # Precision rounding without float display noise
    c3, r3 = evaluate_calculator("0.1 + 0.2")
    assert r3.status == "success"
    assert c3.value == 0.3
    assert c3.formatted_value == "0.3"


def test_calculator_rejects_division_by_zero_huge_exponents_and_code_execution() -> None:
    c_div, r_div = evaluate_calculator("10 / (5 - 5)")
    assert r_div.status == "error"
    assert c_div.error_code == "DIVISION_BY_ZERO"

    c_pow, r_pow = evaluate_calculator("9 ** 999999")
    assert r_pow.status == "error"
    assert c_pow.error_code == "EXPONENT_LIMIT"

    c_neg_frac, r_neg_frac = evaluate_calculator("(-4) ** 0.5")
    assert r_neg_frac.status == "error"
    assert c_neg_frac.error_code == "NON_FINITE_RESULT"

    for payload in [
        "__import__('os').system('echo pwned')",
        "open('secret.txt').read()",
        "[x for x in range(10)]",
        "True + 1",
        "abs(-5)",
        "1 + 1; 2 + 2",
        "9" * 205,
        "1" + " + 1" * 70,
    ]:
        calc, rec = evaluate_calculator(payload)
        assert rec.status == "error", f"Payload should fail safely: {payload!r}"
        assert calc.value is None
        assert calc.error_code is not None

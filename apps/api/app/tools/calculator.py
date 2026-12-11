"""Deterministic allowlisted-AST arithmetic calculator tool (zero eval)."""

from __future__ import annotations

import ast
import math
import operator
import time
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.tools.contracts import ToolExecutionRecord

MAX_EXPRESSION_LENGTH = 200
MAX_AST_NODES = 64
MAX_AST_DEPTH = 16
MAX_EXPONENT_ABS = 12
MAX_POW_BASE_ABS = 1_000_000.0
MAX_RESULT_MAGNITUDE = 1e15

_BINARY_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


class CalculatorResult(BaseModel):
    """Typed deterministic result from `evaluate_calculator`."""

    model_config = ConfigDict(extra="forbid")

    expression: str
    value: float | int | None = None
    formatted_value: str | None = None
    precision_note: str = "Rounded to 10 decimal places for finite floating-point display."
    error_code: str | None = None
    error_message: str | None = None


class _CalcBoundsError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _format_number(val: float) -> tuple[float | int, str]:
    if not math.isfinite(val):
        raise _CalcBoundsError("NON_FINITE_RESULT", "Expression evaluated to a non-finite number.")
    if abs(val) > MAX_RESULT_MAGNITUDE:
        raise _CalcBoundsError(
            "NUMERIC_OVERFLOW",
            f"Magnitude exceeds maximum supported bound ({MAX_RESULT_MAGNITUDE:.0e}).",
        )
    if abs(val) < 1e-12:
        return 0, "0"
    rounded = round(val, 10)
    if float(rounded).is_integer():
        as_int = int(round(rounded))
        return as_int, str(as_int)
    try:
        dec = Decimal(str(rounded)).quantize(Decimal("0.0000000001"), rounding=ROUND_HALF_UP)
        text = format(dec.normalize(), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return float(rounded), text
    except InvalidOperation:
        return float(rounded), f"{rounded:.10g}"


def _check_ast_bounds(node: ast.AST, *, depth: int = 1, counter: list[int] | None = None) -> int:
    if counter is None:
        counter = [0]
    counter[0] += 1
    if counter[0] > MAX_AST_NODES:
        raise _CalcBoundsError(
            "AST_NODE_LIMIT",
            f"Expression exceeds maximum AST node budget ({MAX_AST_NODES}).",
        )
    if depth > MAX_AST_DEPTH:
        raise _CalcBoundsError(
            "AST_DEPTH_LIMIT",
            f"Expression nesting exceeds maximum AST depth ({MAX_AST_DEPTH}).",
        )

    if isinstance(node, ast.Expression):
        return _check_ast_bounds(node.body, depth=depth + 1, counter=counter)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise _CalcBoundsError(
                "UNSUPPORTED_LITERAL",
                "Only numeric integer and decimal constants are permitted.",
            )
        fval = float(node.value)
        if not math.isfinite(fval) or abs(fval) > MAX_RESULT_MAGNITUDE:
            raise _CalcBoundsError(
                "NUMERIC_MAGNITUDE_LIMIT",
                "Numeric literal exceeds supported magnitude or is non-finite.",
            )
        return counter[0]
    if isinstance(node, ast.UnaryOp):
        if type(node.op) not in _UNARY_OPS:
            raise _CalcBoundsError("UNSUPPORTED_OPERATOR", "Unsupported unary operator.")
        return _check_ast_bounds(node.operand, depth=depth + 1, counter=counter)
    if isinstance(node, ast.BinOp):
        if type(node.op) not in _BINARY_OPS:
            raise _CalcBoundsError(
                "UNSUPPORTED_OPERATOR",
                f"Operator '{type(node.op).__name__}' is not allowed.",
            )
        _check_ast_bounds(node.left, depth=depth + 1, counter=counter)
        _check_ast_bounds(node.right, depth=depth + 1, counter=counter)
        return counter[0]

    raise _CalcBoundsError(
        "UNSUPPORTED_SYNTAX",
        f"Unsupported syntax node '{type(node).__name__}'. Only basic arithmetic expressions are allowed.",
    )


def _eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant):
        return float(node.value)  # bounds already validated
    if isinstance(node, ast.UnaryOp):
        val = _eval_ast(node.operand)
        res = float(_UNARY_OPS[type(node.op)](val))
        if not math.isfinite(res) or abs(res) > MAX_RESULT_MAGNITUDE:
            raise _CalcBoundsError("NUMERIC_OVERFLOW", "Intermediate result exceeds numeric limit.")
        return res
    if isinstance(node, ast.BinOp):
        left = _eval_ast(node.left)
        right = _eval_ast(node.right)
        if isinstance(node.op, (ast.Div, ast.Mod)) and right == 0.0:
            raise _CalcBoundsError("DIVISION_BY_ZERO", "Division or modulo by zero is undefined.")
        if isinstance(node.op, ast.Pow):
            if abs(right) > MAX_EXPONENT_ABS:
                raise _CalcBoundsError(
                    "EXPONENT_LIMIT",
                    f"Exponent magnitude exceeds maximum allowed bound ({MAX_EXPONENT_ABS}).",
                )
            if abs(left) > MAX_POW_BASE_ABS:
                raise _CalcBoundsError(
                    "NUMERIC_OVERFLOW",
                    "Exponentiation base exceeds maximum safe bound.",
                )
            if left == 0.0 and right < 0.0:
                raise _CalcBoundsError("DIVISION_BY_ZERO", "Zero raised to a negative exponent is undefined.")
            if left < 0.0 and not right.is_integer():
                raise _CalcBoundsError(
                    "NON_FINITE_RESULT",
                    "Fractional power of a negative base produces a complex number.",
                )
        try:
            res = float(_BINARY_OPS[type(node.op)](left, right))
        except ZeroDivisionError as exc:
            raise _CalcBoundsError("DIVISION_BY_ZERO", "Division by zero is undefined.") from exc
        except OverflowError as exc:
            raise _CalcBoundsError("NUMERIC_OVERFLOW", "Arithmetic overflow occurred.") from exc
        if not math.isfinite(res) or abs(res) > MAX_RESULT_MAGNITUDE:
            raise _CalcBoundsError("NUMERIC_OVERFLOW", "Intermediate result exceeds numeric limit.")
        return res
    raise _CalcBoundsError("UNSUPPORTED_SYNTAX", "Unsupported AST node.")


def is_valid_calculator_syntax(expression: str) -> tuple[bool, str | None]:
    """Validate arithmetic syntax and AST bounds without evaluating division or overflow."""
    trimmed = " ".join(expression.strip().split())
    if not trimmed:
        return False, "EMPTY_EXPRESSION"
    if len(trimmed) > MAX_EXPRESSION_LENGTH:
        return False, "EXPRESSION_TOO_LONG"
    try:
        tree = ast.parse(trimmed, mode="eval")
        _check_ast_bounds(tree)
    except _CalcBoundsError as exc:
        return False, exc.code
    except SyntaxError:
        return False, "SYNTAX_ERROR"
    return True, None


def evaluate_calculator(
    expression: str, *, run_id: uuid.UUID | None = None
) -> tuple[CalculatorResult, ToolExecutionRecord]:
    """Deterministically evaluate a bounded arithmetic expression via allowlisted AST."""
    t0 = time.perf_counter()
    raw = expression if isinstance(expression, str) else str(expression)
    trimmed = " ".join(raw.strip().split())

    def _error_pair(code: str, msg: str) -> tuple[CalculatorResult, ToolExecutionRecord]:
        dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
        calc = CalculatorResult(
            expression=trimmed[:MAX_EXPRESSION_LENGTH],
            error_code=code,
            error_message=msg,
        )
        rec = ToolExecutionRecord(
            tool_name="calculator",
            validated_arguments={"expression": trimmed[:MAX_EXPRESSION_LENGTH]},
            status="error",
            result=calc.model_dump(),
            source_references=[],
            duration_ms=dur,
            error_code=code,
            error_message=msg,
            run_id=run_id,
        )
        return calc, rec

    if not trimmed:
        return _error_pair("EMPTY_EXPRESSION", "Calculator expression cannot be empty.")
    if len(trimmed) > MAX_EXPRESSION_LENGTH:
        return _error_pair(
            "EXPRESSION_TOO_LONG",
            f"Expression length exceeds {MAX_EXPRESSION_LENGTH} characters.",
        )

    try:
        tree = ast.parse(trimmed, mode="eval")
        _check_ast_bounds(tree)
        numeric_raw = _eval_ast(tree)
        val, formatted = _format_number(numeric_raw)
    except _CalcBoundsError as exc:
        return _error_pair(exc.code, exc.message)
    except SyntaxError:
        return _error_pair(
            "SYNTAX_ERROR",
            "Expression could not be parsed as valid arithmetic syntax.",
        )

    dur = max(0, int(round((time.perf_counter() - t0) * 1000)))
    calc = CalculatorResult(
        expression=trimmed,
        value=val,
        formatted_value=formatted,
    )
    rec = ToolExecutionRecord(
        tool_name="calculator",
        validated_arguments={"expression": trimmed},
        status="success",
        result=calc.model_dump(),
        source_references=[],
        duration_ms=dur,
        run_id=run_id,
    )
    return calc, rec

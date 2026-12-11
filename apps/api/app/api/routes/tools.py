"""Authenticated bounded diagnostic routes for deterministic shared tools."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from app.schemas.documents import CalculatorDiagnosticRequest, CalculatorDiagnosticResponse
from app.services.auth import AuthContext, require_authenticated_csrf
from app.tools.calculator import evaluate_calculator

router = APIRouter(prefix="/tools", tags=["tools"])


@router.post(
    "/calculator",
    response_model=CalculatorDiagnosticResponse,
    summary="Bounded diagnostic execution of the shared deterministic calculator tool",
)
def run_calculator_diagnostic(
    payload: CalculatorDiagnosticRequest,
    response: Response,
    _auth: AuthContext = Depends(require_authenticated_csrf),
) -> CalculatorDiagnosticResponse:
    response.headers["Cache-Control"] = "no-store"
    calc, rec = evaluate_calculator(payload.expression)
    return CalculatorDiagnosticResponse(calculator=calc, tool_record=rec)

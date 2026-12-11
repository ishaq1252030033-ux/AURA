"""Shared deterministic and retrieval tools callable by diagnostics and Module 8 LangGraph."""

from app.tools.calculator import CalculatorResult, evaluate_calculator
from app.tools.contracts import ToolExecutionRecord, ToolSourceReference
from app.tools.document_rag import (
    DocumentDiagnosticAnswerResult,
    DocumentRagMatch,
    DocumentRagResult,
    answer_document_question,
    retrieve_document_chunks,
)

__all__ = [
    "CalculatorResult",
    "DocumentDiagnosticAnswerResult",
    "DocumentRagMatch",
    "DocumentRagResult",
    "ToolExecutionRecord",
    "ToolSourceReference",
    "answer_document_question",
    "evaluate_calculator",
    "retrieve_document_chunks",
]

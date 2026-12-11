"""Module 6 structured preference/context extraction package."""

from app.extraction.contracts import (
    EXTRACTION_PROMPT_VERSION,
    EXTRACTION_SCHEMA_VERSION,
    ExtractionInput,
    ExtractionResult,
    MinimalCorrectionContext,
    ModelExtractionOutput,
    RawExtractedProposal,
    ValidatedExtractionProposal,
)

__all__ = [
    "EXTRACTION_PROMPT_VERSION",
    "EXTRACTION_SCHEMA_VERSION",
    "ExtractionInput",
    "ExtractionResult",
    "MinimalCorrectionContext",
    "ModelExtractionOutput",
    "RawExtractedProposal",
    "ValidatedExtractionProposal",
]

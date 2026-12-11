"""Baseline pipelines S1-S4 sharing execution, tools, and accounting with AURA (Module 9)."""

from app.baselines.context import get_baseline_policy
from app.baselines.contracts import (
    BaselineContextBundle,
    BaselineContextSegmentSpec,
    BaselineSystemPolicy,
    BaselineSystemType,
)
from app.baselines.runner import execute_baseline_run
from app.baselines.s4_profile import (
    S4ProfileSnapshot,
    compute_s4_profile_hash,
    format_s4_profile_block,
    normalize_s4_profile,
    snapshot_s4_profile_for_user,
)

__all__ = [
    "BaselineContextBundle",
    "BaselineContextSegmentSpec",
    "BaselineSystemPolicy",
    "BaselineSystemType",
    "S4ProfileSnapshot",
    "compute_s4_profile_hash",
    "execute_baseline_run",
    "format_s4_profile_block",
    "get_baseline_policy",
    "normalize_s4_profile",
    "snapshot_s4_profile_for_user",
]

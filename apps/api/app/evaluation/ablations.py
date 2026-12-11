"""Canonical Module 15 definitions and operational policies for AURA ablation variants."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

ABLATION_SPEC_VERSION = "ablation-specs-v1.0.0"

StandardSystemName = Literal["aura", "s1", "s2", "s3", "s4"]
AblationVariantName = Literal[
    "aura_no_update",
    "aura_no_conflict_resolution",
    "aura_no_state_planning",
]
AllSystemName = Literal[
    "aura",
    "s1",
    "s2",
    "s3",
    "s4",
    "aura_no_update",
    "aura_no_conflict_resolution",
    "aura_no_state_planning",
]

STANDARD_SYSTEMS: tuple[StandardSystemName, ...] = ("aura", "s1", "s2", "s3", "s4")
ABLATION_VARIANTS: tuple[AblationVariantName, ...] = (
    "aura_no_update",
    "aura_no_conflict_resolution",
    "aura_no_state_planning",
)
ALL_EXPERIMENT_SYSTEMS: tuple[AllSystemName, ...] = STANDARD_SYSTEMS + ABLATION_VARIANTS
AURA_VARIANT_SYSTEMS: frozenset[str] = frozenset({"aura", *ABLATION_VARIANTS})


class AblationVariantSpec(BaseModel):
    """Explicit, immutable specification of an AURA architectural ablation."""

    model_config = ConfigDict(extra="forbid")

    variant_id: AblationVariantName
    variant_version: str
    display_name: str
    changed_component: str
    unchanged_components: str
    initial_state_policy: str
    scope_and_expiry_policy: str
    planning_and_response_policy: str
    applicable_metrics: list[str]
    extraction_enabled: bool
    conflict_resolution_mode: Literal["precedence", "flat_last_write_wins"]
    state_driven_planning_enabled: bool
    state_in_response_enabled: bool


ABLATION_VARIANT_SPECS: dict[AblationVariantName, AblationVariantSpec] = {
    "aura_no_update": AblationVariantSpec(
        variant_id="aura_no_update",
        variant_version="ablation-no-update-v1.0.0",
        display_name="AURA (No State Updates)",
        changed_component="Disables automatic message extraction and dynamic turn/task/persistent state writes.",
        unchanged_components=(
            "Shared model/generation parity, initial structured state resolution, memory retrieval "
            "(strictly isolated namespace), state-driven planning, calculator/document RAG tools, "
            "and respond-v1.0.2 template."
        ),
        initial_state_policy=(
            "Seeds initial_conditions.aura_initial_state identically to full AURA; no dynamic "
            "user-message state updates are applied on subsequent turns."
        ),
        scope_and_expiry_policy=(
            "Initial seeded preferences remain static across turns; declared task lifecycle actions "
            "execute deterministically without automatic state writes."
        ),
        planning_and_response_policy=(
            "Planner and responder receive the static initial resolved state plus current message "
            "and conversation retrieval context."
        ),
        applicable_metrics=[
            "state_field_value_scope_accuracy",
            "latest_preference_accuracy",
            "case_preference_evolution_accuracy",
            "conflict_override_resolution_accuracy",
            "tool_selection_accuracy",
            "calculator_exact_accuracy",
            "retrieval_metrics",
            "citation_id_provenance_validity",
            "explicit_constraint_pass_rate",
            "efficiency",
            "human_rubric_quality",
        ],
        extraction_enabled=False,
        conflict_resolution_mode="precedence",
        state_driven_planning_enabled=True,
        state_in_response_enabled=True,
    ),
    "aura_no_conflict_resolution": AblationVariantSpec(
        variant_id="aura_no_conflict_resolution",
        variant_version="ablation-no-conflict-resolution-v1.0.0",
        display_name="AURA (No Conflict Resolution)",
        changed_component=(
            "Replaces AURA tier precedence (turn > task > persistent > inferred) and temporary "
            "scope stacking with a flat latest-write-wins (flat_last_write_wins) persistent policy."
        ),
        unchanged_components=(
            "Full extraction pipeline, schema validation, ownership checks, memory generation, "
            "per-key forgetting barriers, StateEvent audit trail, retrieval, state-driven planning, "
            "tools, and respond-v1.0.2."
        ),
        initial_state_policy=(
            "Seeds initial_conditions.aura_initial_state identically; valid extracted updates "
            "overwrite prior values uniformly with flat priority=100 and persistent scope."
        ),
        scope_and_expiry_policy=(
            "Temporary turn/task scopes are normalized to flat persistent writes so later extracted "
            "updates (including inferred habits) supersede earlier values without preserving "
            "overridden persistent preferences beneath temporary overrides."
        ),
        planning_and_response_policy=(
            "Planner and responder see the resulting active StateItem snapshot normally; security, "
            "ownership, schema, and erasure barriers remain strictly enforced."
        ),
        applicable_metrics=[
            "state_field_value_scope_accuracy",
            "latest_preference_accuracy",
            "case_preference_evolution_accuracy",
            "conflict_override_resolution_accuracy",
            "tool_selection_accuracy",
            "calculator_exact_accuracy",
            "retrieval_metrics",
            "citation_id_provenance_validity",
            "explicit_constraint_pass_rate",
            "efficiency",
            "human_rubric_quality",
        ],
        extraction_enabled=True,
        conflict_resolution_mode="flat_last_write_wins",
        state_driven_planning_enabled=True,
        state_in_response_enabled=True,
    ),
    "aura_no_state_planning": AblationVariantSpec(
        variant_id="aura_no_state_planning",
        variant_version="ablation-no-state-planning-v1.0.0",
        display_name="AURA (No State-Driven Planning)",
        changed_component=(
            "Withholds resolved structured state and extraction signals from the planning node ONLY "
            "(planner uses shared baseline-style neutral routing over message, retrieval, and selected docs)."
        ),
        unchanged_components=(
            "Full extract -> update_state -> retrieve pipeline, precedence/override resolution, "
            "tools, respond-v1.0.2 response generation, and ownership/barriers."
        ),
        initial_state_policy="Identical to full AURA (initial state + full dynamic extraction/precedence).",
        scope_and_expiry_policy="Identical to full AURA (turn expiry and task completion preserved).",
        planning_and_response_policy=(
            "Explicit unambiguous split: planner receives NO structured user state/goals; responder "
            "DOES still receive resolved effective_state_snapshot and preferences during final "
            "generation and RAG synthesis."
        ),
        applicable_metrics=[
            "state_field_value_scope_accuracy",
            "latest_preference_accuracy",
            "case_preference_evolution_accuracy",
            "conflict_override_resolution_accuracy",
            "tool_selection_accuracy",
            "calculator_exact_accuracy",
            "retrieval_metrics",
            "citation_id_provenance_validity",
            "explicit_constraint_pass_rate",
            "efficiency",
            "human_rubric_quality",
        ],
        extraction_enabled=True,
        conflict_resolution_mode="precedence",
        state_driven_planning_enabled=False,
        state_in_response_enabled=True,
    ),
}


def build_ablation_config_for_systems(systems: list[str]) -> dict[str, dict] | None:
    """Build immutable ablation manifest dictionary whenever any ablation variant is included."""
    variants = {
        sys_name: ABLATION_VARIANT_SPECS[sys_name].model_dump(mode="json")  # type: ignore[index]
        for sys_name in systems
        if sys_name in ABLATION_VARIANT_SPECS
    }
    if not variants:
        return None
    return {
        "ablation_spec_version": ABLATION_SPEC_VERSION,
        "variants": variants,
    }


def get_ablation_spec(system_type: str) -> AblationVariantSpec | None:
    """Return canonical ablation specification for an ablation system_type, or None for core systems."""
    return ABLATION_VARIANT_SPECS.get(system_type)  # type: ignore[arg-type]

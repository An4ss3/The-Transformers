"""Decision reasoning catalog: which evidence a reasoning item of each rule may cite.

Used by BlindJudge to build reasons and, independently, by TrustGate L3 to reject
citations that exist but are irrelevant to the stated rule.
"""

from __future__ import annotations

from dataclasses import dataclass

_SIGNAL_FIELDS = frozenset(
    {
        "declared_amount",
        "repair_amount",
        "incident_date",
        "estimate_date",
        "repair_parts",
        "repair_operations",
        "damage_observation",
        "declared_damage_severity",
        "declared_damage_zones",
        "declared_damage_parts",
        "incident_type",
        "image_quality",
        "visible_parts",
        "estimate_reference",
        "incident_description",
    }
)


@dataclass(frozen=True)
class ReasonRule:
    allowed_fields: frozenset[str]
    allowed_clauses: frozenset[str]
    required_clauses: frozenset[str] = frozenset()
    required_all_fields: frozenset[str] = frozenset()
    required_any_fields: frozenset[str] = frozenset()


REASON_RULES: dict[str, ReasonRule] = {
    "COV-001": ReasonRule(
        allowed_fields=frozenset(
            {"incident_type", "policy_coverages", "policy_id", "incident_description"}
        ),
        allowed_clauses=frozenset({"C-01", "C-02"}),
        required_any_fields=frozenset(
            {"incident_type", "policy_coverages", "incident_description", "policy_id"}
        ),
    ),
    "C-01": ReasonRule(
        allowed_fields=frozenset(
            {
                "incident_type",
                "policy_coverages",
                "incident_date",
                "policy_start_date",
                "policy_end_date",
            }
        )
        | _SIGNAL_FIELDS,
        allowed_clauses=frozenset({"C-01"}),
        required_clauses=frozenset({"C-01"}),
        required_any_fields=frozenset({"incident_type", "policy_coverages"}),
    ),
    "TMP-002": ReasonRule(
        allowed_fields=frozenset({"incident_date", "policy_start_date", "policy_end_date"}),
        allowed_clauses=frozenset({"C-01"}),
        required_clauses=frozenset({"C-01"}),
        required_all_fields=frozenset({"incident_date"}),
    ),
    "C-02": ReasonRule(
        allowed_fields=frozenset(
            {
                "incident_type",
                "policy_coverages",
                "repair_parts",
                "repair_operations",
                "document_type",
            }
        ),
        allowed_clauses=frozenset({"C-02"}),
        required_clauses=frozenset({"C-02"}),
        required_all_fields=frozenset({"incident_type"}),
    ),
    "C-03": ReasonRule(
        allowed_fields=frozenset(
            {
                "incident_description",
                "repair_amount",
                "declared_amount",
                "document_type",
                "damage_observation",
                "incident_type",
            }
        ),
        allowed_clauses=frozenset({"C-03"}),
        required_clauses=frozenset({"C-03"}),
        required_any_fields=frozenset({"incident_description", "declared_amount", "incident_type"}),
    ),
    "C-04": ReasonRule(
        allowed_fields=_SIGNAL_FIELDS,
        allowed_clauses=frozenset({"C-04"}),
        required_clauses=frozenset({"C-04"}),
        required_any_fields=_SIGNAL_FIELDS,
    ),
    "C-05": ReasonRule(
        allowed_fields=frozenset({"repair_amount", "policy_deductible", "declared_amount"}),
        allowed_clauses=frozenset({"C-05"}),
        required_clauses=frozenset({"C-05"}),
        required_all_fields=frozenset({"repair_amount", "policy_deductible"}),
    ),
    "FRAUD-DNA": ReasonRule(
        allowed_fields=_SIGNAL_FIELDS | {"policy_coverages"},
        allowed_clauses=frozenset(),
        required_any_fields=_SIGNAL_FIELDS | {"policy_coverages"},
    ),
}

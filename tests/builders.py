"""Shared test builders. Each returns a valid object; tests vary one thing at a time."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from vericlaim.core.claim import NormalizedClaim
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import AnalysisStatus
from vericlaim.core.evidence import Evidence
from vericlaim.core.fraud import FraudAssessment, FraudSignal
from vericlaim.core.relations import EvidenceGraph, EvidenceRelation
from vericlaim.evidence.clauses import build_clause_evidence
from vericlaim.evidence.internal import InternalEvidenceStore

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPO_ROOT / "contracts" / "evidence-store.schema.json"
OFFICIAL_FIXTURE_PATH = REPO_ROOT / "data" / "sample-claim" / "expected-evidence-store.json"

CLAIM_ID = "CLM-TEST-001"


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def form_evidence(evidence_id: str = "ev-form-incident-date", **overrides: Any) -> Evidence:
    data: dict[str, Any] = {
        "evidence_id": evidence_id,
        "source_type": "form",
        "source_ref": "claim.json#/incident/date",
        "claim": "The declared incident date is 2026-11-17.",
        "confidence": 1.0,
        "attributes": {
            "incident_date": "2026-11-17",
            "provenance": {
                "extraction_method": "form_field",
                "source_format": "claim_json",
                "field_name": "incident.date",
                "extracted_value": "2026-11-17",
                "source_location": "/incident/date",
            },
        },
    }
    data.update(overrides)
    return Evidence.model_validate(data)


def pdf_evidence(evidence_id: str = "ev-pdf-estimate-amount") -> Evidence:
    return Evidence.model_validate(
        {
            "evidence_id": evidence_id,
            "source_type": "pdf",
            "source_ref": "repair-estimate.txt#Montant total TTC",
            "claim": "The repair estimate states 1850 EUR including tax.",
            "confidence": 0.99,
            "attributes": {
                "amount_eur": 1850,
                "provenance": {
                    "extraction_method": "deterministic_parser",
                    "source_format": "text/plain",
                    "field_name": "total_amount",
                    "extracted_value": "1850 EUR",
                    "source_location": "line 5",
                },
            },
        }
    )


def clause(clause_id: str = "C-01") -> Evidence:
    return build_clause_evidence(
        clause_id, text="Collision damage is covered.", source_ref=f"policy.md#{clause_id}"
    )


def sample_signal(**overrides: Any) -> FraudSignal:
    data: dict[str, Any] = {
        "signal_id": "sig-estimate-before-incident",
        "rule_id": "FD-TEMPORAL-01",
        "category": "temporal",
        "severity": "high",
        "contribution": 0.4,
        "evidence_ids": ("ev-form-incident-date", "ev-pdf-estimate-amount"),
        "explanation": "The estimate date precedes the declared incident date.",
    }
    data.update(overrides)
    return FraudSignal.model_validate(data)


def evaluated_low() -> FraudAssessment:
    return FraudAssessment(status="evaluated", score=0.1, risk="low", scoring_version="test-v0")


def make_store(**overrides: Any) -> InternalEvidenceStore:
    data: dict[str, Any] = {
        "claim_id": CLAIM_ID,
        "analysis_status": AnalysisStatus.COMPLETED,
        "evidences": (form_evidence(), pdf_evidence(), clause("C-01"), clause("C-05")),
        "graph": EvidenceGraph(
            relations=(
                EvidenceRelation(
                    relation_id="rel-estimate-governed-by-c-05",
                    source_id="ev-pdf-estimate-amount",
                    target_id="ev-contract-c-05",
                    relation_type="GOVERNED_BY",
                ),
            )
        ),
        "fraud": evaluated_low(),
        "consistency_status": "consistent",
    }
    data.update(overrides)
    return InternalEvidenceStore.model_validate(data)


def covered_decision(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "claim_id": CLAIM_ID,
        "coverage_decision": "covered",
        "route": "automatic",
        "needs_human_review": False,
        "fraud_risk": "low",
        "fraud_assessment_status": "evaluated",
        "fraud_score": 0.1,
        "eligible_amount_eur": 1550,
        "citations": ("ev-pdf-estimate-amount", "ev-contract-c-01", "ev-contract-c-05"),
        "reasoning": (
            {
                "rule_id": "C-05",
                "statement": "The 300 EUR deductible is subtracted from the 1850 EUR estimate.",
                "evidence_ids": ("ev-pdf-estimate-amount", "ev-contract-c-05"),
            },
        ),
        "confidence": 0.9,
        "explanation": "Collision covered; deductible applied.",
    }
    data.update(overrides)
    return data


def build_decision(**overrides: Any) -> ClaimDecision:
    return ClaimDecision.model_validate(covered_decision(**overrides))


def canonical_claim(**overrides: Any) -> NormalizedClaim:
    """Canonical form of the synthetic-dataset CLM-SYN-001 record (hand-mapped)."""
    data: dict[str, Any] = {
        "claim_id": "CLM-SYN-001",
        "domain": "auto",
        "input_format": "synthetic_dataset",
        "policy": {"policy_id": "POL-SYN-AUTO-001"},
        "incident": {
            "date": "2026-11-17",
            "incident_type": "collision",
            "description": "Lateral impact while parking.",
        },
        "financials": {"declared_amount": 1850, "currency": "EUR"},
        "attachments": (
            {
                "attachment_id": "att-1",
                "attachment_type": "image",
                "type_origin": "inferred_from_extension",
                "source_ref": "../sample-claim/damage-left-side.svg",
                "media_type": "image/svg+xml",
            },
            {
                "attachment_id": "att-2",
                "attachment_type": "pdf",
                "type_origin": "inferred_from_extension",
                "source_ref": "../sample-claim/repair-estimate.txt",
                "media_type": "text/plain",
            },
        ),
        "reported_by": "policyholder",
    }
    data.update(overrides)
    return NormalizedClaim.model_validate(data)

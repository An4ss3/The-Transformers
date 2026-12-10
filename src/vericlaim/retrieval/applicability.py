"""Hybrid Contract Intelligence (M3.2.3): BM25 relevance + deterministic applicability.

Retrieval relevance (BM25 rank and score) and rule applicability are kept separate.
Every clause with an applicability rule is **always** assessed, whatever its rank, so a
critical exclusion can never be missed because it fell outside a top-k.

Clause semantics, implemented from the official text:

* C-01: collision damage is covered when the incident occurs between the policy
  effective dates and the reported damage is consistent with the declared event.
* C-02: mechanical failure without an insured collision is excluded from
  ``collision_damage`` coverage.
* C-03: a description and reasonable evidence of the damage are required; missing
  evidence is not proof of fraud and requires human review.
* C-04: material contradictions between the declared date, the damage description, the
  repair estimate and available history require a fraud review. Interpretation
  (documented ambiguity): contradictions are treated as material in aggregate when the
  FraudDNA index reaches the high threshold; below it, they require human review to
  establish materiality.
* C-05: the policy deductible is subtracted from the eligible repair amount when a
  covered claim is accepted.
"""

from __future__ import annotations

from enum import StrEnum

from vericlaim.agents.vocabulary import SemanticField
from vericlaim.consistency.crosscheck import REQUIRED_COVERAGE, CrossCheckResult
from vericlaim.consistency.models import RuleOutcome
from vericlaim.core.base import ContractModel, NonEmptyStr
from vericlaim.core.fraud import FraudAssessment
from vericlaim.fraud.dna import breakdown_from_assessment
from vericlaim.reasoning.config import ReasoningConfig
from vericlaim.reasoning.facts import CaseFacts
from vericlaim.retrieval.bm25 import BM25

R = RuleOutcome


class Applicability(StrEnum):
    APPLICABLE = "applicable"
    """Relevant and its conditions are met (the clause applies as written)."""
    NOT_APPLICABLE = "not_applicable"
    """Relevant but its conditions are not met, or it does not concern this claim."""
    MISSING_INFORMATION = "missing_information"
    """Potentially applicable, but required information is missing."""
    EXCLUSION = "exclusion"
    """An explicit exclusion applies."""
    AMBIGUOUS = "ambiguous"
    """Unresolved contractual ambiguity or contradictory facts."""


class ClauseEffect(StrEnum):
    GRANTS_COVERAGE = "grants_coverage"
    DENIES_COVERAGE = "denies_coverage"
    REQUIRES_HUMAN_REVIEW = "requires_human_review"
    REQUIRES_FRAUD_REVIEW = "requires_fraud_review"
    APPLIES_DEDUCTIBLE = "applies_deductible"
    NONE = "none"


class ClauseAssessment(ContractModel):
    clause_id: NonEmptyStr
    evidence_id: NonEmptyStr
    retrieval_rank: int
    retrieval_score: float
    applicability: Applicability
    effect: ClauseEffect
    explanation: NonEmptyStr
    case_evidence_ids: tuple[str, ...] = ()
    rule_ids: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()


def build_query(facts: CaseFacts) -> str:
    """Retrieval query built from structured facts only (no labels, no claim text parsing)."""
    terms: list[str] = []
    itype = facts.incident_type
    if itype is not None and itype.usable:
        terms.append(str(itype.value).replace("_", " "))
    desc = facts.value(SemanticField.INCIDENT_DESCRIPTION)
    if isinstance(desc, str):
        terms.append(desc)
    for coverage in facts.coverages or ():
        terms.append(coverage.replace("_", " "))
    if facts.deductible is not None:
        terms.append("deductible")
    if facts.documents:
        terms.append("repair estimate evidence")
    if facts.images:
        terms.append("damage evidence")
    terms.append("covered")
    return " ".join(terms)


def assess_clauses(
    facts: CaseFacts,
    crosscheck: CrossCheckResult,
    fraud: FraudAssessment,
    config: ReasoningConfig,
    index: BM25 | None = None,
) -> tuple[ClauseAssessment, ...]:
    clauses = facts.clauses
    if not clauses:
        return ()
    index = index or BM25({c: f"{v.title or ''}. {v.text}" for c, v in clauses.items()})
    ranking = {r.doc_id: r for r in index.rank(build_query(facts))}
    itype = facts.incident_type
    incident = itype.value if itype is not None and itype.usable else None
    cov = crosscheck.get("COV-001")
    period = crosscheck.get("TMP-002")
    blocking = [
        f
        for f in crosscheck.findings
        if f.blocking
        and f.family.value in ("financial", "temporal", "visual", "documentary", "duplication")
    ]
    concern = breakdown_from_assessment(fraud, config)
    out: list[ClauseAssessment] = []

    def add(
        cid: str,
        status: Applicability,
        effect: ClauseEffect,
        text: str,
        ev: tuple[str, ...] = (),
        rules: tuple[str, ...] = (),
        missing: tuple[str, ...] = (),
    ) -> None:
        if cid not in clauses:
            return
        rank = ranking.get(cid)
        out.append(
            ClauseAssessment(
                clause_id=cid,
                evidence_id=clauses[cid].evidence_id,
                retrieval_rank=rank.rank if rank else 0,
                retrieval_score=rank.score if rank else 0.0,
                applicability=status,
                effect=effect,
                explanation=text,
                case_evidence_ids=tuple(dict.fromkeys(ev)),
                rule_ids=rules,
                missing=missing,
            )
        )

    cov_ev = cov.evidence_ids if cov else ()
    # C-01 collision coverage
    if incident is None:
        add(
            "C-01",
            Applicability.MISSING_INFORMATION,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
            "Incident type unknown: collision coverage cannot be assessed.",
            cov_ev,
            ("COV-001",),
            ("incident type",),
        )
    elif incident != "collision":
        add(
            "C-01",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.NONE,
            f"C-01 concerns collisions; the declared incident is '{incident}'.",
            cov_ev,
            ("COV-001",),
        )
    elif cov is not None and cov.outcome is R.NOT_EVALUABLE:
        add(
            "C-01",
            Applicability.MISSING_INFORMATION,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
            "Policy coverages unknown: collision coverage cannot be confirmed.",
            cov_ev,
            ("COV-001",),
            cov.missing_prerequisites,
        )
    elif cov is not None and cov.outcome is R.CONTRADICTORY:
        add(
            "C-01",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.DENIES_COVERAGE,
            "The policy has no collision_damage coverage.",
            cov_ev,
            ("COV-001",),
        )
    elif period is None or period.outcome is R.NOT_EVALUABLE:
        add(
            "C-01",
            Applicability.MISSING_INFORMATION,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
            "Policy effective dates unavailable: the C-01 period condition cannot be verified.",
            (*cov_ev, *(period.evidence_ids if period else ())),
            ("COV-001", "TMP-002"),
            period.missing_prerequisites if period else ("policy period",),
        )
    elif period.outcome is R.CONTRADICTORY:
        add(
            "C-01",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.DENIES_COVERAGE,
            "The incident occurred outside the policy effective dates (C-01 condition not met).",
            (*cov_ev, *period.evidence_ids),
            ("COV-001", "TMP-002"),
        )
    elif blocking:
        add(
            "C-01",
            Applicability.AMBIGUOUS,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
            "Collision coverage and period are satisfied, but consistency of the reported damage "
            "with the declared event is not established ("
            + ", ".join(f.rule_id for f in blocking)
            + ").",
            (*cov_ev, *period.evidence_ids, *(e for f in blocking for e in f.evidence_ids)),
            ("COV-001", "TMP-002", *(f.rule_id for f in blocking)),
        )
    else:
        add(
            "C-01",
            Applicability.APPLICABLE,
            ClauseEffect.GRANTS_COVERAGE,
            "Collision under collision_damage coverage, within the policy period, with no "
            "blocking inconsistency.",
            (*cov_ev, *period.evidence_ids),
            ("COV-001", "TMP-002"),
        )

    # C-02 mechanical exclusion
    if incident == "mechanical_failure":
        add(
            "C-02",
            Applicability.EXCLUSION,
            ClauseEffect.DENIES_COVERAGE,
            "Declared mechanical failure without an insured collision: excluded from "
            "collision_damage coverage.",
            cov_ev,
            ("COV-001",),
        )
    elif incident is None:
        add(
            "C-02",
            Applicability.MISSING_INFORMATION,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
            "Incident type unknown: the mechanical-failure exclusion cannot be ruled out.",
            cov_ev,
            ("COV-001",),
            ("incident type",),
        )
    else:
        add(
            "C-02",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.NONE,
            f"Not a mechanical failure ('{incident}').",
            cov_ev,
            ("COV-001",),
        )

    # C-03 evidence requirement (relevant when a payment could be due)
    payable = incident is None or REQUIRED_COVERAGE.get(incident) is not None
    desc = facts.one(SemanticField.INCIDENT_DESCRIPTION)
    amount_ids = tuple(
        f.evidence_id
        for f in facts.all(SemanticField.REPAIR_AMOUNT)
        if f.attachment_id in crosscheck.related_documents and f.status in ("stated", "conflicting")
    )
    missing3 = tuple(
        m
        for m, ok in (
            ("incident description", desc is not None),
            ("repair estimate with an amount", bool(amount_ids)),
        )
        if not ok
    )
    if not payable:
        add(
            "C-03",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.NONE,
            "No payable coverage is at stake; the evidence requirement does not decide this claim.",
        )
    elif missing3:
        add(
            "C-03",
            Applicability.MISSING_INFORMATION,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
            "Evidence requirement not met: missing "
            + ", ".join(missing3)
            + ". Missing evidence is not proof of fraud.",
            (desc.evidence_id,) if desc else (),
            ("C-03",),
            missing3,
        )
    else:
        add(
            "C-03",
            Applicability.APPLICABLE,
            ClauseEffect.NONE,
            "Incident description and a related repair estimate are provided.",
            (desc.evidence_id, *amount_ids) if desc else amount_ids,
            ("C-03",),
        )

    # C-04 fraud review
    signal_ids = tuple(e for s in fraud.signals for e in s.evidence_ids)
    if concern == "high":
        add(
            "C-04",
            Applicability.APPLICABLE,
            ClauseEffect.REQUIRES_FRAUD_REVIEW,
            "Material contradictions reach the high-concern threshold: fraud review required. "
            "A fraud signal is not proof of fraud.",
            signal_ids,
            tuple(s.rule_id for s in fraud.signals),
        )
    elif fraud.signals and concern in ("intermediate", "unknown"):
        add(
            "C-04",
            Applicability.AMBIGUOUS,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
            "Contradictions found but below the high-concern threshold: human review to "
            "establish their materiality.",
            signal_ids,
            tuple(s.rule_id for s in fraud.signals),
        )
    elif fraud.signals:
        add(
            "C-04",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.NONE,
            "Fraud indicators exist but stay below the review threshold (low concern); not "
            "material contradictions in the sense of C-04.",
            signal_ids,
            tuple(s.rule_id for s in fraud.signals),
        )
    else:
        add(
            "C-04",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.NONE,
            "No material contradiction eligible for fraud review.",
        )

    # C-05 deductible
    deductible = facts.deductible
    ded_fact, ded_conflict = facts.policy_fact(SemanticField.POLICY_DEDUCTIBLE)
    c01 = next((a for a in out if a.clause_id == "C-01"), None)
    c03 = next((a for a in out if a.clause_id == "C-03"), None)
    if (
        c01 is None
        or c01.effect is not ClauseEffect.GRANTS_COVERAGE
        or (c03 is not None and c03.applicability is Applicability.MISSING_INFORMATION)
    ):
        add(
            "C-05",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.NONE,
            "No covered claim accepted: the deductible is not applied.",
        )
    elif deductible is None:
        add(
            "C-05",
            Applicability.MISSING_INFORMATION,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
            "Deductible unknown or contradictory between policy sources.",
            (ded_fact.evidence_id,) if ded_fact else (),
            ("C-05",),
            ("consistent policy deductible",) if ded_conflict else ("policy deductible",),
        )
    else:
        add(
            "C-05",
            Applicability.APPLICABLE,
            ClauseEffect.APPLIES_DEDUCTIBLE,
            f"Deductible {deductible.amount} {deductible.currency} applies to the eligible "
            "repair amount.",
            (deductible.evidence_id,),
            ("C-05",),
        )
    return tuple(sorted(out, key=lambda a: a.clause_id))

"""Rule-based BlindJudge (M3.6).

Input: a :class:`ValidatedEvidenceStore` and nothing else. The judge re-runs the pure
:func:`analyze` on the frozen evidence (using the stored fraud assessment), then applies
the decision precedence below. It never opens claim files, attachments, label files or
the network.

Decision precedence (first match wins):

1. Incident type unknown -> ``undetermined``.
2. Explicit exclusion (C-02, mechanical failure) -> ``not_covered``. Automatic only if the
   exclusion is *robust*: if a contested document suggests another incident type, the
   policy must not cover that type either.
3. No policy coverage for the incident type (COV-001) -> ``not_covered``.
4. Coverages unknown, or covered type without a governing clause -> ``undetermined``.
5. Collision under collision_damage:
   a. period unknown -> ``undetermined``; outside the period -> ``not_covered`` (C-01);
   b. high fraud concern -> ``undetermined`` + ``fraud_review`` (C-04, C-01);
   c. evidence requirement not met -> ``undetermined`` + ``human_review`` (C-03);
   d. blocking inconsistency -> ``undetermined`` + ``human_review`` (C-01, C-04);
   e. deductible unknown -> ``undetermined`` (C-05);
   f. otherwise ``covered``: eligible = min(declared, documented) - deductible (>= 0).

Routes: ``fraud_review`` iff official risk is high; ``automatic`` only with an evaluated,
low-concern assessment and no blocking issue; otherwise ``human_review``.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from vericlaim.agents.vocabulary import SemanticField
from vericlaim.consistency.models import RuleOutcome
from vericlaim.core.decision import ClaimDecision, ReasoningItem
from vericlaim.core.enums import AssessmentStatus, CoverageDecision, FraudRisk, Route
from vericlaim.decision.judge import require_blind_input
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.fraud.dna import breakdown_from_assessment
from vericlaim.reasoning.analysis import Analysis, analyze
from vericlaim.reasoning.config import DEFAULT_CONFIG, ReasoningConfig
from vericlaim.reasoning.facts import CaseFacts
from vericlaim.retrieval.applicability import Applicability, ClauseEffect

JUDGE_VERSION = "blindjudge-m3-v1"
CENTS = Decimal("0.01")


HYPOTHETICAL_PREFIX = "[HYPOTHETICAL SCENARIO - not a claim decision] "
"""Prefix of every explanation built on evidence that includes What-If assumptions."""


class NoEvidenceError(ValueError):
    """The snapshot holds no case evidence: no decision can be justified."""


def eligible_amount(declared: Decimal | None, documented: Decimal, deductible: Decimal) -> Decimal:
    """Eligible = min(declared, documented) - deductible, never negative, in cents."""
    base = documented if declared is None else min(declared, documented)
    return max(base - deductible, Decimal(0)).quantize(CENTS, rounding=ROUND_HALF_UP)


class _Builder:
    def __init__(self, facts: CaseFacts, analysis: Analysis) -> None:
        self.facts, self.analysis = facts, analysis
        self.items: list[ReasoningItem] = []

    def ids(self, *fields: SemanticField) -> list[str]:
        out = []
        for name in fields:
            fact = self.facts.one(name)
            if name in (
                SemanticField.POLICY_COVERAGES,
                SemanticField.POLICY_DEDUCTIBLE,
                SemanticField.POLICY_START_DATE,
                SemanticField.POLICY_END_DATE,
            ):
                fact, _ = self.facts.policy_fact(name)
            if fact is not None:
                out.append(fact.evidence_id)
        return out

    def clause(self, clause_id: str) -> list[str]:
        clause = self.facts.clauses.get(clause_id)
        return [clause.evidence_id] if clause else []

    def add(self, rule_id: str, statement: str, ids: list[str]) -> None:
        unique = list(dict.fromkeys(i for i in ids if i))
        if unique:
            self.items.append(
                ReasoningItem(rule_id=rule_id, statement=statement, evidence_ids=tuple(unique))
            )


def _route(
    analysis: Analysis, config: ReasoningConfig, *, coverage: CoverageDecision, blocked: bool
) -> Route:
    fraud = analysis.fraud
    if fraud.risk is FraudRisk.HIGH:
        return Route.FRAUD_REVIEW
    concern = breakdown_from_assessment(fraud, config)
    if (
        coverage is not CoverageDecision.UNDETERMINED
        and not blocked
        and fraud.status is AssessmentStatus.EVALUATED
        and concern == "low"
    ):
        return Route.AUTOMATIC
    return Route.HUMAN_REVIEW


def decide_from_analysis(
    facts: CaseFacts, analysis: Analysis, config: ReasoningConfig
) -> ClaimDecision:
    if not facts.has_case_evidence:
        raise NoEvidenceError("no case evidence in the snapshot")
    b = _Builder(facts, analysis)
    cc, fraud = analysis.crosscheck, analysis.fraud
    F = SemanticField  # noqa: N806 - short alias for readability
    itype = facts.incident_type
    incident = itype.value if itype is not None and itype.usable else None
    coverages = facts.coverages
    cov = cc.get("COV-001")
    c01, c02 = analysis.clause("C-01"), analysis.clause("C-02")
    c03, c05 = analysis.clause("C-03"), analysis.clause("C-05")
    amount: Decimal | None = None
    blocked = False

    if incident is None:
        coverage = CoverageDecision.UNDETERMINED
        b.add(
            "COV-001",
            "The incident type is not stated or not recognized, so the applicable "
            "coverage and exclusions (C-01, C-02) cannot be determined.",
            b.ids(F.INCIDENT_TYPE, F.INCIDENT_DESCRIPTION, F.POLICY_COVERAGES)
            + b.clause("C-01")
            + b.clause("C-02"),
        )
    elif c02 is not None and c02.applicability is Applicability.EXCLUSION:
        coverage = CoverageDecision.NOT_COVERED
        b.add(
            "C-02",
            "The declared incident is a mechanical failure without an insured "
            "collision, which C-02 excludes from collision_damage coverage.",
            b.ids(F.INCIDENT_TYPE, F.POLICY_COVERAGES) + b.clause("C-02"),
        )
        doc = cc.get("DOC-001")
        contested = doc is not None and doc.outcome is RuleOutcome.CONTRADICTORY
        # Robustness: if a document suggests a collision, would the policy cover it?
        blocked = contested and coverages is not None and "collision_damage" in coverages
        if contested:
            note = (
                "A submitted document does not match the declared event, but the policy has "
                "no collision_damage coverage either, so the outcome does not depend on it."
                if not blocked
                else "A submitted document suggests collision damage, which this policy would "
                "cover: the exclusion depends on a contested declaration."
            )
            b.add(
                "C-02",
                note,
                b.ids(F.INCIDENT_TYPE, F.POLICY_COVERAGES, F.REPAIR_PARTS) + b.clause("C-02"),
            )
    elif cov is not None and cov.outcome is RuleOutcome.CONTRADICTORY:
        coverage = CoverageDecision.NOT_COVERED
        clause = b.clause("C-01") if incident == "collision" else []
        b.add(
            "COV-001",
            f"The policy does not include the coverage required for a "
            f"'{incident}' incident ({cov.details.get('required_coverage')}).",
            b.ids(F.INCIDENT_TYPE, F.POLICY_COVERAGES) + clause,
        )
    elif cov is None or cov.outcome is not RuleOutcome.CONSISTENT:
        coverage = CoverageDecision.UNDETERMINED
        b.add(
            "COV-001",
            "The policy coverages are unknown or contradictory; coverage cannot be established.",
            b.ids(F.INCIDENT_TYPE, F.POLICY_ID, F.POLICY_COVERAGES) + b.clause("C-01"),
        )
    elif incident != "collision" or c01 is None:
        coverage = CoverageDecision.UNDETERMINED
        b.add(
            "COV-001",
            f"The policy lists coverage for '{incident}', but the contract has no "
            "clause defining its conditions: unresolved contractual question.",
            b.ids(F.INCIDENT_TYPE, F.POLICY_COVERAGES),
        )
    elif c01.effect is ClauseEffect.DENIES_COVERAGE:
        coverage = CoverageDecision.NOT_COVERED
        b.add(
            "TMP-002",
            "The incident occurred outside the policy effective dates, so the "
            "C-01 condition is not met.",
            b.ids(F.INCIDENT_DATE, F.POLICY_START_DATE, F.POLICY_END_DATE) + b.clause("C-01"),
        )
    elif c01.applicability is Applicability.MISSING_INFORMATION:
        coverage = CoverageDecision.UNDETERMINED
        b.add(
            "TMP-002",
            "The policy effective dates are unavailable, so the C-01 period "
            "condition cannot be verified.",
            b.ids(F.INCIDENT_DATE, F.POLICY_START_DATE, F.POLICY_END_DATE) + b.clause("C-01"),
        )
    elif fraud.risk is FraudRisk.HIGH:
        coverage = CoverageDecision.UNDETERMINED
        signal_ids = [e for s in fraud.signals for e in s.evidence_ids]
        b.add(
            "C-04",
            "Material contradictions ("
            + ", ".join(s.rule_id for s in fraud.signals)
            + ") reach the high-concern threshold; C-04 requires a fraud review. These are "
            "risk indicators, not proof.",
            signal_ids + b.clause("C-04"),
        )
        b.add(
            "C-01",
            "Consistency of the reported damage with the declared event is not "
            "established, so C-01 coverage cannot be confirmed.",
            b.ids(F.INCIDENT_TYPE, F.POLICY_COVERAGES) + signal_ids + b.clause("C-01"),
        )
    elif c03 is not None and c03.applicability is Applicability.MISSING_INFORMATION:
        coverage = CoverageDecision.UNDETERMINED
        b.add(
            "C-03",
            "Evidence requirement not met: "
            + ", ".join(c03.missing)
            + " missing. Missing evidence is not proof of fraud; human review is required.",
            b.ids(F.INCIDENT_DESCRIPTION, F.DECLARED_AMOUNT) + b.clause("C-03"),
        )
    elif c01.applicability is Applicability.AMBIGUOUS:
        coverage = CoverageDecision.UNDETERMINED
        blockers = [f for f in cc.findings if f.blocking and f.family.value != "contractual"]
        ids = [e for f in blockers for e in f.evidence_ids]
        b.add(
            "C-01",
            "Consistency of the reported damage with the declared event is not "
            "established (" + ", ".join(f.rule_id for f in blockers) + ").",
            b.ids(F.INCIDENT_TYPE, F.POLICY_COVERAGES) + ids + b.clause("C-01"),
        )
        if fraud.signals:
            b.add(
                "C-04",
                "Fraud indicators below the high-concern threshold: human review to "
                "establish their materiality.",
                [e for s in fraud.signals for e in s.evidence_ids] + b.clause("C-04"),
            )
    elif c05 is None or c05.applicability is not Applicability.APPLICABLE:
        coverage = CoverageDecision.UNDETERMINED
        b.add(
            "C-05",
            "The deductible is unknown or contradictory; the eligible amount cannot be computed.",
            b.ids(F.REPAIR_AMOUNT, F.POLICY_DEDUCTIBLE) + b.clause("C-05"),
        )
    elif fraud.status is not AssessmentStatus.EVALUATED:
        # A payment needs a complete fraud assessment: an unverifiable claim is never
        # covered automatically or otherwise (unknown risk is not low risk).
        coverage = CoverageDecision.UNDETERMINED
        b.add(
            "C-01",
            "Consistency of the reported damage with the declared event cannot be verified ("
            + "; ".join(fraud.missing_inputs)
            + "), so C-01 coverage cannot be confirmed.",
            b.ids(F.INCIDENT_TYPE, F.POLICY_COVERAGES, F.REPAIR_AMOUNT, F.INCIDENT_DATE)
            + b.clause("C-01"),
        )
    else:
        coverage = CoverageDecision.COVERED
        doc_fact = next(
            f
            for f in facts.all(F.REPAIR_AMOUNT)
            if f.attachment_id in cc.related_documents and f.usable
        )
        declared = facts.declared_amount
        deductible = facts.deductible
        if deductible is None:  # pragma: no cover - guarded by C-05 assessment
            raise NoEvidenceError("deductible disappeared")
        amount = eligible_amount(
            declared.amount if declared else None, Decimal(str(doc_fact.value)), deductible.amount
        )
        b.add(
            "C-01",
            "Collision under collision_damage coverage, within the policy period, "
            "with consistent evidence: covered under C-01.",
            b.ids(
                F.INCIDENT_TYPE,
                F.POLICY_COVERAGES,
                F.INCIDENT_DATE,
                F.POLICY_START_DATE,
                F.POLICY_END_DATE,
            )
            + b.clause("C-01"),
        )
        base = (
            Decimal(str(doc_fact.value))
            if declared is None
            else min(declared.amount, Decimal(str(doc_fact.value)))
        )
        b.add(
            "C-05",
            f"Eligible amount = {base} EUR supported amount - {deductible.amount} EUR "
            f"deductible = {amount} EUR.",
            [doc_fact.evidence_id, deductible.evidence_id]
            + ([declared.evidence_id] if declared else [])
            + b.clause("C-05"),
        )

    route = _route(analysis, config, coverage=coverage, blocked=blocked)
    if route is Route.FRAUD_REVIEW and not any(item.rule_id == "C-04" for item in b.items):
        # A fraud review always rests on C-04, even when coverage is refused for another
        # (contractual) reason.
        b.add(
            "C-04",
            "Material contradictions ("
            + ", ".join(s.rule_id for s in fraud.signals)
            + ") reach the high-concern threshold; C-04 requires a fraud review. These are "
            "risk indicators, not proof.",
            [e for s in fraud.signals for e in s.evidence_ids] + b.clause("C-04"),
        )
    concern = breakdown_from_assessment(fraud, config)
    _fraud_reason(b, facts, analysis, concern)
    citations = tuple(dict.fromkeys(e for item in b.items for e in item.evidence_ids))
    by_id = {f.evidence_id: f for f in facts.facts}
    case_conf = [by_id[i].confidence for i in citations if i in by_id]
    confidence = (
        round(min(case_conf) * (1.0 if route is Route.AUTOMATIC else 0.5), 2) if case_conf else None
    )
    explanation = " ".join(item.statement for item in b.items)
    if any(f.hypothetical for f in facts.facts):
        explanation = HYPOTHETICAL_PREFIX + explanation
    explanation = explanation[:2000]
    return ClaimDecision(
        claim_id=facts.claim_id,
        coverage_decision=coverage,
        route=route,
        needs_human_review=route is not Route.AUTOMATIC,
        fraud_risk=fraud.risk,
        fraud_assessment_status=fraud.status,
        fraud_score=fraud.score if fraud.status is AssessmentStatus.EVALUATED else None,
        eligible_amount_eur=float(amount) if amount is not None else None,
        citations=citations,
        reasoning=tuple(b.items),
        confidence=confidence,
        explanation=explanation,
    )


def _fraud_reason(b: _Builder, facts: CaseFacts, analysis: Analysis, concern: str) -> None:
    fraud, cc = analysis.fraud, analysis.crosscheck
    F = SemanticField  # noqa: N806 - short alias for readability
    if fraud.signals:
        ids = [e for s in fraud.signals for e in s.evidence_ids]
    else:
        ids = [
            e
            for rule in ("FIN-001", "TMP-001", "DOC-001")
            for f in [cc.get(rule)]
            if f is not None and f.evaluated
            for e in f.evidence_ids
        ]
        ids = ids or b.ids(F.INCIDENT_TYPE, F.DECLARED_AMOUNT, F.INCIDENT_DESCRIPTION)
    if fraud.status is AssessmentStatus.EVALUATED:
        statement = (
            f"FraudDNA index {fraud.score} ({concern} concern; heuristic, not a "
            "probability) from "
            + (", ".join(s.rule_id for s in fraud.signals) or "no eligible signal")
            + "."
        )
    else:
        statement = (
            "Fraud risk not fully assessed: "
            + "; ".join(fraud.missing_inputs)
            + ". Unknown risk is not low risk."
        )
    b.add("FRAUD-DNA", statement, ids)


class RuleBasedBlindJudge:
    """Deterministic BlindJudge: ``decide(snapshot) -> ClaimDecision``."""

    def __init__(self, config: ReasoningConfig = DEFAULT_CONFIG) -> None:
        self.config = config

    @property
    def version(self) -> str:
        return JUDGE_VERSION

    def decide(self, snapshot: ValidatedEvidenceStore) -> ClaimDecision:
        snap = require_blind_input(snapshot)
        store = snap.store
        facts, analysis = analyze(
            store.claim_id,
            store.evidences,
            self.config,
            stored_fraud=store.fraud,
            stored_issues=store.consistency_issues,
        )
        return decide_from_analysis(facts, analysis, self.config)

"""Pure, deterministic analysis of a set of evidence (shared by orchestrator and judge).

``analyze`` is a function of (evidence, configuration, optional reference index,
optional stored fraud assessment) only. The orchestrator runs it to enrich the store;
BlindJudge runs it again on the frozen snapshot, which is what makes the judge blind
(no claim file, attachment or label is ever read) and the decision replayable.
"""

from __future__ import annotations

from collections.abc import Iterable

from vericlaim.agents.vocabulary import slug
from vericlaim.consistency.crosscheck import (
    CrossCheckResult,
    ReferenceIndex,
    reuse_context_text,
    run_crosscheck,
    verify_reuse_issue,
)
from vericlaim.consistency.models import Materiality, RuleFamily, RuleFinding, RuleOutcome
from vericlaim.core.base import ContractModel, NonEmptyStr
from vericlaim.core.enums import ConsistencyStatus, FraudCategory, Severity, SourceType
from vericlaim.core.evidence import Evidence, MissingEvidence
from vericlaim.core.fraud import FraudAssessment
from vericlaim.evidence.internal import ConsistencyIssue
from vericlaim.fraud.dna import FraudBreakdown, assess_fraud
from vericlaim.reasoning.config import ReasoningConfig
from vericlaim.reasoning.facts import CaseFacts, build_facts
from vericlaim.retrieval.applicability import Applicability, ClauseAssessment, assess_clauses

_EXPECTED_SOURCE = {
    "repair": SourceType.PDF,
    "estimate": SourceType.PDF,
    "image": SourceType.IMAGE,
    "visual": SourceType.IMAGE,
    "policy": SourceType.FORM,
    "incident": SourceType.FORM,
    "declared": SourceType.FORM,
}


class Analysis(ContractModel):
    claim_id: NonEmptyStr
    rules_version: NonEmptyStr
    config_hash: NonEmptyStr
    crosscheck: CrossCheckResult
    fraud: FraudAssessment
    fraud_breakdown: FraudBreakdown
    clauses: tuple[ClauseAssessment, ...]
    excluded_simulated: tuple[str, ...] = ()
    simulated_included: bool = False

    def clause(self, clause_id: str) -> ClauseAssessment | None:
        return next((c for c in self.clauses if c.clause_id == clause_id), None)


EXTERNAL_RULES = frozenset({"DOC-002"})
"""Rules that may depend on context outside the evidence (the reference index)."""


def _restore_external(
    crosscheck: CrossCheckResult,
    stored: tuple[ConsistencyIssue, ...],
    evidences: tuple[Evidence, ...],
    claim_id: str,
) -> CrossCheckResult:
    """Reinstate material findings the orchestrator derived from external context.

    BlindJudge has no reference index, so a cross-claim reuse finding recorded in the
    snapshot (a high-severity DOC-002 consistency issue) is restored instead of being
    silently lost when the judge re-runs the evidence-only rules.

    The stored issue is verified first (:func:`verify_reuse_issue`). An issue whose
    reference-history context is missing or does not match the snapshot evidence is
    **not** scored: it becomes an ambiguous, blocking finding, so the claim goes to human
    review instead of gaining or losing a fraud contribution.
    """
    findings = list(crosscheck.findings)
    for issue in stored:
        if issue.rule_id not in EXTERNAL_RULES or issue.severity is not Severity.HIGH:
            continue
        idx = next((i for i, f in enumerate(findings) if f.rule_id == issue.rule_id), None)
        if idx is not None and findings[idx].outcome is RuleOutcome.CONTRADICTORY:
            continue
        problem = verify_reuse_issue(issue.description, issue.evidence_ids, evidences, claim_id)
        if problem is None:
            restored = RuleFinding(
                rule_id=issue.rule_id,
                family=RuleFamily.DUPLICATION,
                outcome=RuleOutcome.CONTRADICTORY,
                materiality=Materiality.MATERIAL,
                evidence_ids=issue.evidence_ids,
                explanation=issue.description.partition(" Reference-history context:")[0][:400],
                fraud_eligible=True,
                fraud_category=FraudCategory.DUPLICATION,
                root_cause="cross-claim-reuse",
                blocking=True,
                limitations=("restored from the snapshot (external reference index)",),
            )
        else:
            restored = RuleFinding(
                rule_id=issue.rule_id,
                family=RuleFamily.DUPLICATION,
                outcome=RuleOutcome.AMBIGUOUS,
                materiality=Materiality.MINOR,
                evidence_ids=tuple(
                    e for e in issue.evidence_ids if e in {x.evidence_id for x in evidences}
                ),
                explanation=(
                    "A stored cross-claim reuse issue could not be verified against the "
                    f"snapshot evidence ({problem}); it is not scored and needs human review."
                ),
                blocking=True,
                limitations=("unverifiable stored reference-history issue",),
            )
        if idx is None:
            findings.append(restored)
        else:
            findings[idx] = restored
    return crosscheck.model_copy(update={"findings": tuple(findings)})


def analyze(
    claim_id: str,
    evidences: Iterable[Evidence],
    config: ReasoningConfig,
    *,
    reference_index: ReferenceIndex | None = None,
    stored_fraud: FraudAssessment | None = None,
    stored_issues: tuple[ConsistencyIssue, ...] = (),
) -> tuple[CaseFacts, Analysis]:
    evidences = tuple(evidences)
    facts = build_facts(claim_id, evidences, config)
    crosscheck = run_crosscheck(facts, config, reference_index)
    if stored_issues:
        crosscheck = _restore_external(crosscheck, stored_issues, evidences, claim_id)
    fraud, breakdown = assess_fraud(facts, crosscheck, config)
    if stored_fraud is not None:
        fraud = stored_fraud
    clauses = assess_clauses(facts, crosscheck, fraud, config)
    return facts, Analysis(
        claim_id=claim_id,
        rules_version=config.rules_version,
        config_hash=config.config_hash(),
        crosscheck=crosscheck,
        fraud=fraud,
        fraud_breakdown=breakdown,
        clauses=clauses,
        excluded_simulated=facts.excluded_simulated,
        simulated_included=config.include_simulated_evidence,
    )


def consistency_issues(analysis: Analysis) -> tuple[ConsistencyIssue, ...]:
    issues = []
    for f in analysis.crosscheck.findings:
        if f.outcome not in (RuleOutcome.CONTRADICTORY, RuleOutcome.AMBIGUOUS) and not (
            f.outcome is RuleOutcome.NOT_EVALUABLE and f.blocking
        ):
            continue
        severity = (
            Severity.HIGH
            if f.materiality is Materiality.MATERIAL
            else Severity.MEDIUM
            if f.blocking
            else Severity.LOW
        )
        description = f"[{f.outcome.value}] {f.explanation}"
        if (
            f.rule_id in EXTERNAL_RULES
            and f.outcome is RuleOutcome.CONTRADICTORY
            and f.details.get("reference_history_matches")
        ):
            description += reuse_context_text(f.details["reference_history_matches"])
        issues.append(
            ConsistencyIssue(
                issue_id=f"iss-{slug(f.rule_id)}",
                description=description,
                evidence_ids=f.evidence_ids,
                rule_id=f.rule_id,
                severity=severity,
            )
        )
    return tuple(issues)


def consistency_status(analysis: Analysis) -> ConsistencyStatus:
    """Cross-modal consistency (contractual eligibility findings are excluded)."""
    modal = [f for f in analysis.crosscheck.findings if f.family.value != "contractual"]
    if any(
        f.outcome is RuleOutcome.CONTRADICTORY and f.materiality is Materiality.MATERIAL
        for f in modal
    ):
        return ConsistencyStatus.INCONSISTENT
    if any(
        f.outcome is RuleOutcome.AMBIGUOUS
        or (f.outcome is RuleOutcome.NOT_EVALUABLE and f.blocking)
        for f in modal
    ):
        return ConsistencyStatus.AMBIGUOUS
    if not any(f.outcome is RuleOutcome.CONSISTENT for f in modal):
        return ConsistencyStatus.AMBIGUOUS
    return ConsistencyStatus.CONSISTENT


def missing_requirements(analysis: Analysis) -> tuple[MissingEvidence, ...]:
    """M3 decision prerequisites that are missing (rule_id is always set)."""
    out: dict[str, MissingEvidence] = {}

    def add(rule: str, item: str, description: str) -> None:
        rid = f"req-{slug(rule)}-{slug(item)}"[:120]
        source = next((s for k, s in _EXPECTED_SOURCE.items() if k in item), None)
        out.setdefault(
            rid,
            MissingEvidence(
                requirement_id=rid,
                description=description,
                expected_source_type=source,
                rule_id=rule,
            ),
        )

    for clause in analysis.clauses:
        if clause.applicability is Applicability.MISSING_INFORMATION:
            for item in clause.missing:
                add(clause.clause_id, item, f"{clause.clause_id}: missing {item}")
    for item in analysis.fraud.missing_inputs:
        rule, _, what = item.partition(": ")
        add("FRAUD-DNA", f"{rule}-{what}", f"Fraud assessment prerequisite missing ({item})")
    return tuple(out.values())

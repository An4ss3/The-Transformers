"""TrustGate L3: rule-based semantic justification of a decision (M3.7).

Plugs into the M1 ``SemanticValidator`` protocol (``TrustGate.validate_decision(...,
semantic_validator=...)``). It does **not** re-run the judge: every check recomputes the
fact it needs directly from the snapshot's evidence attributes, contract clauses and
stored assessments, so an error in the judge is caught rather than repeated.

Checks:

* L3-RULE: every reasoning rule is in the decision catalog.
* L3-CITE: every cited evidence item is relevant to its reasoning rule (allowed semantic
  fields and clauses), and each rule cites what it requires (e.g. C-05 needs the repair
  amount, the deductible and clause C-05). An existing but irrelevant citation fails.
* L3-COVERAGE: ``covered`` needs a collision, collision_damage coverage, the incident inside
  the policy period, a repair amount, C-01 and C-05 cited, no high fraud risk and no
  material cross-modal contradiction. ``not_covered`` needs a recomputable reason (no
  matching coverage, C-02 exclusion, or incident outside the period), and a cited clause's
  precondition must hold (C-02 only for a mechanical failure). ``undetermined`` needs a
  recorded blocking reason.
* L3-FRAUD: the stored score equals the sum of signal contributions; each contribution
  equals the configured weight of its category; one signal per category; the official
  risk matches the thresholds (compared at 4-decimal precision); every signal is backed
  by a material consistency issue of the same rule citing its evidence, and a DOC-002
  reuse signal by a reference-history context that matches the snapshot evidence.
* L3-ROUTE: high risk -> fraud review; automatic requires evaluated low concern and, for a
  covered decision, no recorded M3 prerequisite gap.
* L3-AMOUNT: the eligible amount equals min(declared, documented) - deductible recomputed
  from the cited evidence, in cents, with EUR currencies.
* L3-CONF: confidence never exceeds the lowest cited case-evidence confidence.

Limits: L3 validates against the M3 rule catalog. It cannot judge the truth of the evidence
itself, and it relies on the same evidence vocabulary as the judge.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from vericlaim.consistency.crosscheck import REQUIRED_COVERAGE, verify_reuse_issue
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import (
    AssessmentStatus,
    CoverageDecision,
    ErrorCode,
    FraudRisk,
    Route,
    Severity,
    SourceType,
    ValidationLevel,
)
from vericlaim.core.errors import ValidationIssue
from vericlaim.core.evidence import Evidence
from vericlaim.decision.catalog import REASON_RULES
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.fraud.dna import score_decimal
from vericlaim.reasoning.config import DEFAULT_CONFIG, ReasoningConfig

L3 = ValidationLevel.L3_SEMANTIC
L3_SEMANTIC_VALIDATOR_IMPLEMENTED = True
CONTRADICTION_RULES = frozenset(
    {"FIN-001", "TMP-001", "VIS-001", "VIS-002", "VIS-003", "DOC-001", "DOC-002"}
)
COVERAGE_BLOCKING_RULES = frozenset({"C-01", "C-03", "C-05", "COV-001"})


def _issue(path: str, message: str, *refs: str) -> ValidationIssue:
    return ValidationIssue(
        level=L3, code=ErrorCode.SEMANTIC_VALIDATION_FAILED, path=path, message=message, refs=refs
    )


def _field(e: Evidence) -> str | None:
    return (e.attributes or {}).get("field") if e.source_type is not SourceType.CONTRACT else None


def _value(e: Evidence | None):
    return (e.attributes or {}).get("value") if e is not None else None


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


class RuleSemanticValidator:
    def __init__(self, config: ReasoningConfig = DEFAULT_CONFIG) -> None:
        self.config = config

    # --- evidence lookups (independent of the judge) -------------------------------------
    def _first(
        self,
        evidences: list[Evidence],
        field: str,
        *,
        prefer_category: str | None = "policy_record",
    ) -> Evidence | None:
        matches = [e for e in evidences if _field(e) == field and not self._excluded(e)]
        if prefer_category:
            preferred = [
                e for e in matches if (e.attributes or {}).get("source_category") == prefer_category
            ]
            if preferred:
                return preferred[0]
        return matches[0] if matches else None

    def _excluded(self, e: Evidence) -> bool:
        prov = (e.attributes or {}).get("provenance") or {}
        return bool(prov.get("simulated")) and not self.config.include_simulated_evidence

    def validate(
        self, decision: ClaimDecision, snapshot: ValidatedEvidenceStore
    ) -> tuple[ValidationIssue, ...]:
        store = snapshot.store
        evidences = list(store.evidences)
        by_id = {e.evidence_id: e for e in evidences}
        issues: list[ValidationIssue] = []
        issues += self._citations(decision, by_id)
        issues += self._fraud(store)
        issues += self._coverage(decision, store, evidences, by_id)
        issues += self._route(decision, store)
        issues += self._amount(decision, by_id)
        issues += self._confidence(decision, by_id)
        return tuple(issues)

    # --- L3-RULE / L3-CITE ----------------------------------------------------------------
    def _citations(
        self, decision: ClaimDecision, by_id: dict[str, Evidence]
    ) -> list[ValidationIssue]:
        issues = []
        for i, item in enumerate(decision.reasoning):
            path = f"reasoning[{i}]"
            rule = REASON_RULES.get(item.rule_id)
            if rule is None:
                issues.append(
                    _issue(path, f"unknown reasoning rule {item.rule_id!r}", item.rule_id)
                )
                continue
            fields, clauses = set(), set()
            for eid in item.evidence_ids:
                e = by_id.get(eid)
                if e is None:
                    continue  # L2 reports dangling references
                if e.source_type is SourceType.CONTRACT:
                    clause = e.clause_id or ""
                    clauses.add(clause)
                    if clause not in rule.allowed_clauses:
                        issues.append(
                            _issue(
                                path, f"clause {clause} is not relevant to rule {item.rule_id}", eid
                            )
                        )
                    continue
                f = _field(e)
                fields.add(f or "")
                if f not in rule.allowed_fields:
                    issues.append(
                        _issue(
                            path,
                            f"cited evidence {eid} ({f}) is not relevant to rule {item.rule_id}",
                            eid,
                        )
                    )
            for clause in sorted(rule.required_clauses - clauses):
                issues.append(_issue(path, f"rule {item.rule_id} must cite clause {clause}"))
            for f in sorted(rule.required_all_fields - fields):
                issues.append(_issue(path, f"rule {item.rule_id} must cite {f} evidence"))
            if rule.required_any_fields and not fields & rule.required_any_fields:
                issues.append(
                    _issue(path, f"rule {item.rule_id} cites no supporting case evidence")
                )
        return issues

    # --- L3-FRAUD -----------------------------------------------------------------------
    def _fraud(self, store) -> list[ValidationIssue]:
        fraud, cfg = store.fraud, self.config
        issues = []
        categories = [s.category for s in fraud.signals]
        if len(categories) != len(set(categories)):
            issues.append(
                _issue(
                    "store.fraud.signals",
                    "more than one signal per category (category cap violated)",
                )
            )
        material = {i.rule_id: i for i in store.consistency_issues if i.severity is Severity.HIGH}
        total = Decimal(0)
        for s in fraud.signals:
            backing = material.get(s.rule_id)
            if backing is None or not set(s.evidence_ids) <= set(backing.evidence_ids):
                issues.append(
                    _issue(
                        "store.fraud.signals",
                        f"{s.signal_id} is not backed by a material {s.rule_id} consistency "
                        "issue citing the same evidence",
                        s.signal_id,
                    )
                )
            elif s.rule_id == "DOC-002":
                problem = verify_reuse_issue(
                    backing.description, backing.evidence_ids, store.evidences, store.claim_id
                )
                if problem:
                    issues.append(
                        _issue(
                            "store.fraud.signals",
                            f"{s.signal_id} reuse signal is unsupported: {problem}",
                            s.signal_id,
                        )
                    )
            weight = cfg.weights.weight(s.category)
            if Decimal(str(s.contribution)) != weight:
                issues.append(
                    _issue(
                        "store.fraud.signals",
                        f"{s.signal_id} contributes "
                        f"{s.contribution}, configured weight is {weight}",
                        s.signal_id,
                    )
                )
            total += Decimal(str(s.contribution))
        total = score_decimal(min(total, Decimal(1)))
        high = score_decimal(cfg.thresholds.high_at_or_above)
        if fraud.status is AssessmentStatus.EVALUATED:
            if fraud.score is None or score_decimal(fraud.score) != total:
                issues.append(
                    _issue(
                        "store.fraud.score",
                        f"score {fraud.score} is not the sum of signal contributions ({total})",
                    )
                )
            expected = FraudRisk.HIGH if total >= high else FraudRisk.LOW
            if fraud.risk is not expected:
                issues.append(
                    _issue(
                        "store.fraud.risk",
                        f"risk {fraud.risk.value} inconsistent with score {total} and thresholds",
                    )
                )
        elif (
            fraud.status is AssessmentStatus.INCOMPLETE
            and fraud.risk is FraudRisk.HIGH
            and total < high
        ):
            issues.append(
                _issue(
                    "store.fraud.risk", "incomplete assessment marked high below the high threshold"
                )
            )
        return issues

    # --- L3-COVERAGE ----------------------------------------------------------------------
    def _coverage(
        self,
        decision: ClaimDecision,
        store,
        evidences: list[Evidence],
        by_id: dict[str, Evidence],
    ) -> list[ValidationIssue]:
        issues = []
        cited_clauses = {
            by_id[c].clause_id
            for c in decision.citations
            if c in by_id and by_id[c].source_type is SourceType.CONTRACT
        }
        rules = [r.rule_id for r in decision.reasoning]
        itype = _value(self._first(evidences, "incident_type"))
        cov_ev = self._first(evidences, "policy_coverages")
        coverages = tuple(_value(cov_ev) or ()) if cov_ev is not None else None
        incident = _date(_value(self._first(evidences, "incident_date")))
        start = _date(_value(self._first(evidences, "policy_start_date")))
        end = _date(_value(self._first(evidences, "policy_end_date")))
        in_period = (
            incident is not None
            and start is not None
            and end is not None
            and start <= incident <= end
        )
        outside = incident is not None and start is not None and end is not None and not in_period
        material = [
            i
            for i in store.consistency_issues
            if i.rule_id in CONTRADICTION_RULES and i.severity is Severity.HIGH
        ]
        m3_gaps = [m for m in store.missing_evidence if m.rule_id]
        cov = decision.coverage_decision

        if "C-02" in rules and itype != "mechanical_failure":
            issues.append(
                _issue(
                    "reasoning",
                    "C-02 exclusion asserted but the incident is not a declared mechanical failure",
                )
            )
        if cov is CoverageDecision.COVERED:
            if itype != "collision" or coverages is None or "collision_damage" not in coverages:
                issues.append(
                    _issue(
                        "coverage_decision",
                        "covered requires a collision under collision_damage coverage",
                    )
                )
            if not in_period:
                issues.append(
                    _issue(
                        "coverage_decision",
                        "covered requires the incident inside the verified policy period",
                    )
                )
            if not {"C-01", "C-05"} <= cited_clauses:
                issues.append(_issue("citations", "covered must cite C-01 and C-05"))
            if not any(_field(e) == "repair_amount" for e in evidences if not self._excluded(e)):
                issues.append(
                    _issue(
                        "coverage_decision",
                        "covered without a repair amount (C-03 evidence requirement)",
                    )
                )
            if store.fraud.risk is FraudRisk.HIGH:
                issues.append(_issue("coverage_decision", "covered despite high fraud risk"))
            if material:
                issues.append(
                    _issue(
                        "coverage_decision",
                        "covered despite material "
                        "contradictions: " + ", ".join(i.rule_id or "" for i in material),
                    )
                )
        elif cov is CoverageDecision.NOT_COVERED:
            required = REQUIRED_COVERAGE.get(itype) if isinstance(itype, str) else "?"
            no_coverage = itype in REQUIRED_COVERAGE and (
                required is None or (coverages is not None and required not in coverages)
            )
            if not (no_coverage or outside):
                issues.append(
                    _issue(
                        "coverage_decision",
                        "not_covered without a recomputable "
                        "reason (exclusion, missing coverage or policy period)",
                    )
                )
        else:
            # Only C-01 defines coverage conditions (for collision); a covered incident type
            # without a defining clause is an unresolved contractual question.
            no_defining_clause = (
                isinstance(itype, str)
                and itype != "collision"
                and REQUIRED_COVERAGE.get(itype) is not None
                and coverages is not None
                and REQUIRED_COVERAGE[itype] in coverages
            )
            reason = (
                m3_gaps
                or store.consistency_issues
                or store.fraud.status is not AssessmentStatus.EVALUATED
                or store.fraud.risk is FraudRisk.HIGH
                or itype is None
                or coverages is None
                or start is None
                or end is None
                or no_defining_clause
            )
            if not reason:
                issues.append(
                    _issue("coverage_decision", "undetermined without any recorded blocking reason")
                )
        return issues

    # --- L3-ROUTE -----------------------------------------------------------------------
    def _route(self, decision: ClaimDecision, store) -> list[ValidationIssue]:
        issues = []
        fraud, cfg = store.fraud, self.config
        if fraud.risk is FraudRisk.HIGH and decision.route is not Route.FRAUD_REVIEW:
            issues.append(_issue("route", "high fraud risk must be routed to fraud review"))
        if decision.route is Route.AUTOMATIC:
            low = score_decimal(cfg.thresholds.low_below)
            if (
                fraud.status is not AssessmentStatus.EVALUATED
                or fraud.score is None
                or score_decimal(fraud.score) >= low
            ):
                issues.append(
                    _issue(
                        "route",
                        "automatic route requires an evaluated low-concern fraud assessment",
                    )
                )
            if decision.coverage_decision is CoverageDecision.NOT_COVERED:
                # A C-02 exclusion contested by a document (DOC-001 contradiction) is not
                # automatic when the policy would cover the collision the document suggests.
                cov_ev = self._first(list(store.evidences), "policy_coverages")
                coverages = tuple(_value(cov_ev) or ()) if cov_ev is not None else ()
                contested = any(
                    i.rule_id == "DOC-001" and i.severity is Severity.HIGH
                    for i in store.consistency_issues
                )
                if (
                    any(r.rule_id == "C-02" for r in decision.reasoning)
                    and contested
                    and "collision_damage" in coverages
                ):
                    issues.append(
                        _issue(
                            "route",
                            "automatic C-02 exclusion although a document contests the declared "
                            "event and the policy covers collision damage",
                        )
                    )
            if decision.coverage_decision is CoverageDecision.COVERED:
                gaps = [
                    m.requirement_id
                    for m in store.missing_evidence
                    if m.rule_id in COVERAGE_BLOCKING_RULES
                ]
                blocking = [
                    i.issue_id
                    for i in store.consistency_issues
                    if i.severity in (Severity.HIGH, Severity.MEDIUM)
                    and i.rule_id in CONTRADICTION_RULES
                ]
                if gaps or blocking:
                    issues.append(
                        _issue(
                            "route",
                            "automatic coverage with unresolved prerequisites or blocking issues",
                            *gaps,
                            *blocking,
                        )
                    )
        return issues

    # --- L3-AMOUNT ----------------------------------------------------------------------
    def _amount(self, decision: ClaimDecision, by_id: dict[str, Evidence]) -> list[ValidationIssue]:
        if decision.coverage_decision is not CoverageDecision.COVERED:
            return []
        item = next((r for r in decision.reasoning if r.rule_id == "C-05"), None)
        if item is None:
            return [_issue("eligible_amount_eur", "covered decision without C-05 computation")]
        cited = [by_id[e] for e in item.evidence_ids if e in by_id]

        def pick(field: str) -> Evidence | None:
            return next((e for e in cited if _field(e) == field), None)

        repair, deductible, declared = (
            pick("repair_amount"),
            pick("policy_deductible"),
            pick("declared_amount"),
        )
        if repair is None or deductible is None:
            return [_issue("eligible_amount_eur", "amount not recomputable from cited evidence")]
        issues = []
        for e in (repair, deductible, declared):
            if e is not None and (e.attributes or {}).get("currency") != "EUR":
                issues.append(
                    _issue("eligible_amount_eur", f"{e.evidence_id} is not in EUR", e.evidence_id)
                )
        if (repair.attributes or {}).get("value_status") != "stated":
            issues.append(
                _issue(
                    "eligible_amount_eur",
                    "repair amount is not a single stated value",
                    repair.evidence_id,
                )
            )
        if issues:
            return issues
        documented = Decimal(str(_value(repair)))
        base = documented if declared is None else min(Decimal(str(_value(declared))), documented)
        expected = max(base - Decimal(str(_value(deductible))), Decimal(0)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        actual = Decimal(str(decision.eligible_amount_eur)).quantize(Decimal("0.01"))
        if actual != expected:
            return [
                _issue(
                    "eligible_amount_eur",
                    f"eligible amount {actual} != recomputed "
                    f"{expected} (min(declared, documented) - deductible)",
                )
            ]
        return []

    # --- L3-CONF ------------------------------------------------------------------------
    def _confidence(
        self, decision: ClaimDecision, by_id: dict[str, Evidence]
    ) -> list[ValidationIssue]:
        if decision.confidence is None:
            return []
        case = [
            by_id[c].confidence
            for c in decision.citations
            if c in by_id and by_id[c].source_type is not SourceType.CONTRACT
        ]
        if case and decision.confidence > min(case) + 1e-9:
            return [
                _issue("confidence", "decision confidence exceeds the weakest cited case evidence")
            ]
        return []

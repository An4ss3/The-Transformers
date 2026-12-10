"""CrossCheck AI (M3.3): deterministic cross-modal consistency rules.

Order matters and is fixed:

1. DOC-002 duplicates: within-claim duplicate attachments are set aside so they
   cannot create conflicts or double-count; cross-claim reuse only with an
   explicit :class:`ReferenceIndex`.
2. DOC-001 repair compatibility: the **relevance gate**. A document that clearly
   does not describe the claimed event is reported once here, and FIN-001 /
   TMP-001 do not compare against it (its amount and date are manifestations of
   the same root anomaly, so they are not counted again).
3. FIN-001, TMP-001, TMP-002, COV-001.
4. VIS-001 (hierarchical matching), VIS-002 (presence), VIS-003 (severity), all
   restricted to usable, non-simulated (unless configured) observations.

Findings never assert fraud. ``fraud_eligible`` marks material, reliable
contradictions FraudDNA may use; everything else is context for the judge.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from decimal import Decimal
from typing import Any, Literal

from vericlaim.agents.vocabulary import SemanticField
from vericlaim.consistency.hierarchy import (
    BODYWORK_FAMILIES,
    GLASS_PARTS,
    SEVERITY_ORDER,
    MatchLevel,
    best,
    info,
    match_part_to_zone,
    match_parts,
    part_in_zone,
    zone_of,
)
from vericlaim.consistency.models import Materiality, RuleFamily, RuleFinding, RuleOutcome
from vericlaim.core.base import ContractModel, NonEmptyStr
from vericlaim.core.enums import FraudCategory, SourceType
from vericlaim.core.evidence import Evidence
from vericlaim.reasoning.config import ReasoningConfig
from vericlaim.reasoning.facts import CaseFacts, DocumentView, ImageView, Observation

R = RuleOutcome
M = Materiality

# Incident type -> policy coverage that could pay for it (documented mapping, C-01/C-02).
REQUIRED_COVERAGE: dict[str, str | None] = {
    "collision": "collision_damage",
    "theft": "theft",
    "glass": "glass",
    "mechanical_failure": None,  # C-02: excluded from collision_damage; no clause grants it
    "other": None,
}


class ReferenceEntry(ContractModel):
    key: NonEmptyStr
    """``estimate_reference:<ref>`` or ``sha256:<hex>``."""
    claim_ids: tuple[NonEmptyStr, ...]
    kind: Literal["reference_history", "evaluation_set"]
    """Only ``reference_history`` (a genuine prior-claims register) can raise a signal."""


class ReferenceIndex(ContractModel):
    entries: tuple[ReferenceEntry, ...] = ()

    def lookup(self, key: str) -> ReferenceEntry | None:
        return next((e for e in self.entries if e.key == key), None)


class CrossCheckResult(ContractModel):
    findings: tuple[RuleFinding, ...]
    primary_documents: tuple[str, ...]
    """Attachment IDs of non-duplicate documents."""
    related_documents: tuple[str, ...]
    """Subset of primary documents that DOC-001 did not find unrelated to the event."""

    def get(self, rule_id: str) -> RuleFinding | None:
        return next((f for f in self.findings if f.rule_id == rule_id), None)


def _f(
    rule_id: str, family: RuleFamily, outcome: RuleOutcome, explanation: str, **kw
) -> RuleFinding:
    return RuleFinding(
        rule_id=rule_id, family=family, outcome=outcome, explanation=explanation, **kw
    )


def _ids(*items: str | None) -> tuple[str, ...]:
    seen: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.append(item)
    return tuple(seen)


# --- DOC-002 duplicates ---------------------------------------------------------------------

REUSE_CONTEXT_MARKER = " Reference-history context: "
"""Separator of the machine-readable reuse context stored in the consistency issue."""


def reuse_context_text(matches: Iterable[dict[str, Any]]) -> str:
    """Auditable reference-history context appended to a DOC-002 consistency issue.

    The snapshot has no field for it (M1 ``ConsistencyIssue`` is unchanged), so the
    context is stored as canonical JSON at the end of the issue description: each entry
    has the matched key, the other claim IDs, the index kind and the evidence that holds
    the matched value.
    """
    payload = [
        {
            "key": m["key"],
            "claims": list(m["claims"]),
            "kind": m["kind"],
            "evidence_id": m["evidence_id"],
        }
        for m in matches
    ]
    return REUSE_CONTEXT_MARKER + json.dumps(payload, sort_keys=True, separators=(",", ":"))


def parse_reuse_context(description: str) -> list[dict[str, Any]] | None:
    _, marker, tail = description.rpartition(REUSE_CONTEXT_MARKER)
    if not marker:
        return None
    try:
        data = json.loads(tail)
    except ValueError:
        return None
    if not isinstance(data, list) or not all(isinstance(d, dict) for d in data):
        return None
    return data


def verify_reuse_issue(
    description: str,
    issue_evidence_ids: Iterable[str],
    evidences: Iterable[Evidence],
    claim_id: str,
) -> str | None:
    """Check a stored cross-claim reuse issue against the snapshot evidence.

    Returns ``None`` when the issue is supported, otherwise the reason it is not. Each
    context entry must be a ``reference_history`` match naming another claim, and its
    key must equal the value held by cited evidence of this claim (the estimate
    reference, or the SHA-256 of the cited image attachment). The other claim IDs come
    from the external index and cannot be re-verified from the snapshot alone.
    """
    context = parse_reuse_context(description)
    if not context:
        return "no reference-history context recorded with the issue"
    by_id = {e.evidence_id: e for e in evidences}
    cited = tuple(issue_evidence_ids)
    unknown = [i for i in cited if i not in by_id]
    if unknown:
        return f"issue cites evidence absent from the snapshot ({', '.join(unknown)})"
    for entry in context:
        key, claims, eid = entry.get("key"), entry.get("claims"), entry.get("evidence_id")
        if entry.get("kind") != "reference_history":
            return "context entry is not from a reference history"
        if not isinstance(claims, list) or not any(c != claim_id for c in claims):
            return "context entry names no other claim"
        if not isinstance(key, str) or eid not in cited or eid not in by_id:
            return "context entry is not anchored to cited evidence"
        ev = by_id[eid]
        attrs = ev.attributes or {}
        if ev.source_type is SourceType.CONTRACT:
            return "context entry is anchored to contract evidence"
        kind, _, value = key.partition(":")
        if kind == "estimate_reference":
            ok = attrs.get("field") == "estimate_reference" and attrs.get("value") == value
        elif kind == "sha256":
            att = attrs.get("attachment_id")
            ok = att is not None and any(
                (e.attributes or {}).get("attachment_id") == att
                and (e.attributes or {}).get("attachment_sha256") == value
                for e in by_id.values()
            )
        else:
            ok = False
        if not ok:
            return f"key {key!r} does not match the value held by {eid}"
    return None


def _duplicates(
    facts: CaseFacts, index: ReferenceIndex | None
) -> tuple[RuleFinding, tuple[DocumentView, ...], tuple[ImageView, ...]]:
    docs, images = facts.documents, facts.images
    primary_docs: list[DocumentView] = []
    dup_docs: list[tuple[DocumentView, DocumentView]] = []
    for doc in docs:
        twin = next(
            (p for p in primary_docs if doc.reference and p.reference == doc.reference), None
        )
        (dup_docs.append((doc, twin)) if twin else primary_docs.append(doc))
    primary_images: list[ImageView] = []
    dup_images: list[tuple[ImageView, ImageView]] = []
    for image in images:
        twin = next((p for p in primary_images if image.sha256 and p.sha256 == image.sha256), None)
        (dup_images.append((image, twin)) if twin else primary_images.append(image))

    cross: list[tuple[str, ReferenceEntry, str | None]] = []
    if index is not None:
        keys = [
            (f"estimate_reference:{d.reference}", _doc_id(d, SemanticField.ESTIMATE_REFERENCE))
            for d in primary_docs
            if d.reference
        ]
        keys += [(f"sha256:{i.sha256}", _sha_holder(facts, i)) for i in primary_images if i.sha256]
        for key, holder in keys:
            entry = index.lookup(key)
            if entry and any(c != facts.claim_id for c in entry.claim_ids):
                cross.append((key, entry, holder))

    within = [d.attachment_id for d, _ in dup_docs] + [i.attachment_id for i, _ in dup_images]
    history = [(k, e, h) for k, e, h in cross if e.kind == "reference_history" and h]
    evidence = _ids(
        *(_doc_id(d, SemanticField.ESTIMATE_REFERENCE) for d, _ in dup_docs),
        *(_doc_id(t, SemanticField.ESTIMATE_REFERENCE) for _, t in dup_docs),
        *(i.quality_evidence_id for i, _ in dup_images),
        *(t.quality_evidence_id for _, t in dup_images),
    )
    details = {
        "within_claim_duplicates": within,
        "cross_claim_matches": [
            {"key": k, "claims": list(e.claim_ids), "kind": e.kind, "evidence_id": h}
            for k, e, h in cross
        ],
    }
    if history:
        details["reference_history_matches"] = [
            {"key": k, "claims": list(e.claim_ids), "kind": e.kind, "evidence_id": h}
            for k, e, h in history
        ]
        finding = _f(
            "DOC-002",
            RuleFamily.DUPLICATION,
            R.CONTRADICTORY,
            "An attachment of this claim also appears in other claims of the explicit "
            "reference history; reuse is an indicator to verify, not proof.",
            materiality=M.MATERIAL,
            evidence_ids=_ids(*(h for _, _, h in history)),
            fraud_eligible=True,
            fraud_category=FraudCategory.DUPLICATION,
            root_cause="cross-claim-reuse",
            blocking=True,
            details=details,
        )
    elif within or cross:
        finding = _f(
            "DOC-002",
            RuleFamily.DUPLICATION,
            R.AMBIGUOUS,
            "Duplicate attachments detected (repeated upload within the claim and/or "
            "reuse found only in an evaluation set); duplicates are counted once and "
            "raise no fraud signal.",
            materiality=M.MINOR,
            evidence_ids=evidence,
            details=details,
        )
    else:
        finding = _f(
            "DOC-002",
            RuleFamily.DUPLICATION,
            R.CONSISTENT if index else R.NOT_EVALUABLE,
            "No duplicate attachment found."
            if index
            else "No duplicate within the claim; cross-claim reuse not checked (no explicit "
            "reference index supplied).",
            details=details,
            missing_prerequisites=() if index else ("reference index",),
        )
    return finding, tuple(primary_docs), tuple(primary_images)


def _sha_holder(facts: CaseFacts, image: ImageView) -> str | None:
    """Evidence of the image attachment that carries its SHA-256 (cited for reuse)."""
    return next(
        (
            f.evidence_id
            for f in facts.facts
            if f.attachment_id == image.attachment_id
            and f.attr("attachment_sha256") == image.sha256
        ),
        None,
    )


def _doc_id(doc: DocumentView, name: SemanticField) -> str | None:
    fact = doc.get(name)
    return fact.evidence_id if fact else None


# --- DOC-001 repair compatibility (relevance gate) -------------------------------------------


def _doc_relevance(facts: CaseFacts, doc: DocumentView) -> RuleFinding:
    itype = facts.incident_type
    incident = itype.value if itype is not None and itype.usable else None
    parts_fact = doc.get(SemanticField.REPAIR_PARTS)
    ops_fact = doc.get(SemanticField.REPAIR_OPERATIONS)
    parts = tuple(parts_fact.value or ()) if parts_fact else ()
    ops = tuple(ops_fact.value or ()) if ops_fact else ()
    refs = _ids(
        itype.evidence_id if itype else None,
        parts_fact.evidence_id if parts_fact else None,
        ops_fact.evidence_id if ops_fact else None,
    )
    att = doc.attachment_id
    base = {
        "attachment_id": att,
        "incident_type": incident,
        "repair_parts": list(parts),
        "repair_operations": list(ops),
    }
    if not parts and not ops:
        return _f(
            "DOC-001",
            RuleFamily.DOCUMENTARY,
            R.NOT_EVALUABLE,
            f"Document {att} lists no repair part or operation; compatibility with the "
            "incident cannot be assessed.",
            evidence_ids=refs,
            missing_prerequisites=("repair parts or operations",),
            details={**base, "related": True},
        )
    if incident is None:
        return _f(
            "DOC-001",
            RuleFamily.DOCUMENTARY,
            R.NOT_EVALUABLE,
            "Incident type unknown; repair compatibility cannot be assessed.",
            evidence_ids=refs,
            missing_prerequisites=("incident type",),
            details={**base, "related": True},
        )
    families = {info(p).family for p in parts if info(p)}
    bodywork = bool(families) and families <= BODYWORK_FAMILIES
    mechanical_ops = set(ops) & {"diagnosis", "labor"}
    if incident == "mechanical_failure":
        if bodywork and not mechanical_ops:
            return _f(
                "DOC-001",
                RuleFamily.DOCUMENTARY,
                R.CONTRADICTORY,
                f"The repair document {att} describes bodywork "
                f"({', '.join(parts)}) while the claim declares a mechanical failure: "
                "the document does not appear to relate to the declared event.",
                materiality=M.MATERIAL,
                evidence_ids=refs,
                fraud_eligible=True,
                fraud_category=FraudCategory.DOCUMENTARY,
                root_cause=f"document-relevance-{att}",
                blocking=True,
                details={**base, "related": False},
            )
        return _f(
            "DOC-001",
            RuleFamily.DOCUMENTARY,
            R.AMBIGUOUS,
            f"Document {att}: compatibility with a mechanical failure is uncertain.",
            materiality=M.MINOR,
            evidence_ids=refs,
            details={**base, "related": True},
        )
    if incident == "glass":
        ok = bool(set(parts) & GLASS_PARTS)
        return _f(
            "DOC-001",
            RuleFamily.DOCUMENTARY,
            R.CONSISTENT if ok else R.AMBIGUOUS,
            f"Document {att} {'repairs glass parts' if ok else 'lists no glass part'}.",
            materiality=M.NONE if ok else M.MINOR,
            evidence_ids=refs,
            details={**base, "related": True},
        )
    if incident == "collision":
        if not bodywork:
            return _f(
                "DOC-001",
                RuleFamily.DOCUMENTARY,
                R.AMBIGUOUS,
                f"Document {att}: repair items are not clearly collision bodywork.",
                materiality=M.MINOR,
                evidence_ids=refs,
                details={**base, "related": True},
            )
        zones = facts.declared_zones
        zone_ev = facts.one(SemanticField.DECLARED_DAMAGE_ZONES)
        if zones and parts and not any(part_in_zone(p, z) for p in parts for z in zones):
            return _f(
                "DOC-001",
                RuleFamily.DOCUMENTARY,
                R.CONTRADICTORY,
                f"Document {att} repairs {', '.join(parts)}, outside the declared damage "
                f"zone(s) {', '.join(zones)}.",
                materiality=M.MATERIAL,
                evidence_ids=_ids(*refs, zone_ev.evidence_id if zone_ev else None),
                fraud_eligible=True,
                fraud_category=FraudCategory.DOCUMENTARY,
                root_cause=f"document-location-{att}",
                blocking=True,
                details={**base, "related": True, "declared_zones": list(zones)},
            )
        return _f(
            "DOC-001",
            RuleFamily.DOCUMENTARY,
            R.CONSISTENT,
            f"Document {att} describes collision bodywork compatible with the claim.",
            evidence_ids=_ids(*refs, zone_ev.evidence_id if zone_ev and zones else None),
            details={**base, "related": True},
        )
    return _f(
        "DOC-001",
        RuleFamily.DOCUMENTARY,
        R.AMBIGUOUS,
        f"Document {att}: no compatibility rule for incident type '{incident}'.",
        materiality=M.MINOR,
        evidence_ids=refs,
        details={**base, "related": True},
    )


# --- FIN-001 ------------------------------------------------------------------------------------


def _financial(
    facts: CaseFacts,
    docs: tuple[DocumentView, ...],
    gate_reason: str | None,
    config: ReasoningConfig,
) -> RuleFinding:
    declared = facts.declared_amount
    amounts = [d.get(SemanticField.REPAIR_AMOUNT) for d in docs]
    amounts = [a for a in amounts if a is not None]
    rid, fam = "FIN-001", RuleFamily.FINANCIAL
    if gate_reason and not docs:
        return _f(rid, fam, R.NOT_APPLICABLE, gate_reason)
    if declared is None:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "No declared amount to compare.",
            missing_prerequisites=("declared amount",),
            evidence_ids=_ids(*(a.evidence_id for a in amounts)),
        )
    if not amounts:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "No documented repair amount from a related document; the declared amount "
            "cannot be verified.",
            evidence_ids=(declared.evidence_id,),
            missing_prerequisites=("documented repair amount",),
        )
    refs = _ids(declared.evidence_id, *(a.evidence_id for a in amounts))
    if any(a.status == "conflicting" for a in amounts):
        return _f(
            rid,
            fam,
            R.AMBIGUOUS,
            "The repair document states contradictory totals; no definitive amount can "
            "be compared.",
            materiality=M.MINOR,
            evidence_ids=refs,
            blocking=True,
            missing_prerequisites=("unambiguous repair amount",),
        )
    usable = [a for a in amounts if a.usable]
    if len(usable) > 1 and len({(a.value, a.attr("currency")) for a in usable}) > 1:
        return _f(
            rid,
            fam,
            R.AMBIGUOUS,
            "Several documents state different repair amounts; no definitive amount.",
            materiality=M.MINOR,
            evidence_ids=refs,
            blocking=True,
            missing_prerequisites=("single definitive repair amount",),
        )
    if not usable:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "The documented repair amount is unusable.",
            evidence_ids=refs,
            missing_prerequisites=("documented repair amount",),
        )
    doc = usable[0]
    currency = doc.attr("currency")
    if currency is None:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "The repair amount has no stated currency; it is not compared (EUR is never assumed).",
            evidence_ids=refs,
            blocking=True,
            missing_prerequisites=("repair amount currency",),
        )
    if currency != declared.currency:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            f"Currency mismatch ({declared.currency} declared, {currency} documented); "
            "amounts are not compared without an exchange basis.",
            evidence_ids=refs,
            blocking=True,
            missing_prerequisites=("amounts in a comparable currency",),
            details={"declared_currency": declared.currency, "documented_currency": currency},
        )
    documented = Decimal(str(doc.value))
    diff = abs(declared.amount - documented)
    rel = diff / documented if documented > 0 else Decimal("Infinity")
    basis = doc.attr("amount_basis")
    fin = config.financial
    material_rel = Decimal(str(fin.material_relative)) + (
        Decimal(str(fin.vat_allowance_when_ht)) if basis == "HT" else 0
    )
    details = {
        "declared": str(declared.amount),
        "documented": str(documented),
        "currency": currency,
        "difference": str(diff),
        "relative_difference": str(round(rel, 4)) if rel.is_finite() else "inf",
        "documented_basis": basis,
    }
    if diff <= Decimal(str(fin.tolerance_eur)) or rel <= Decimal(str(fin.minor_relative)):
        return _f(
            rid,
            fam,
            R.CONSISTENT,
            f"Declared amount {declared.amount} {currency} matches the documented "
            f"repair amount {documented} {currency}.",
            evidence_ids=refs,
            details=details,
        )
    if rel >= material_rel and diff >= Decimal(str(fin.material_absolute)):
        return _f(
            rid,
            fam,
            R.CONTRADICTORY,
            f"Declared amount {declared.amount} {currency} differs materially from the "
            f"documented repair amount {documented} {currency} (difference {diff}).",
            materiality=M.MATERIAL,
            evidence_ids=refs,
            fraud_eligible=True,
            fraud_category=FraudCategory.FINANCIAL,
            root_cause="amount-mismatch",
            blocking=True,
            details=details,
            limitations=("a difference can reflect a different document scope",),
        )
    return _f(
        rid,
        fam,
        R.AMBIGUOUS,
        f"Declared amount {declared.amount} {currency} and documented amount "
        f"{documented} {currency} differ moderately ({diff}); not treated as material.",
        materiality=M.MINOR,
        evidence_ids=refs,
        details=details,
    )


# --- TMP-001 / TMP-002 ---------------------------------------------------------------------


def _chronology(
    facts: CaseFacts,
    docs: tuple[DocumentView, ...],
    gate_reason: str | None,
    config: ReasoningConfig,
) -> RuleFinding:
    rid, fam = "TMP-001", RuleFamily.TEMPORAL
    incident = facts.incident_date
    inc_ev = facts.one(SemanticField.INCIDENT_DATE)
    dates = [(d.attachment_id, d.get(SemanticField.ESTIMATE_DATE)) for d in docs]
    dates = [(a, f) for a, f in dates if f is not None and f.usable]
    if gate_reason and not docs:
        return _f(rid, fam, R.NOT_APPLICABLE, gate_reason)
    if incident is None or not dates:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "Incident date or related estimate date unavailable.",
            evidence_ids=_ids(
                inc_ev.evidence_id if inc_ev else None, *(f.evidence_id for _, f in dates)
            ),
            missing_prerequisites=("related estimate date",) if incident else ("incident date",),
        )
    from datetime import date as _date

    worst = max(((incident - _date.fromisoformat(f.value)).days, a, f) for a, f in dates)
    days_before, att, fact = worst
    refs = _ids(inc_ev.evidence_id if inc_ev else None, fact.evidence_id)
    details = {
        "incident_date": incident.isoformat(),
        "estimate_date": fact.value,
        "days_estimate_before_incident": days_before,
        "attachment_id": att,
    }
    if days_before <= 0:
        return _f(
            rid,
            fam,
            R.CONSISTENT,
            f"The estimate ({fact.value}) is dated on or after the incident "
            f"({incident.isoformat()}).",
            evidence_ids=refs,
            details=details,
        )
    if days_before <= config.temporal.grace_days:
        return _f(
            rid,
            fam,
            R.AMBIGUOUS,
            f"The estimate is dated {days_before} day(s) before the incident; treated as "
            "an administrative difference.",
            materiality=M.MINOR,
            evidence_ids=refs,
            details=details,
        )
    return _f(
        rid,
        fam,
        R.CONTRADICTORY,
        f"The repair estimate ({fact.value}) is dated {days_before} days before the "
        f"declared incident ({incident.isoformat()}).",
        materiality=M.MATERIAL,
        evidence_ids=refs,
        fraud_eligible=True,
        fraud_category=FraudCategory.TEMPORAL,
        root_cause="estimate-before-incident",
        blocking=True,
        details=details,
    )


def _policy_period(facts: CaseFacts) -> RuleFinding:
    rid, fam = "TMP-002", RuleFamily.CONTRACTUAL
    incident, start, end = facts.incident_date, facts.policy_start, facts.policy_end
    inc_ev = facts.one(SemanticField.INCIDENT_DATE)
    start_f, _ = facts.policy_fact(SemanticField.POLICY_START_DATE)
    end_f, _ = facts.policy_fact(SemanticField.POLICY_END_DATE)
    refs = _ids(
        inc_ev.evidence_id if inc_ev else None,
        start_f.evidence_id if start_f else None,
        end_f.evidence_id if end_f else None,
    )
    if incident is None or start is None or end is None:
        missing = [
            n
            for n, v in (
                ("incident date", incident),
                ("policy start date", start),
                ("policy end date", end),
            )
            if v is None
        ]
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            f"Policy period cannot be checked: missing {', '.join(missing)}.",
            evidence_ids=refs,
            missing_prerequisites=tuple(missing),
            blocking=True,
        )
    details = {
        "incident_date": incident.isoformat(),
        "policy_start": start.isoformat(),
        "policy_end": end.isoformat(),
        "boundary": incident in (start, end),
    }
    if start <= incident <= end:
        return _f(
            rid,
            fam,
            R.CONSISTENT,
            f"Incident {incident.isoformat()} is within the policy period "
            f"{start.isoformat()} to {end.isoformat()} (inclusive).",
            evidence_ids=refs,
            details=details,
        )
    return _f(
        rid,
        fam,
        R.CONTRADICTORY,
        f"Incident {incident.isoformat()} is outside the policy period "
        f"{start.isoformat()} to {end.isoformat()}: a contractual eligibility issue, not a "
        "fraud signal.",
        materiality=M.MATERIAL,
        evidence_ids=refs,
        details=details,
    )


# --- COV-001 ------------------------------------------------------------------------------------


def _coverage(facts: CaseFacts) -> RuleFinding:
    rid, fam = "COV-001", RuleFamily.CONTRACTUAL
    itype = facts.incident_type
    cov_fact, conflict = facts.policy_fact(SemanticField.POLICY_COVERAGES)
    refs = _ids(itype.evidence_id if itype else None, cov_fact.evidence_id if cov_fact else None)
    if itype is None or not itype.usable:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "Incident type not stated or not recognized; applicable coverage unknown.",
            evidence_ids=refs,
            missing_prerequisites=("incident type",),
            blocking=True,
        )
    coverages = facts.coverages
    if coverages is None or conflict:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "Policy coverages unknown or contradictory between sources.",
            evidence_ids=refs,
            missing_prerequisites=("policy coverages",),
            blocking=True,
        )
    required = REQUIRED_COVERAGE.get(itype.value)
    details = {
        "incident_type": itype.value,
        "required_coverage": required,
        "policy_coverages": list(coverages),
    }
    if required is not None and required in coverages:
        return _f(
            rid,
            fam,
            R.CONSISTENT,
            f"Incident type '{itype.value}' falls under the policy coverage '{required}'.",
            evidence_ids=refs,
            details=details,
        )
    reason = (
        f"no contract clause grants coverage for '{itype.value}'"
        if required is None
        else f"the policy does not include '{required}'"
    )
    return _f(
        rid,
        fam,
        R.CONTRADICTORY,
        f"Incident type '{itype.value}' is not covered: {reason} (policy coverages: "
        f"{', '.join(coverages) or 'none'}). Contractual non-coverage, not a fraud signal.",
        materiality=M.MATERIAL,
        evidence_ids=refs,
        details=details,
    )


# --- VIS-001 / VIS-002 / VIS-003 ----------------------------------------------------------------


def _usable_obs(images: tuple[ImageView, ...], config: ReasoningConfig) -> list[Observation]:
    return [o for img in images if img.usable(config) for o in img.observations]


def _claimed(
    facts: CaseFacts, docs: tuple[DocumentView, ...]
) -> tuple[dict[str, set[str]], dict[str, set[str]], list[str]]:
    """Claimed parts and zones, each mapped to the independent sources stating them."""
    parts: dict[str, set[str]] = {}
    zones: dict[str, set[str]] = {}
    refs: list[str] = []
    form_parts = facts.one(SemanticField.DECLARED_DAMAGE_PARTS)
    form_zones = facts.one(SemanticField.DECLARED_DAMAGE_ZONES)
    for p in facts.declared_parts:
        parts.setdefault(p, set()).add("claim_form")
    for z in facts.declared_zones:
        zones.setdefault(z, set()).add("claim_form")
    refs += [f.evidence_id for f in (form_parts, form_zones) if f is not None and f.usable]
    for doc in docs:
        fact = doc.get(SemanticField.REPAIR_PARTS)
        if fact is None or not fact.usable:
            continue
        refs.append(fact.evidence_id)
        for p in fact.value:
            parts.setdefault(p, set()).add(f"document:{doc.attachment_id}")
            z = zone_of(p)
            if z:
                zones.setdefault(z, set()).add(f"document:{doc.attachment_id}")
    return parts, zones, refs


def _visual(
    facts: CaseFacts,
    docs: tuple[DocumentView, ...],
    images: tuple[ImageView, ...],
    config: ReasoningConfig,
) -> list[RuleFinding]:
    fam = RuleFamily.VISUAL
    usable_images = [i for i in images if i.usable(config)]
    obs = _usable_obs(images, config)
    limitations = []
    if any(i.synthetic_rendering for i in usable_images):
        limitations.append("observation made on a rendered synthetic drawing")
    limitations.append("model-reported orientation (left/right, front/rear) is unreliable")
    lim = tuple(limitations)
    if not images:
        reason = "no analysed image observation" + (
            " (simulated observations excluded)" if facts.excluded_simulated else ""
        )
        return [
            _f(
                r,
                fam,
                R.NOT_EVALUABLE,
                f"No usable visual observation: {reason}.",
                missing_prerequisites=("visual observation",),
            )
            for r in ("VIS-001", "VIS-002", "VIS-003")
        ]
    if not usable_images:
        refs = _ids(*(i.quality_evidence_id for i in images))
        return [
            _f(
                r,
                fam,
                R.NOT_EVALUABLE,
                "Images are of insufficient quality for a visual conclusion.",
                evidence_ids=refs,
                missing_prerequisites=("usable image",),
                limitations=("low-quality image",),
            )
            for r in ("VIS-001", "VIS-002", "VIS-003")
        ]
    parts, zones, claim_refs = _claimed(facts, docs)
    damaged = [o for o in obs if o.status == "damage_visible"]
    return [
        _vis_location(parts, zones, claim_refs, damaged, obs, config, lim),
        _vis_presence(zones, claim_refs, damaged, obs, usable_images, lim),
        _vis_severity(facts, damaged, lim),
    ]


def _vis_location(
    parts: dict[str, set[str]],
    zones: dict[str, set[str]],
    claim_refs: list[str],
    damaged: list[Observation],
    obs: list[Observation],
    config: ReasoningConfig,
    lim: tuple[str, ...],
) -> RuleFinding:
    rid, fam = "VIS-001", RuleFamily.VISUAL
    if not parts and not zones:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "No claimed damaged part or zone to match.",
            evidence_ids=_ids(*(o.evidence_id for o in damaged)),
            missing_prerequisites=("claimed damage location",),
        )
    if not damaged:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "No damage observed in the images; location matching not applicable "
            "(presence is checked by VIS-002).",
            evidence_ids=_ids(*claim_refs),
        )
    refs = _ids(*claim_refs, *(o.evidence_id for o in damaged))
    pairs = []
    for o in damaged:
        levels = [match_parts(o.part, c) for c in parts] + [
            match_part_to_zone(o.part, z) for z in zones
        ]
        if config.visual_matching == "exact":
            levels = [MatchLevel.EXACT if o.part in parts else MatchLevel.CROSS_ZONE]
        pairs.append({"observed": o.part, "level": best(levels).value})
    level = best([MatchLevel(p["level"]) for p in pairs])
    details = {
        "matching": config.visual_matching,
        "pairs": pairs,
        "claimed_parts": sorted(parts),
        "claimed_zones": sorted(zones),
    }
    if level in (MatchLevel.EXACT, MatchLevel.ZONE):
        return _f(
            rid,
            fam,
            R.CONSISTENT,
            f"Observed damage matches the claimed location at {level.value} level.",
            evidence_ids=refs,
            limitations=lim,
            details=details,
        )
    if level is MatchLevel.ORIENTATION:
        # Resolved when two independent stated sources agree on the claimed location.
        sources = set().union(*parts.values(), *zones.values()) if (parts or zones) else set()
        resolved = len(sources) >= 2 and _sources_agree(parts, zones)
        return _f(
            rid,
            fam,
            R.AMBIGUOUS,
            "Observed damage is on the same part family and vehicle zone as claimed, but "
            "the precise orientation (left/right or front/rear) differs. Orientation is a "
            "known model weakness; this is not treated as a contradiction"
            + (
                " and independent stated sources agree on the claimed location."
                if resolved
                else "; independent confirmation is needed."
            ),
            materiality=M.MINOR,
            evidence_ids=refs,
            blocking=not resolved,
            limitations=lim,
            details={**details, "orientation_resolved": resolved},
            root_cause="visual-location",
        )
    if config.visual_matching == "exact":
        return _f(
            rid,
            fam,
            R.CONTRADICTORY,
            "Naive exact matching: an observed damaged part is not among the claimed parts.",
            materiality=M.MATERIAL,
            evidence_ids=refs,
            fraud_eligible=True,
            fraud_category=FraudCategory.VISUAL,
            root_cause="visual-location",
            blocking=True,
            limitations=lim,
            details=details,
        )
    claimed_region_visible = any(
        o.status in ("damage_visible", "no_damage_visible")
        and (o.part in parts or any(part_in_zone(o.part, z) for z in zones))
        for o in obs
    )
    if not claimed_region_visible:
        return _f(
            rid,
            fam,
            R.AMBIGUOUS,
            "Damage is observed in a different zone, but the claimed region is not "
            "visible in the images; the claimed damage may simply not be photographed.",
            materiality=M.MINOR,
            evidence_ids=refs,
            blocking=True,
            limitations=lim,
            details=details,
            missing_prerequisites=("image of the claimed region",),
        )
    return _f(
        rid,
        fam,
        R.CONTRADICTORY,
        "Observed damage is in a different vehicle zone from the claimed damage, and the "
        "claimed region is visible.",
        materiality=M.MATERIAL,
        evidence_ids=refs,
        fraud_eligible=True,
        fraud_category=FraudCategory.VISUAL,
        root_cause="visual-location",
        blocking=True,
        limitations=lim,
        details=details,
    )


def _sources_agree(parts: dict[str, set[str]], zones: dict[str, set[str]]) -> bool:
    by_source: dict[str, set[str]] = {}
    for p, srcs in parts.items():
        for s in srcs:
            by_source.setdefault(s, set()).add(zone_of(p) or p)
    for z, srcs in zones.items():
        for s in srcs:
            by_source.setdefault(s, set()).add(z)
    groups = list(by_source.values())
    return len(groups) >= 2 and bool(set.intersection(*groups))


def _vis_presence(
    zones: dict[str, set[str]],
    claim_refs: list[str],
    damaged: list[Observation],
    obs: list[Observation],
    images: list[ImageView],
    lim: tuple[str, ...],
) -> RuleFinding:
    rid, fam = "VIS-002", RuleFamily.VISUAL
    if not zones:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "No claimed damage zone to verify.",
            missing_prerequisites=("claimed damage zone",),
        )
    results = {}
    for zone in zones:
        in_zone = [o for o in obs if part_in_zone(o.part, zone)]
        if any(o.status == "damage_visible" for o in in_zone):
            results[zone] = "damage_visible"
        elif any(o.status == "no_damage_visible" for o in in_zone) and not any(
            o.status in ("inconclusive",) for o in in_zone
        ):
            results[zone] = "visible_no_damage"
        else:
            results[zone] = "not_observable"
    zone_obs = [o.evidence_id for o in obs if any(part_in_zone(o.part, z) for z in zones)]
    refs = _ids(*claim_refs, *zone_obs)
    details = {"zones": results}
    if "damage_visible" in results.values():
        return _f(
            rid,
            fam,
            R.CONSISTENT,
            "Damage is visible in a claimed zone.",
            evidence_ids=refs,
            limitations=lim,
            details=details,
        )
    if "visible_no_damage" in results.values():
        good = all(i.quality == "good" for i in images)
        return _f(
            rid,
            fam,
            R.CONTRADICTORY,
            "The claimed damage zone is visible in the images and no damage is observed "
            "there (this says nothing about regions that are not visible).",
            materiality=M.MATERIAL,
            evidence_ids=refs,
            fraud_eligible=good,
            fraud_category=FraudCategory.VISUAL,
            root_cause="visual-location",
            blocking=True,
            limitations=lim + (() if good else ("image quality not good",)),
            details=details,
        )
    return _f(
        rid,
        fam,
        R.NOT_EVALUABLE,
        "The claimed zone is not visible or the image is inconclusive; absence of damage "
        "cannot be concluded.",
        evidence_ids=refs,
        missing_prerequisites=("image showing the claimed zone",),
        limitations=lim,
        details=details,
    )


def _vis_severity(
    facts: CaseFacts, damaged: list[Observation], lim: tuple[str, ...]
) -> RuleFinding:
    rid, fam = "VIS-003", RuleFamily.VISUAL
    declared = facts.declared_severity
    sev_ev = facts.one(SemanticField.DECLARED_DAMAGE_SEVERITY)
    observed = [o for o in damaged if o.severity in SEVERITY_ORDER]
    if declared not in SEVERITY_ORDER or not observed:
        return _f(
            rid,
            fam,
            R.NOT_EVALUABLE,
            "Declared or observed severity unavailable.",
            missing_prerequisites=("declared and observed severity",),
        )
    top = max(observed, key=lambda o: SEVERITY_ORDER[o.severity])
    gap = abs(SEVERITY_ORDER[declared] - SEVERITY_ORDER[top.severity])
    refs = _ids(sev_ev.evidence_id if sev_ev else None, top.evidence_id)
    details = {"declared": declared, "observed": top.severity, "ordinal_gap": gap}
    if gap == 0:
        return _f(
            rid,
            fam,
            R.CONSISTENT,
            f"Declared and observed severity agree ({declared}).",
            evidence_ids=refs,
            limitations=lim,
            details=details,
        )
    if gap == 1:
        return _f(
            rid,
            fam,
            R.AMBIGUOUS,
            f"Declared severity '{declared}' and observed '{top.severity}' are adjacent "
            "categories; not material.",
            materiality=M.MINOR,
            evidence_ids=refs,
            limitations=lim,
            details=details,
        )
    return _f(
        rid,
        fam,
        R.CONTRADICTORY,
        f"Declared severity '{declared}' and observed '{top.severity}' are two categories apart.",
        materiality=M.MATERIAL,
        evidence_ids=refs,
        fraud_eligible=True,
        fraud_category=FraudCategory.VISUAL,
        root_cause="visual-severity",
        blocking=True,
        limitations=lim,
        details=details,
    )


# --- entry point ----------------------------------------------------------------------------


def run_crosscheck(
    facts: CaseFacts, config: ReasoningConfig, reference_index: ReferenceIndex | None = None
) -> CrossCheckResult:
    dup, docs, images = _duplicates(facts, reference_index)
    relevance = [_doc_relevance(facts, d) for d in docs]
    if not relevance:
        relevance = [
            _f("DOC-001", RuleFamily.DOCUMENTARY, R.NOT_APPLICABLE, "No repair document provided.")
        ]
    related = tuple(
        d for d, f in zip(docs, relevance, strict=False) if f.details.get("related", True)
    )
    gate = None
    if docs and not related:
        gate = (
            "The only repair document does not relate to the declared event (see DOC-001); "
            "its amount and date are not compared."
        )
    findings = [
        dup,
        *_merge_doc001(relevance),
        _financial(facts, related, gate, config),
        _chronology(facts, related, gate, config),
        _policy_period(facts),
        _coverage(facts),
        *_visual(facts, related, images, config),
    ]
    return CrossCheckResult(
        findings=tuple(findings),
        primary_documents=tuple(d.attachment_id for d in docs),
        related_documents=tuple(d.attachment_id for d in related),
    )


def _merge_doc001(findings: list[RuleFinding]) -> list[RuleFinding]:
    """One DOC-001 finding per claim: the most severe one (others kept in details)."""
    if len(findings) == 1:
        return findings
    order = [R.CONTRADICTORY, R.AMBIGUOUS, R.CONSISTENT, R.NOT_EVALUABLE, R.NOT_APPLICABLE]
    ranked = sorted(findings, key=lambda f: order.index(f.outcome))
    head = ranked[0]
    data = head.model_dump(mode="json")
    data["details"] = {
        **data["details"],
        "other_documents": [f.model_dump(mode="json")["details"] for f in ranked[1:]],
    }
    return [RuleFinding.model_validate(data)]

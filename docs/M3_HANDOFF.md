# M3 Handoff to M4

M3 exposes one entry point for M4: `reason_claim()`. It takes the M2 `ExtractionHandoff`
(or an M1 `InternalEvidenceStore`) and returns a `ReasoningResult`. M4 should not
re-implement any rule: decisions, fraud scoring, advice, replay and What-If are all
available as results or functions. M3 makes no API call and adds no dependency.

## Flow: M2 `ExtractionHandoff` -> M3 `ReasoningResult`

```
claims.json + policies.json            normalize_claim_file()      (M2 ingestion)
  -> ClaimContext                       extract_claim(mode=...)     (M2 agents)
  -> ExtractionHandoff (.store = InternalEvidenceStore: case evidence, provenance,
                        missing evidence, agent failures, simulated/live flags)
  -> reason_claim(handoff)                                          (M3)
       contract clauses added as evidence (ev-contract-c-0N)
       CrossCheck rules, clause applicability, FraudDNA
       EvidenceGraph + consistency issues + fraud assessment + M3 prerequisites
       TrustGate snapshot (frozen, digested)
       BlindJudge.decide(snapshot)          reads the snapshot only
       TrustGate L1 + L2 + L3 (RuleSemanticValidator)
       Resolution Advisor, replay manifest
  -> ReasoningResult
```

The handoff is never modified; every original evidence ID and provenance record is kept.

## Result contract

| `ReasoningResult` | Meaning for M4 |
|---|---|
| `status` | `decided`: decision passed L1, L2 **and** L3. `rejected`: a candidate decision failed TrustGate (`rejected_decision`, `validation.issues`, `errors`). `error`: no decision could be built (`errors`) |
| `l3_validated` / `validation_status` | The only safe publication test: `True` / `"l3_validated"` for a decision that passed L3. M1's `trust.gate.L3_IMPLEMENTED` stays `False` (L3 is injected, not built into the gate); do not use it |
| `decision` | M1 `ClaimDecision` (only when `l3_validated`) |
| `snapshot` | Frozen `ValidatedEvidenceStore`: evidence, `graph`, `consistency_issues`, `missing_evidence`, `fraud` |
| `graph` | `EvidenceGraph` (shortcut for `snapshot.store.graph`) |
| `analysis` | CrossCheck findings, `fraud_breakdown` (contributions, suppressed, ineligible, thresholds), clause assessments |
| `fraud_concern` | `low` / `intermediate` / `high` / `unknown`; the official `fraud_risk` shows intermediate as `low` |
| `recommended_actions` | Resolution Advisor output |
| `replay` | `ReplayManifest` |
| `hypothetical`, `simulated_evidence_included`, `excluded_simulated_evidence`, `notices` | Evidence status M4 must display |
| `config`, `reference_index` | Inputs the result was produced with (reused by What-If) |
| `latency_ms` | Wall-clock time of the call |

`official_decision(result)` returns the official-style JSON (evidence and clause
citations, `fraud_concern_level`, `validation_status`, `hypothetical`,
`simulated_evidence_included`) and returns `None` unless the result is L3-validated.

## Working example

Run from the repository root. This block is executed by
`tests/m3/test_handoff_doc.py`, so the imports and calls are kept working.

```python
from pathlib import Path

from vericlaim.agents.extraction import ExtractionHandoff, ExtractionMode, extract_claim
from vericlaim.core.decision import ClaimDecision
from vericlaim.ingestion.attachments import AttachmentLoader
from vericlaim.ingestion.normalizer import load_policy_register, normalize_claim_file
from vericlaim.reasoning.output import official_decision
from vericlaim.reasoning.replay import replay
from vericlaim.reasoning.service import ReasoningResult, reason_claim
from vericlaim.reasoning.whatif import AddRepairEstimate, ReplaceValue, what_if
from vericlaim.trust.gate import TrustGate
from vericlaim.trust.semantic import RuleSemanticValidator

# M2: claim file -> ExtractionHandoff (deterministic mode, no API call)
repo = Path.cwd()
policies = load_policy_register(repo / "data/synthetic-dataset/policies.json", display_root=repo)
loader = AttachmentLoader([repo / "data"], display_root=repo)
claims = normalize_claim_file(
    repo / "data/synthetic-dataset/claims.json", policies=policies, display_root=repo
)
handoffs: dict[str, ExtractionHandoff] = {
    ctx.claim.claim_id: extract_claim(ctx, loader=loader, mode=ExtractionMode.DETERMINISTIC)
    for ctx in claims.contexts
}

# M3: reasoning
result: ReasoningResult = reason_claim(handoffs["CLM-SYN-003"])
assert result.status == "decided"
assert result.l3_validated and result.validation_status == "l3_validated"
decision = result.decision
assert (decision.coverage_decision.value, decision.route.value) == ("undetermined", "fraud_review")

# Official-style output (None unless L3-validated)
out = official_decision(result)
assert out["fraud_risk"] == "high" and out["fraud_concern_level"] == "high"
assert {"C-01", "C-04"} <= set(out["cited_clauses"])

# FraudDNA score contributions
breakdown = result.analysis.fraud_breakdown
contributions = [(c.rule_id, c.category.value, c.weight) for c in breakdown.contributions]
assert contributions == [("FIN-001", "financial", 0.35), ("TMP-001", "temporal", 0.3)]
assert breakdown.score == 0.65 and result.fraud_concern == "high"

# EvidenceGraph serialization
graph = result.graph.model_dump(mode="json")
edges = {(r["relation_type"], r["rule_id"]) for r in graph["relations"]}
assert ("CONTRADICTS", "FIN-001") in edges and ("CONTRADICTS", "TMP-001") in edges

# Resolution Advisor
actions = [
    (a.priority, a.related_rule, a.requested_information) for a in result.recommended_actions
]
assert any(rule == "FIN-001" for _, rule, _ in actions)

# Evidence status: actual / simulated / hypothetical
assert not result.hypothetical and not result.simulated_evidence_included
evidence = result.snapshot.store.evidences
hypothetical_ids = [e.evidence_id for e in evidence if (e.attributes or {}).get("hypothetical")]
simulated_ids = [
    e.evidence_id
    for e in evidence
    if ((e.attributes or {}).get("provenance") or {}).get("simulated")
]
assert hypothetical_ids == [] and simulated_ids == []

# Decision Replay: same snapshot, configuration and contract -> identical
report = replay(result.snapshot, result.replay, result.config)
assert (report.kind, report.identical) == ("identical_replay", True)

# What-If (never a real decision): SYN-003 with the declared amount matching the estimate
comparison = what_if(result, (ReplaceValue(evidence_id="ev-form-declared-amount", value=1850),))
assert comparison.result.hypothetical is True
assert comparison.hypothetical["route"] == "human_review"  # TMP-001 remains
assert comparison.removed_material_findings == ("FIN-001",)
assert comparison.original_snapshot_digest == result.snapshot.content_digest

# What-If on SYN-002: only explicitly supplied values exist in the hypothetical estimate
syn002 = reason_claim(handoffs["CLM-SYN-002"])
estimate = AddRepairEstimate(
    amount=4200, currency="EUR", estimate_date="2026-11-21", parts=("front_bumper",)
)
scenario = what_if(syn002, (estimate,))
assert scenario.hypothetical["coverage_decision"] == "covered"
assert scenario.result.decision.explanation.startswith("[HYPOTHETICAL SCENARIO")

# Validation failures: a tampered decision (fraud review skipped) is rejected by L3
tampered = ClaimDecision.model_validate(
    {**decision.model_dump(mode="json"), "route": "human_review"}
)
issues = RuleSemanticValidator(result.config).validate(tampered, result.snapshot)
assert [i.message for i in issues] == ["high fraud risk must be routed to fraud review"]
gate_result = TrustGate().validate_decision(
    tampered, result.snapshot, semantic_validator=RuleSemanticValidator(result.config)
)
assert not gate_result.valid
failures = [(i.level.value, i.code.value, i.path, i.message) for i in gate_result.issues]
assert failures
```

A `rejected` result from `reason_claim()` carries the same information:
`result.rejected_decision` (never to be shown as a decision), `result.validation.issues`
(`level`, `code`, `path`, `message`, `refs`) and `result.errors` (`StructuredError`).

## Signatures

```python
reason_claim(source: ExtractionHandoff | InternalEvidenceStore, *,
             config: ReasoningConfig = DEFAULT_CONFIG,
             contract: Contract | None = None,            # default: official synthetic policy
             reference_index: ReferenceIndex | None = None,  # explicit claim history (DOC-002)
             hypothetical: bool = False) -> ReasoningResult

official_decision(result: ReasoningResult) -> dict | None

replay(snapshot, manifest, config, *, contract: Contract | None = None,
       reference_index: ReferenceIndex | None = None,
       check_reference_index: bool = False) -> ReplayReport

what_if(original: ReasoningResult, changes: tuple[AddRepairEstimate | ReplaceValue |
        AddObservation, ...], *, config: ReasoningConfig | None = None,
        contract: Contract | None = None) -> WhatIfComparison

RuleSemanticValidator(config).validate(decision, snapshot) -> tuple[ValidationIssue, ...]
RuleBasedBlindJudge(config).decide(snapshot) -> ClaimDecision
```

Imports: `vericlaim.reasoning.{service, output, replay, whatif, config, advisor}`,
`vericlaim.trust.semantic`, `vericlaim.decision.blind_judge`,
`vericlaim.consistency.crosscheck` (`ReferenceIndex`, `ReferenceEntry`),
`vericlaim.retrieval.contract` (`load_contract`, `parse_contract`).

## Rules for M4

- Publish a decision only when `result.l3_validated` is True.
- Show `fraud_concern` next to `fraud_risk`: an `intermediate` concern is a human-review
  case, not a low-risk automatic decision.
- Label any result with `hypothetical` or `simulated_evidence_included` set. What-If
  results are simulations: never store or present them as claim decisions.
- Pass a `ReferenceIndex` with `kind="reference_history"` only for a genuine claim
  history. Its effect is frozen in the snapshot; `replay(..., reference_index=...)`
  reports a different index as a new scenario.
- Change weights or thresholds only through `ReasoningConfig`; a different configuration
  is a different `config_hash`, and replay reports `new_scenario`.

## Run instructions

```
uv sync
uv run python scripts/m3_reason.py                     # official claims, deterministic M2 extraction
uv run python scripts/m3_reason.py --fixtures          # M2 fixtures (SIMULATED images)
uv run python scripts/m3_reason.py --handoff a.json    # saved ExtractionHandoff file(s)
uv run python scripts/m3_evaluate.py                   # benchmarks, ablation, sensitivity
uv run pytest -p no:cacheprovider tests/m3
```

`results/m3/benchmark.json` (committed) holds per-case outcomes and metrics.
`results/m3/evaluation.json` and the per-claim folders are local runtime outputs.

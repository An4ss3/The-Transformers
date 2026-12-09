# Architecture

This document describes the target architecture. Items marked **(M1)** exist in code now; the
rest are responsibilities assigned to later milestones.

## Processing flow

```mermaid
flowchart TD
    A[Claim intake] --> B[Validation and normalization<br/>NormalizedClaim]
    B -->|invalid_input| X[Rejected, observable error]
    B --> O[Deterministic orchestrator]
    O --> F[Form Agent]
    O --> D[Document Agent]
    O --> V[Vision Agent]
    P[(Provider interface<br/>Gemini / MockProvider)] -.-> D
    P -.-> V
    F --> EV[Evidence validation<br/>TrustGate L1]
    D --> EV
    V --> EV
    EV --> ES[InternalEvidenceStore]
    R[Contract retrieval BM25<br/>ev-contract-*] --> ES
    ES --> CC[CrossCheck AI]
    CC --> G[EvidenceGraph enrichment]
    G --> FD[FraudDNA]
    FD --> TG1[TrustGate L1 + L2]
    TG1 --> S[[ValidatedEvidenceStore<br/>frozen snapshot]]
    S --> J[BlindJudge]
    J --> TG2[TrustGate L1 + L2 + L3]
    TG2 -->|valid| OUT[ClaimDecision + official projection]
    TG2 -->|citation_invalid / semantic_validation_failed| HR[Human review route]
    OUT --> AU[Audit trail JSONL + dashboard]
    ES -.->|to_official| OFF[Official EvidenceStore JSON<br/>validated by jsonschema]
```

## Module boundaries

| Package | Owns | May import |
| --- | --- | --- |
| `vericlaim.core` **(M1)** | Pure contracts: enums, claim, evidence, relations, agent result, fraud, decision, errors, trace, config | `pydantic`, `pydantic-settings` only |
| `vericlaim.evidence` **(M1)** | Official model and schema validation, internal store, integrity checks, clause mapping, snapshots | `core`, `jsonschema` |
| `vericlaim.providers` **(M1)** | Provider protocol, `MockProvider` (Gemini adapter in M2) | `core`, `jsonschema` |
| `vericlaim.agents` **(M1 interface)** | `EvidenceAgent` protocol and result helpers; concrete agents in M2 | `core`, `providers` |
| `vericlaim.trust` **(M1 L1/L2)** | `TrustGate`, `ValidationResult`, `SemanticValidator` protocol | `core`, `evidence` |
| `vericlaim.decision` **(M1 interface)** | `BlindJudge` protocol and input guard; algorithm in M3 | `core`, `evidence` |
| `vericlaim.ingestion` | Raw input parsing, path containment, file existence, `NormalizedClaim` normalizer (M2) | `core` |
| `vericlaim.retrieval` | Clause parsing and BM25 retrieval (M3) | `core`, `evidence` |
| `vericlaim.consistency` | CrossCheck rules (M3) | `core`, `evidence` |
| `vericlaim.fraud` | FraudDNA rules and weights (M3) | `core`, `evidence` |
| `vericlaim.pipeline` | Deterministic orchestrator (M4) | everything above |
| `vericlaim.observability` | Trace persistence (M4) | `core` |
| `vericlaim.api` | FastAPI (M4) | `pipeline` |
| `app/` | Streamlit dashboard (M4) | `api` or `pipeline` |

Rules: `core` never imports from other VeriClaim packages, any AI SDK or any UI framework. No
package imports `pipeline` except `api`. There are no circular imports.

## Data flow

1. Ingestion turns one of the two official input shapes into a `NormalizedClaim`. Structural
   errors stop here with `invalid_input`. Missing information is recorded as information gaps.
2. The orchestrator calls each agent's `run(claim) -> AgentResult`. Agents never raise for
   expected failures; they return `failed`/`partial`/`skipped` with structured errors.
3. Evidence from successful and partial results is added to an `InternalEvidenceStore`.
   Failures go to `agent_failures`, required-but-absent evidence to `missing_evidence`.
4. Retrieval adds clause evidence (`ev-contract-c-01`...). CrossCheck adds consistency issues
   and `CONTRADICTS`/`SUPPORTS` relations. FraudDNA writes a `FraudAssessment`.
5. `TrustGate.create_snapshot` runs L1 + L2 and returns a frozen `ValidatedEvidenceStore`.
6. BlindJudge reads only that snapshot and returns a `ClaimDecision`.
7. `TrustGate.validate_decision` checks the decision against the snapshot. An invalid decision is
   rejected, never patched. The orchestrator can request one regeneration and otherwise routes to
   human review.

## BlindJudge isolation boundary

- Signature: `decide(snapshot: ValidatedEvidenceStore) -> ClaimDecision`.
- The snapshot contains no attachment list, no file content and no provider client. Attachment
  references survive only as `source_ref` strings.
- `require_blind_input` rejects anything else (claims, internal stores, dicts, bytes) and any
  snapshot whose digest no longer matches its content.
- Test evidence: `tests/integration/test_snapshot.py` reloads a snapshot in an empty directory
  with file opening blocked.

## TrustGate validation layers

| Layer | Status | Checks |
| --- | --- | --- |
| L1 structural | **Implemented (M1)** | Pydantic types, enums, bounds, required fields, decision invariants; official projection validated against the original JSON Schema |
| L2 referential | **Implemented (M1)** | Unique evidence/relation/signal/issue IDs; citations, reasoning, graph, fraud-signal, consistency-issue and `derived_from` references exist; `GOVERNED_BY` targets are contract evidence; contractual signals cite non-contract evidence; decision and store claim IDs and fraud fields match |
| L3 semantic | **Interface only** | `SemanticValidator.validate(decision, snapshot)`. Rule-to-evidence applicability is M3 |

## Future component responsibilities

- **Form Agent (M2)**: deterministic mapping of claim fields to `form` evidence.
- **Document Agent (M2)**: PyMuPDF or text parsing; optional Gemini structured extraction.
- **Vision Agent (M2)**: Gemini multimodal extraction behind the provider interface; offline mock.
- **Contract retrieval (M3)**: section-aware clause parsing and BM25.
- **CrossCheck AI (M3)**: date, amount, damage-zone and incident-type cross-checks.
- **FraudDNA (M3)**: versioned rule weights and thresholds, each signal citing evidence.
- **BlindJudge (M3)**: deterministic rules with a documented precedence (see
  [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md), open questions).
- **What-If Analysis (optional)**: simulations on copies only; never modifies real evidence.

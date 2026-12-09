# Project context — VeriClaim by The Transformers

> **Evidence-First AI — Every decision has a proof. Every doubt has a reason.**

## Hackathon

- Event: AXA HackShield Graduate Hackathon 2026, Data & AI Challenge.
- Subject: VeriClaim, an automobile claim triage and arbitration prototype that turns a claim
  file into an explainable, evidence-grounded and traceable decision (root `BRIEF.md`).
- Deadline: 11 December 2026. Team target: submission ready before noon.
- Scoring (root `EVALUATION.md`, 100 points): prototype 25, multimodal 20, fraud and decision 15,
  evaluation 15, traceability 10, code and docs 10, presentation 5.

## Team

- Team name: The Transformers. Two developers sharing the fork `An4ss3/The-Transformers`.
- Single shared development and submission branch: `BRANCH_The-Transformers`
  (see [COLLABORATION.md](COLLABORATION.md)).

## Official constraints (from the root documents)

- The arbiter reads only the EvidenceStore, never raw files (`README.md`, `ARCHITECTURE.md`).
- Every decision assertion cites an existing `evidence_id` (`README.md`).
- Invalid output is rejected explicitly and stays observable (`README.md`).
- The coordinator is code; no LLM decides which control steps run (`ARCHITECTURE.md`).
- Minimum error states: `invalid_input`, `low_quality`, `extraction_failed`, `citation_invalid`,
  `needs_human_review` (`ARCHITECTURE.md`).
- Synthetic data only, no secrets in Git, licenses checked (`DATASETS.md`).
- `contracts/evidence-store.schema.json` is the official EvidenceStore contract. It is never
  modified.
- The four `CLM-SYN-*` cases plus at least one perturbation must be processed
  (`EVALUATOR_GUIDE.md`, `RESULTS_EXPECTATIONS.md`).

## Approved stack

Python 3.12 · uv · Pydantic v2 · jsonschema · pytest · Ruff. Planned for later milestones:
Gemini API free tier (behind a provider interface), PyMuPDF, BM25, FastAPI, Streamlit, Pandas,
scikit-learn, JSON/JSONL persistence.

Not used: Ollama, LangChain, CrewAI, Supabase, Langfuse, Docker, vector databases, PyTorch/CUDA.

## Zero-budget constraint

No paid API usage. Everything must run offline with the `MockProvider`; Gemini is optional, uses
only the free tier and must degrade gracefully when unavailable or rate-limited. Developer B's
laptop has limited resources, so no local model is required.

## Components

| Component | Responsibility | Package |
| --- | --- | --- |
| Form / Document / Vision agents | Extract structured, provenance-tagged evidence from one modality each | `agents`, `providers` |
| EvidenceStore | Typed store of evidence; official AXA projection | `evidence` |
| EvidenceGraph | Typed relations `SUPPORTS`, `CONTRADICTS`, `DERIVED_FROM`, `GOVERNED_BY` | `core.relations` |
| Contract retrieval | Find relevant clauses (BM25) and expose them as `ev-contract-*` evidence | `retrieval` |
| CrossCheck AI | Cross-modal consistency analysis | `consistency` |
| FraudDNA | Explainable fraud-risk decomposition into evidence-backed signals | `fraud` |
| BlindJudge | Deterministic decision from a validated snapshot only | `decision` |
| TrustGate | L1 structural, L2 referential, L3 semantic validation | `trust` |
| What-If Analysis | Optional: simulate which missing information would change the outcome, without touching real evidence or decisions | future |

## Current milestone

**M1 — Core Architecture & Shared Contracts: closed** after supervisor review. Contracts,
validation foundations, interfaces and tests only. No extraction, retrieval, scoring or decision
logic. Next: M2 and M3 in parallel. See [MILESTONES.md](MILESTONES.md) and
[HANDOFF.md](HANDOFF.md).

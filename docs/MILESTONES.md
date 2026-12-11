# Milestones

Each milestone ends with a report reviewed by the external supervisor. Nothing is pushed before
approval.

| Milestone | Scope | Status |
| --- | --- | --- |
| **M0** Repository & Technical Audit | Clone fork, configure remotes, create `BRANCH_The-Transformers`, audit official docs, schema and datasets | Done (reviewed) |
| **M1** Core Architecture & Shared Contracts | Bootstrap (uv, src layout), Pydantic contracts, official schema compatibility, EvidenceGraph, agent/provider interfaces, `MockProvider`, TrustGate L1/L2 + L3 interface, error and trace contracts, docs, foundation tests | Implemented, approved (closed after supervisor review) |
| **M2** Multimodal Evidence Extraction | Claim normalizer for both input shapes, path containment and file checks, Form/Document/Vision agents, Gemini adapter (free tier) with mock fallback, PyMuPDF/text parsing | Functionally complete: document, vision and dual-schema Gemini integration live verified; vision accuracy not evaluated; VehiDE deferred |
| **M3** Reasoning & Decision Intelligence | Clause parsing and BM25 retrieval, CrossCheck AI rules, EvidenceGraph enrichment, FraudDNA rules and thresholds, BlindJudge algorithm, L3 semantic validation | Done (see `M3_REASONING_INTELLIGENCE.md`) |
| **M4** End-to-End Integration & Application | Deterministic orchestrator, retries and error states, JSONL audit trail, FastAPI backend, Streamlit dashboard, `results/example-decision.json` | Implemented, published (see `M4_APPLICATION.md`, `QUICKSTART.md`) |
| **M5** Evaluation, Security & Robustness | Hidden split and perturbation generator, decision/routing/fraud/extraction metrics, latency and cost, adversarial tests (prompt injection in documents), security review | Implemented, pending supervisor approval (see `M5_EVALUATION.md`); live benchmark pending authorization |
| **M6** Final Submission | Team README, limits/cost/latency documentation, `SUBMISSION.md` checklist, 5-8 minute demo | Not started |

M2 and M3 may be developed concurrently after M1 approval, because both consume only the M1
contracts (`NormalizedClaim`, `AgentResult`, `InternalEvidenceStore`, `ValidatedEvidenceStore`,
`ClaimDecision`). M3 can be built against hand-written evidence stores before M2 agents exist.

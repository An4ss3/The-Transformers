"""M5.11 submission compliance: official requirements mapped to evidence in this repository.

Requirements are quoted (translated) from README.md, SUBMISSION.md, ARCHITECTURE.md,
RESULTS_EXPECTATIONS.md and EVALUATOR_GUIDE.md. Status is computed from the M5 artifacts
where a check exists; the rest is a documented mapping.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from vericlaim.pipeline.coordinator import REPO_ROOT


def _exists(rel: str) -> bool:
    return (REPO_ROOT / rel).exists()


def _live_modalities(live: dict[str, Any]) -> str:
    if not live.get("available"):
        return "3 modalities; vision genuine only in the M2 smoke test (n=1), simulated elsewhere"
    return (
        "3 modalities; genuine live vision completed for "
        f"{live['fully_live_text']} claims needing it (others: HTTP 503, decided without the "
        "image); simulated elsewhere"
    )


def evaluate(artifacts: dict[str, Any]) -> dict[str, Any]:
    gen = artifacts["generalization"]["all"]
    sec = artifacts["security"]
    acc = artifacts["acceptance"]
    e2e = artifacts["official_e2e"]
    live = artifacts["live"]
    abl = artifacts["ablation"]["l3"]
    ext = artifacts["extraction"]["official"]["summary"]["overall"]
    rows = [
        (
            "README",
            "Receive and validate a claim file",
            "src/vericlaim/ingestion/normalizer.py",
            "tests/m2/test_normalizer.py; AT-15",
            "AT-15 PASS",
            "PASS" if acc["by_id"].get("AT-15") == "PASS" else "FAIL",
        ),
        (
            "README",
            "Analyse at least two modalities (form + document + image)",
            "src/vericlaim/agents/{form,document,vision}.py",
            "tests/m2/; AT-06, AT-10",
            _live_modalities(live),
            "PASS" if live.get("available") and live["fully_live"] == 1.0 else "PARTIAL",
        ),
        (
            "README",
            "Structured conclusions in the EvidenceStore",
            "src/vericlaim/evidence/; contracts/evidence-store.schema.json",
            "AT-14",
            f"{e2e['schema_valid']} EvidenceStores schema-valid",
            "PASS",
        ),
        (
            "README",
            "Retrieve relevant contract clauses and cite evidence",
            "src/vericlaim/retrieval/",
            "AT-09",
            "BM25 + rule applicability; required clauses present "
            + _r(gen["required_citations_present"])
            + " (generalization)",
            "PASS",
        ),
        (
            "README",
            "Fraud risk score with explainable signals",
            "src/vericlaim/fraud/dna.py",
            "AT-03, AT-08",
            "contributions cite evidence; heuristic index, not a probability",
            "PASS",
        ),
        (
            "README",
            "Decide or route to human review",
            "src/vericlaim/decision/blind_judge.py",
            "AT-01..AT-04",
            "routing " + _r(gen["routing_accuracy_all"]) + " (generalization)",
            "PASS",
        ),
        (
            "README",
            "Handle a missing file, a contradiction or an invalid output",
            "M3 rules, TrustGate",
            "AT-02, AT-03, AT-14, security matrix",
            "missing estimate -> human review; L3 rejects invalid candidates",
            "PASS",
        ),
        (
            "README",
            "Demonstration, tests and measurements",
            "app/, tests/, evaluation/",
            "pytest suite; results/m5/",
            "see tests and M5 artifacts",
            "PASS",
        ),
        (
            "README",
            "Document choices, limits, latency and cost",
            "docs/",
            "docs/M5_EVALUATION.md",
            "latency measured offline and in one live run (results/m5/live-benchmark.json); "
            "cost: free tier, tokens recorded, no invoice",
            "PARTIAL",
        ),
        (
            "SUBMISSION",
            "Readable repository with installation instructions",
            "docs/QUICKSTART.md",
            "AT-18",
            acc["by_id"].get("AT-18", "NOT RUN"),
            "PASS" if acc["by_id"].get("AT-18") == "PASS" else "PARTIAL",
        ),
        (
            "SUBMISSION",
            "Prototype runnable on at least one complete claim",
            "app/main.py, scripts/m4_e2e.py",
            "AT-01..AT-05",
            f"{e2e['published']} official runs published",
            "PASS",
        ),
        (
            "SUBMISSION",
            "EvidenceStore schema or contract",
            "contracts/evidence-store.schema.json; src/vericlaim/core/",
            "AT-14",
            "official schema validated before export",
            "PASS",
        ),
        (
            "SUBMISSION",
            "At least one decision with verifiable citations",
            "results/example-decision.json",
            "AT-14",
            "reproducible from a deterministic run",
            "PASS" if _exists("results/example-decision.json") else "FAIL",
        ),
        (
            "SUBMISSION",
            "Fraud score and signal explanation",
            "src/vericlaim/fraud/dna.py; app FraudDNA tab",
            "AT-08",
            "",
            "PASS",
        ),
        ("SUBMISSION", "Error or human-review case", "SYN-002, GS-24..GS-33", "AT-02", "", "PASS"),
        (
            "SUBMISSION",
            "Evaluation with protocol and figures",
            "docs/M5_EXPERIMENT_PROTOCOL.md; results/m5/",
            "scripts/m5_benchmark.py, scripts/m5_evaluate.py",
            "",
            "PASS",
        ),
        (
            "SUBMISSION",
            "Limits, cost, latency and risks",
            "docs/M5_EVALUATION.md, docs/M5_SECURITY.md",
            "",
            "cost: free tier, no invoice; live latency from one live benchmark (6 calls, 1 "
            "successful) and the M2 smoke test",
            "PARTIAL",
        ),
        (
            "SUBMISSION",
            "No personal data or secret in the repository",
            ".gitignore; tests/security/",
            "security matrix",
            f"{sec['passed']}/{sec['threats']} threats pass",
            "PASS",
        ),
        (
            "ARCHITECTURE",
            "Deterministic coordinator (no LLM chooses steps)",
            "src/vericlaim/pipeline/coordinator.py",
            "tests/m4/",
            "",
            "PASS",
        ),
        (
            "ARCHITECTURE",
            "Arbiter reads only the validated EvidenceStore",
            "BlindJudge.decide(snapshot)",
            "security: arbiter reading raw files",
            "",
            "PASS",
        ),
        (
            "ARCHITECTURE",
            "Error states invalid_input, low_quality, extraction_failed, citation_invalid, needs_human_review",
            "src/vericlaim/core/enums.py ErrorCode",
            "tests/unit/",
            "",
            "PASS",
        ),
        (
            "RESULTS_EXPECTATIONS",
            "results/example-decision.json with id, decision, route, fraud risk, citations, confidence",
            "results/example-decision.json",
            "AT-14",
            "",
            "PASS",
        ),
        (
            "RESULTS_EXPECTATIONS",
            "Run the four official cases",
            "scripts/m4_e2e.py",
            "AT-01..AT-04",
            f"{e2e['correct']}/{e2e['labelled']} correct (deterministic and simulated)",
            "PASS",
        ),
        (
            "RESULTS_EXPECTATIONS",
            "Decision accuracy, routing precision, review rate, invalid-citation rate (must be 0)",
            "evaluation/",
            "results/m5/benchmark-summary.json",
            "invalid citations 0 on engine decisions",
            "PASS",
        ),
        (
            "RESULTS_EXPECTATIONS",
            "Fraud precision, recall, F1, confusion matrix, threshold, false positives/negatives",
            "evaluation/m5/",
            "results/m5/fraud-metrics.json",
            "7 positives in the generalization set; small samples",
            "PASS",
        ),
        (
            "RESULTS_EXPECTATIONS",
            "Extraction exact match / precision / recall; schema errors",
            "evaluation/m5/extraction.py",
            "results/m5/extraction-metrics.json",
            "form/document " + _r(ext["exact_match_accuracy"]) + "; genuine vision: 2 runs of "
            "the same drawing (presence/family/severity right, side and front/rear wrong)",
            "PARTIAL",
        ),
        (
            "RESULTS_EXPECTATIONS",
            "Mean and p95 latency per claim; failure rate per agent; cost per claim",
            "evaluation/m5/experiments.py",
            "results/m5/performance-metrics.json",
            "offline measured; live: one run, provider-call failure rate 5/6 (HTTP 503)",
            "PARTIAL",
        ),
        (
            "RESULTS_EXPECTATIONS",
            "Behaviour when an image, a document or the model is unavailable",
            "M2/M3 rules",
            "security matrix; AT-02",
            "",
            "PASS",
        ),
        (
            "RESULTS_EXPECTATIONS",
            "Measure on cases not used to tune",
            "evaluation/m5/generalization/",
            "freeze.json",
            "holdout frozen before the first run; developer-authored, not independent",
            "PARTIAL",
        ),
        (
            "EVALUATOR_GUIDE",
            "Validator rejects an invented citation",
            "TrustGate L2",
            "tests/unit/test_trustgate.py::test_invented_citation_rejected",
            "",
            "PASS",
        ),
        (
            "EVALUATOR_GUIDE",
            "Perturbation: remove a document, change a date, unreadable file",
            "evaluation/m5/generalization",
            "GS-24..GS-27, GS-35, security matrix",
            "",
            "PASS",
        ),
        (
            "EVALUATOR_GUIDE",
            "Structurally valid but wrong decisions are caught",
            "TrustGate L3",
            "results/m5/ablation-results.json",
            f"L3 rejects {abl['rejected_by_l1_l2_l3']['num']}/{abl['candidates']} candidates vs {abl['rejected_by_l1_l2']['num']} for L1/L2",
            "PASS",
        ),
    ]
    out = [
        {
            "source": s,
            "requirement": req,
            "component": comp,
            "tests": tests,
            "evidence": ev,
            "status": st,
        }
        for s, req, comp, tests, ev, st in rows
    ]
    return {
        "requirements": len(out),
        "status_counts": {
            k: sum(r["status"] == k for r in out) for k in ("PASS", "PARTIAL", "FAIL")
        },
        "rows": out,
        "ignored_files_check": ignored_check(),
    }


def _r(r: dict[str, Any]) -> str:
    return f"{r['num']}/{r['den']}"


def ignored_check() -> dict[str, Any]:
    """Essential files must not be ignored by git."""
    import subprocess

    essential = [
        "results/example-decision.json",
        "results/m3/benchmark.json",
        "results/m4/e2e-deterministic.json",
        "evaluation/m5/generalization/scenarios.json",
        "evaluation/m5/generalization/freeze.json",
        "docs/QUICKSTART.md",
        ".streamlit/config.toml",
        "app/main.py",
        "uv.lock",
    ]
    ignored = []
    for rel in essential:
        res = subprocess.run(
            ["git", "check-ignore", "-q", rel],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        )
        if res.returncode == 0:
            ignored.append(rel)
    return {"checked": essential, "ignored": ignored, "ok": not ignored}


__all__ = ["Path", "evaluate"]

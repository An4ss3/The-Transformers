"""M5 genuine live benchmark: accounting, provider diagnosis, SYN-001 analysis, replay.

Everything here is OFFLINE. It reads the preserved first live run
(``results/m5/live-baseline/run-01``, written once and never overwritten) and re-runs only
the reasoning on its saved handoffs. No provider is created and no request is sent.

* ``baseline_integrity``: every preserved file still matches the hash in its manifest.
* ``provider_diagnosis``: one row per recorded provider call, classified from the
  recorded HTTP status, outcome code and agent error (never from the run marker).
* ``syn001``: the genuine SYN-001 evidence, its visual findings, and the exact chain from
  findings to coverage, route, eligible amount and citations, compared with the
  deterministic and simulated runs of the same claim and with the hand reference.
* ``replay``: the saved live evidence re-reasoned with the current code. This evaluates
  reasoning on previously extracted live evidence; it is NOT a new live extraction.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from evaluation.m4.e2e import reevaluate
from evaluation.m5.common import RESULTS, latency, offline_coordinator, ratio
from vericlaim.agents.extraction import ExtractionHandoff
from vericlaim.pipeline.coordinator import REPO_ROOT, Coordinator
from vericlaim.pipeline.models import AnalysisRequest, AnalysisRun, RunMode

BASELINE = RESULTS / "live-baseline" / "run-01"
REFERENCE = REPO_ROOT / "evaluation" / "m5" / "reference" / "official_extraction_reference.json"
OFFICIAL_STORE = REPO_ROOT / "data" / "sample-claim" / "expected-evidence-store.json"
_ROW_KEYS = (
    "marker",
    "live_status",
    "coverage",
    "route",
    "fraud_risk",
    "fraud_score",
    "eligible_amount_eur",
    "cited_clauses",
    "validation_status",
    "correct",
    "mismatches",
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def available() -> bool:
    return (BASELINE / "MANIFEST.json").exists()


def manifest() -> dict[str, Any]:
    return json.loads((BASELINE / "MANIFEST.json").read_text(encoding="utf-8"))


def _matches_baseline_hash(path: Path, expected: str) -> bool:
    if not path.is_file():
        return False
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() == expected:
        return True
    if path.suffix != ".json":
        return False
    # The original Windows manifest used CRLF. Git can check out the same JSON with LF.
    lf = data.replace(b"\r\n", b"\n")
    crlf = lf.replace(b"\n", b"\r\n")
    return expected in {hashlib.sha256(lf).hexdigest(), hashlib.sha256(crlf).hexdigest()}


def baseline_integrity() -> dict[str, Any]:
    files = manifest()["files"]
    bad = [
        name
        for name, meta in files.items()
        if not _matches_baseline_hash(BASELINE / name, meta["sha256"])
    ]
    return {"files": len(files), "hash_mismatches": bad, "intact": not bad}


def _handoffs() -> list[ExtractionHandoff]:
    return [
        ExtractionHandoff.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted((BASELINE / "live").glob("*.handoff.json"))
    ]


def classify(outcome: str, http_status: int | None, message: str) -> str:
    """Failure category from what was recorded (status code, outcome code, message)."""
    text = message.lower()
    if outcome == "success":
        return "local_semantic_validation_failure" if "output rejected" in text else "success"
    if http_status == 429 or outcome == "rate_limit_exceeded":
        return "quota_or_rate_limit_429" if http_status == 429 else "budget_refused_not_sent"
    if http_status == 503:
        return "provider_unavailable_503"
    if http_status is not None and 500 <= http_status < 600:
        return f"provider_server_error_{http_status}"
    if http_status == 400:
        return "request_or_schema_rejected_400"
    if "timed out" in text:
        return "timeout"
    if outcome == "schema_invalid":
        return "invalid_model_output"
    return f"other:{outcome}"


def provider_diagnosis() -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    previous_end: float | None = None
    for h in _handoffs():
        atts = {a.attachment_id: a for a in h.claim.attachments}
        vision = next((a for a in h.agents if a.agent_name == "vision-agent"), None)
        errors = {e.attachment_id: e.message for e in (vision.errors if vision else ())}
        semantic = [e.message for a in h.agents for e in a.errors if "output rejected" in e.message]
        start = vision.metadata.started_at.timestamp() if vision else None
        gap = None
        if start is not None and previous_end is not None and h.provider_calls:
            gap = round((start - previous_end) * 1000, 1)
        if vision is not None and h.provider_calls:
            previous_end = vision.metadata.finished_at.timestamp()
        for i, c in enumerate(h.provider_calls):
            att_id = c.request_id.removeprefix(f"req-{h.claim_id.lower()}-").removesuffix("-vision")
            att = atts.get(att_id)
            source = (REPO_ROOT / Path(h.source_file).parent / att.source_ref) if att else None
            message = errors.get(att_id, "; ".join(semantic) if c.outcome == "success" else "")
            rows.append(
                {
                    "claim_id": h.claim_id,
                    "attachment_id": att_id,
                    "attachment": Path(att.source_ref).name if att else None,
                    "attachment_sha256": _sha(source) if source and source.exists() else None,
                    "task": c.task,
                    "model": c.model,
                    "outcome": c.outcome,
                    "http_status": c.http_status,
                    "category": classify(c.outcome, c.http_status, message),
                    "message": message or None,
                    "latency_ms": c.latency_ms,
                    "attempts": c.attempts,
                    "prompt_tokens": c.prompt_tokens,
                    "output_tokens": c.output_tokens,
                    "thoughts_tokens": c.thoughts_tokens,
                    "total_tokens": c.total_tokens,
                    "gap_before_ms": gap if i == 0 else 0.0,
                }
            )
    calls = len(rows)
    ok = sum(r["outcome"] == "success" for r in rows)
    by_input: dict[str, dict[str, Any]] = {}
    for r in rows:
        g = by_input.setdefault(
            r["attachment_sha256"] or "unknown",
            {"attachment": r["attachment"], "calls": 0, "succeeded": 0, "claims": []},
        )
        g["calls"] += 1
        g["succeeded"] += r["outcome"] == "success"
        g["claims"].append(r["claim_id"])
    categories: dict[str, int] = {}
    for r in rows:
        categories[r["category"]] = categories.get(r["category"], 0) + 1
    failed = [r for r in rows if r["outcome"] != "success"]
    return {
        "calls": calls,
        "succeeded": ok,
        "success_rate": ratio(ok, calls),
        "categories": categories,
        "failed_latency_ms": latency(r["latency_ms"] for r in failed),
        "timeout_configured_s": float(manifest()["configuration"].get("AI_TIMEOUT_SECONDS", 0)),
        "retries_configured": int(manifest()["configuration"].get("AI_MAX_RETRIES", 0)),
        "same_input_outcomes": by_input,
        "rows": rows,
        "findings": [
            "All 5 failures are HTTP 503 UNAVAILABLE returned by the provider (no 429, no 400, "
            "no timeout, no invalid output, no local validation failure).",
            "Failures returned after 1.4-6.6 s, far below the 30 s timeout: the server "
            "answered and refused; the client did not time out.",
            "The same file (damage-left-side.svg), prompt version and generation schema failed "
            "twice (CLM-DEMO-001 att-1, CLM-SYN-003 att-1) and succeeded once (CLM-SYN-001): "
            "request content or complexity does not explain the failures.",
            "Requests were sequential with no pacing (gaps of about 0.1 s between claims). "
            "No 429 was returned, so there is no evidence of per-minute quota exhaustion; "
            "pacing may still reduce load but cannot be shown to help from these data.",
            "AI_MAX_RETRIES=0: every 503 was final although the provider class already "
            "supports a bounded retry with backoff for 503.",
            "The recorded message 'service unavailable' is a fixed client label; the "
            "provider's own text was not kept. The provider now appends it (sanitized) to "
            "5xx errors, so a future run records the actual cause.",
        ],
    }


def _row(run: AnalysisRun) -> dict[str, Any]:
    from evaluation.m4.e2e import labels, row

    r = row(run, labels().get(run.claim_id))
    return {k: r.get(k) for k in _ROW_KEYS}


def _image_evidence(run: AnalysisRun) -> list[dict[str, Any]]:
    out = []
    for e in run.reasoning.snapshot.store.evidences if run.reasoning else ():
        if e.source_type.value != "image":
            continue
        a = e.attributes
        out.append(
            {
                "evidence_id": e.evidence_id,
                "value": a.get("value"),
                "observation_status": a.get("observation_status"),
                "part": a.get("damage_part"),
                "damage_type": a.get("damage_type"),
                "severity": a.get("damage_severity"),
                "view": a.get("view"),
                "quality_state": a.get("quality_state"),
                "model_reported_confidence": a.get("model_reported_confidence"),
                "confidence_used": e.confidence,
                "bbox": a.get("bbox"),
                "simulated": bool(e.provenance() and e.provenance().simulated),
            }
        )
    return out


def _visual_findings(run: AnalysisRun) -> list[dict[str, Any]]:
    a = run.reasoning.analysis if run.reasoning else None
    if a is None:
        return []
    return [
        {
            "rule_id": f.rule_id,
            "outcome": f.outcome.value,
            "materiality": f.materiality.value,
            "blocking": f.blocking,
            "fraud_eligible": f.fraud_eligible,
            "evidence_ids": list(f.evidence_ids),
            "limitations": list(f.limitations),
            "details": f.details,
        }
        for f in a.crosscheck.findings
        if f.rule_id.startswith("VIS")
    ]


def _clauses(run: AnalysisRun) -> dict[str, str]:
    a = run.reasoning.analysis if run.reasoning else None
    return {c.clause_id: c.applicability.value for c in a.clauses} if a else {}


def syn001(coord: Coordinator, live_run: AnalysisRun) -> dict[str, Any]:
    det = coord.analyze(AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.DETERMINISTIC))
    sim = coord.analyze(AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.SIMULATION))
    ref = json.loads(REFERENCE.read_text(encoding="utf-8"))["vision"]["damage-left-side.svg"]
    official = json.loads(OFFICIAL_STORE.read_text(encoding="utf-8"))
    official_image = [e for e in official.get("evidences", []) if e.get("source_type") == "image"]
    d = live_run.reasoning.decision if live_run.reasoning else None
    validation = live_run.reasoning.validation if live_run.reasoning else None
    live_images = _image_evidence(live_run)
    damaged = [e for e in live_images if e["observation_status"] == "damage_visible"]
    return {
        "claim_id": live_run.claim_id,
        "inputs": {
            "claim": "data/synthetic-dataset/claims.json /0: collision on 2026-11-17, "
            "'Lateral impact while parking.', declared 1850 EUR, policy POL-SYN-AUTO-001",
            "repair_estimate": "data/sample-claim/repair-estimate.txt: DEV-001, 'aile avant "
            "gauche et portiere avant gauche', 1850 EUR TTC, 2026-11-18",
            "image": "data/sample-claim/damage-left-side.svg (label-free rendering sent)",
            "claimed_location_sources": "repair estimate only (the description states a "
            "lateral impact without a side; the form declares no part or zone)",
        },
        "reference_observation": {
            "hand_reference": {k: ref[k] for k in ("part", "severity", "bbox", "damage_present")},
            "official_expected_store_image_evidence": [
                {k: e.get(k) for k in ("evidence_id", "claim", "confidence")}
                for e in official_image
            ],
        },
        "live_image_evidence": live_images,
        "added_by_live_inference": {
            "image_evidence_items": len(live_images),
            "deterministic_image_items": len(_image_evidence(det)),
            "simulated_image_items": len(_image_evidence(sim)),
            "damaged_parts_observed": [e["part"] for e in damaged],
            "no_damage_parts_observed": sorted(
                e["part"] for e in live_images if e["observation_status"] == "no_damage_visible"
            ),
        },
        "visual_findings": {
            "live": _visual_findings(live_run),
            "deterministic": _visual_findings(det),
            "simulation": _visual_findings(sim),
        },
        "clauses": {
            "live": _clauses(live_run),
            "deterministic": _clauses(det),
            "simulation": _clauses(sim),
        },
        "decisions": {"live": _row(live_run), "deterministic": _row(det), "simulation": _row(sim)},
        "decision_chain": [
            "The model observed the drawing as a right-side view and reported damage "
            "(moderate crack) on right_rear_door, bbox IoU 0.842 with the drawn region, "
            "confidence 0.85; the six other visible parts, all named right_*, have no damage.",
            "VIS-001 (hierarchical matching): right_rear_door vs claimed left_front_door / "
            "left_front_fender (estimate) is level 'orientation' (same family door, same "
            "flank zone; side AND front/rear differ). Outcome ambiguous, materiality minor, "
            "not fraud-eligible, blocking because only one stated source (the estimate) gives "
            "the location, so orientation_resolved=false.",
            "VIS-002: the claimed left_side zone has no observation (every observed part is "
            "right_*), so presence is not evaluable; no absence is inferred.",
            "VIS-003: no declared severity, not evaluable.",
            "C-01 requires the reported damage to be consistent with the declared event; with "
            "VIS-001 blocking, C-01 is 'ambiguous', so coverage is undetermined.",
            "Undetermined coverage with no fraud signal routes to human_review (fraud score 0.0).",
            "C-05 applies only 'when a covered claim is accepted': it is not_applicable, so it "
            "is not cited and no eligible amount is computed (None).",
            "Citations: L3 validated the decision with no citation issue; every cited evidence "
            "exists. The missing C-05 follows from the unresolved coverage, it is not a "
            "citation-integrity defect.",
            "The deterministic run has no image observation (VIS rules not evaluable, "
            "non-blocking) and the simulated run observes left_front_door (exact match); both "
            "reach covered/automatic/1550 EUR.",
        ],
        "l3": {
            "status": live_run.validation_status,
            "issues": [i.message for i in validation.issues] if validation else [],
        },
        "eligible_amount_eur": d.eligible_amount_eur if d else None,
        "assessment": "The human-review route is justified by the evidence and by the "
        "pre-registered rule (M3 RB-15: an orientation mismatch without independent "
        "confirmation goes to human review). The genuine observation cannot tell a "
        "mis-oriented reading of the left front door from a photograph of a different, "
        "right rear door; with one stated location source nothing else settles it. "
        "Auto-approving would require trusting an attribute the model gets wrong on this "
        "drawing (2/2 genuine runs). The mismatch with the official label comes from the "
        "model's orientation error, not from an overly strict rule; no rule was changed.",
    }


def _summary(rows: list[dict[str, Any]], report: dict[str, Any]) -> dict[str, Any]:
    labelled = [r for r in rows if r.get("expected")]
    return {
        "claims": len(rows),
        "official_decision_conformity": ratio(sum(r["correct"] for r in labelled), len(labelled)),
        "published": ratio(sum(r["official_output_published"] for r in rows), len(rows)),
        "l3_validated": ratio(
            sum(r["validation_status"] == "l3_validated" for r in rows), len(rows)
        ),
        "evidence_store_schema_valid": ratio(
            sum(r["evidence_store_schema_valid"] for r in rows), len(rows)
        ),
        "external_requests": report["external_requests"],
        "attempts_used": report["attempts_used"],
        "mismatches": report["summary"]["mismatches"],
    }


def evaluate(coord: Coordinator | None = None) -> dict[str, Any]:
    if not available():
        return {"available": False}
    coord = coord or offline_coordinator()
    original = json.loads((BASELINE / "e2e-live.json").read_text(encoding="utf-8"))
    replay, runs = reevaluate(BASELINE / "live", coordinator=coord)
    by_claim = {r.claim_id: r for r in runs}
    rows = original["rows"]
    replay_rows = {r["claim_id"]: r for r in replay["rows"]}
    statuses = {r["claim_id"]: replay_rows[r["claim_id"]]["live_status"] for r in rows}
    calls = [c for r in rows for c in r["provider_calls"]]
    success = [c for c in calls if c["outcome"] == "success"]
    diag = provider_diagnosis()
    m = manifest()
    comparison = []
    for r in rows:
        new = replay_rows[r["claim_id"]]
        comparison.append(
            {
                "claim_id": r["claim_id"],
                "original": {k: r.get(k) for k in _ROW_KEYS},
                "replay_current_code": {k: new.get(k) for k in _ROW_KEYS},
                "changed": [
                    k
                    for k in _ROW_KEYS
                    if k not in ("marker", "live_status") and r.get(k) != new.get(k)
                ],
                "classification_changed": r.get("marker") != new.get("marker"),
            }
        )
    return {
        "available": True,
        "notice": "Genuine live benchmark executed once by the project owner (gemini-4-hydrogen, "
        "free tier, timeout 30 s, retries 0, global cap 10). Preserved verbatim in "
        "results/m5/live-baseline/run-01. The replay re-reasons the SAME saved live "
        "evidence with the current code: it evaluates reasoning, it is not a new live "
        "extraction and sends no request.",
        "baseline": {
            "path": "results/m5/live-baseline/run-01",
            "command": m["command"],
            "configuration": m["configuration"],
            "source_state": m["source_state"],
            "integrity": baseline_integrity(),
        },
        "accounting": {
            **_summary(rows, original),
            "live_execution": {
                s: sorted(c for c, v in statuses.items() if v == s)
                for s in ("live_complete", "live_partial", "live_failed", "not_required")
            },
            "fully_successful_live_multimodal": ratio(
                sum(v == "live_complete" for v in statuses.values()),
                sum(v != "not_required" for v in statuses.values()),
            ),
            "claims_not_requiring_inference": sum(v == "not_required" for v in statuses.values()),
            "degraded_decisions_not_live_vision": sorted(
                c for c, v in statuses.items() if v == "live_failed"
            ),
            "provider_call_success": ratio(len(success), len(calls)),
            "tokens": {
                k: sum(row.get(k) or 0 for row in diag["rows"])
                for k in ("prompt_tokens", "output_tokens", "thoughts_tokens", "total_tokens")
            }
            | {
                "note": "Only the one successful call reports usage. total = prompt + output + "
                "thoughts (2370 + 352 + 1881 = 4603).",
            },
            "extraction_ms": {r["claim_id"]: r["extraction_ms"] for r in rows},
            "reasoning_ms": {r["claim_id"]: r["reasoning_ms"] for r in rows},
            "extraction_ms_successful_vision_call": success[0]["latency_ms"] if success else None,
            "reasoning_ms_stats": latency(r["reasoning_ms"] for r in rows),
            "conformity_caveat": "2 of the 3 matching claims (SYN-002, SYN-003) matched with "
            "vision failed: their labels do not depend on the image. SYN-004 needed no "
            "inference. The only claim where live vision ran is the mismatch.",
        },
        "provider_diagnosis": diag,
        "syn001": syn001(coord, by_claim["CLM-SYN-001"]),
        "replay": {
            "command": "uv run python scripts/m4_e2e.py --from-handoffs "
            "results/m5/live-baseline/run-01/live --out results/m5/live-replay/<label>",
            "new_external_requests": replay.get("new_external_requests", 0),
            "summary": _summary(replay["rows"], replay),
            "comparison": comparison,
            "decision_changes": sum(bool(c["changed"]) for c in comparison),
            "classification_changes": [
                c["claim_id"] for c in comparison if c["classification_changed"]
            ],
        },
    }

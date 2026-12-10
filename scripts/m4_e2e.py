"""End-to-end CLI: raw claim -> normalization -> M2 -> M3 -> TrustGate L1/L2/L3 -> output.

Usage (from the repository root)::

    uv run python scripts/m4_e2e.py --mode deterministic
    uv run python scripts/m4_e2e.py --mode simulation
    uv run python scripts/m4_e2e.py --mode live --confirm-free-tier-synthetic --max-attempts 20
    uv run python scripts/m4_e2e.py --from-handoffs results/m4/live

Writes ``results/m4/e2e-<mode>.json`` (per-claim outcomes, expected vs actual, extraction
and reasoning latency, provider attempts, errors and tokens) and one decision or diagnostic
file per claim in ``results/m4/<mode>/``.

Live mode needs ``GEMINI_API_KEY`` and ``GEMINI_MODEL`` in ``.env`` and the explicit flag.
``--max-attempts`` is ONE global cap for the whole benchmark (retries included; default:
the planned worst case). Live mode also saves, per claim, the sanitized M2 handoff, the
official EvidenceStore and the decision, so ``--from-handoffs`` can re-evaluate the run
offline without repeating any Gemini call. It never falls back to simulated evidence.
Exit code 1 if any labelled claim mismatches.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from evaluation.m4.e2e import reevaluate, run_e2e, write  # noqa: E402

from vericlaim.core.config import load_settings  # noqa: E402
from vericlaim.pipeline import exports  # noqa: E402
from vericlaim.pipeline.coordinator import MAX_GLOBAL_ATTEMPTS, Coordinator  # noqa: E402
from vericlaim.pipeline.models import AnalysisRun, RunMode  # noqa: E402


class UnsafeArtifactError(RuntimeError):
    pass


def _forbidden() -> list[str]:
    """Strings that must never appear in a written artifact (raw and JSON-escaped)."""
    items = [str(REPO), str(REPO).replace("\\", "/"), str(Path.home())]
    key = load_settings().gemini_api_key
    if key is not None:
        items.append(key.get_secret_value())
    escaped = [json.dumps(i)[1:-1] for i in items]
    return sorted({i for i in [*items, *escaped] if i})


def _write_json(path: Path, payload: object, forbidden: list[str]) -> None:
    text = json.dumps(payload, indent=2) + "\n"
    leaked = [f for f in forbidden if f in text]
    if leaked:
        raise UnsafeArtifactError(f"{path.name}: refused, it would contain a local path or secret")
    path.write_text(text, encoding="utf-8")


def _save_live_artifacts(run: AnalysisRun, folder: Path, forbidden: list[str]) -> None:
    """Sanitized live evidence for offline re-evaluation (no prompts, no key, no host paths)."""
    if run.handoff is not None:
        _write_json(
            folder / f"{run.claim_id}.handoff.json",
            run.handoff.model_dump(mode="json"),
            forbidden,
        )
    try:
        store = exports.evidence_store_output(run)
    except exports.ExportError:
        return
    _write_json(folder / exports.filename(run, "evidence-store"), store, forbidden)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VeriClaim end-to-end run")
    parser.add_argument("--mode", choices=[m.value for m in RunMode], default="deterministic")
    parser.add_argument("--claims", nargs="*", default=None, help="claim IDs (default: all)")
    parser.add_argument("--out", type=Path, default=REPO / "results" / "m4")
    parser.add_argument(
        "--confirm-free-tier-synthetic",
        action="store_true",
        help="live mode: confirm a free-tier Gemini project and synthetic data only",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=None,
        help="live mode: GLOBAL cap on outbound Gemini attempts for the whole benchmark, "
        f"retries included (default: planned worst case; max {MAX_GLOBAL_ATTEMPTS})",
    )
    parser.add_argument(
        "--from-handoffs",
        type=Path,
        default=None,
        metavar="DIR",
        help="re-evaluate saved *.handoff.json files offline (no provider call)",
    )
    parser.add_argument(
        "--example-decision",
        type=Path,
        default=None,
        metavar="PATH",
        help="write the published decision of --example-claim to PATH "
        "(official deliverable: results/example-decision.json); refused for simulated runs",
    )
    parser.add_argument("--example-claim", default="CLM-SYN-001")
    args = parser.parse_args(argv)
    coord = Coordinator()
    forbidden = _forbidden()

    if args.from_handoffs is not None:
        report, runs = reevaluate(args.from_handoffs, coordinator=coord)
        mode = RunMode(report["mode"])
        decisions = args.out / f"{mode.value}-reevaluated"
    else:
        mode = RunMode(args.mode)
        if mode is RunMode.LIVE and not args.confirm_free_tier_synthetic:
            parser.error("live mode requires --confirm-free-tier-synthetic")
        if mode is RunMode.LIVE:
            plan = coord.benchmark_plan(args.claims)
            cap = plan["worst_case_attempts"] if args.max_attempts is None else args.max_attempts
            first = plan["claims"][0] if plan["claims"] else {}
            print(
                f"[PLAN] {len(plan['claims'])} claim(s): {plan['image_requests']} image "
                f"request(s) + up to {plan['document_requests_max']} document request(s); "
                f"planned worst case {plan['worst_case_attempts']} attempt(s); GLOBAL cap "
                f"{cap}; model={first.get('model')}; configured={first.get('gemini_configured')}"
            )
        report, runs = run_e2e(
            mode,
            coordinator=coord,
            claim_ids=args.claims,
            confirm_live_synthetic=args.confirm_free_tier_synthetic,
            max_attempts=args.max_attempts,
        )
        decisions = args.out / mode.value
    decisions.mkdir(parents=True, exist_ok=True)
    for r, run in zip(report["rows"], runs, strict=True):
        exp = r.get("expected")
        verdict = "" if exp is None else (" OK" if r["correct"] else f" MISMATCH {r['mismatches']}")
        print(
            f"[{r['marker']}] {r['claim_id']}: {r['run_status']} {r['coverage']}/{r['route']}/"
            f"{r['fraud_risk']} score={r['fraud_score']} concern={r['fraud_concern']} "
            f"eligible={r['eligible_amount_eur']} clauses={r['cited_clauses']} "
            f"{r['validation_status']} agents={r['agents']} "
            f"evidence={r['evidence_counts']['total']} attempts={r['attempts_used']} "
            f"tokens={r['total_tokens']} "
            f"extract={r['extraction_ms']}ms reason={r['reasoning_ms']}ms{verdict}"
        )
        decision = exports.decision_output(run)
        payload = decision if decision is not None else exports.diagnostic_output(run)
        kind = "decision" if decision is not None else "diagnostic"
        _write_json(decisions / exports.filename(run, kind), payload, forbidden)
        if mode is RunMode.LIVE and args.from_handoffs is None:
            _save_live_artifacts(run, decisions, forbidden)
        if args.example_decision and run.claim_id == args.example_claim:
            if decision is None or run.simulated:
                print(
                    f"example not written: {run.claim_id} has no published non-simulated decision"
                )
            else:
                args.example_decision.parent.mkdir(parents=True, exist_ok=True)
                _write_json(args.example_decision, decision, forbidden)
                print(f"wrote example decision for {run.claim_id} ({run.marker})")
    s = report["summary"]
    path = write(report, args.out)
    text = path.read_text(encoding="utf-8")
    if any(f in text for f in forbidden):
        path.unlink()
        raise UnsafeArtifactError(f"{path.name}: removed, it contained a local path or secret")
    budget = report.get("live_budget")
    if budget:
        print(
            f"[BUDGET] global cap {budget['max_attempts']}, used {budget.get('attempts_used')}, "
            f"refused calls {budget.get('refused_calls')}, provider available "
            f"{budget['provider_available']}"
        )
    print(
        f"== {mode.value}: {s['correct']}/{s['labelled']} labelled claims correct; "
        f"published {s['published']}/{s['claims']}; "
        f"L3-validated {s['l3_validated']}/{s['claims']}; "
        f"EvidenceStore schema-valid {s['evidence_store_schema_valid']}/{s['claims']}; "
        f"external requests {report['external_requests']}; mismatches {s['mismatches'] or 'none'}"
    )
    shown = path.relative_to(REPO) if path.is_relative_to(REPO) else path
    print(f"wrote {shown.as_posix()}")
    return 0 if not s["mismatches"] else 1


if __name__ == "__main__":
    sys.exit(main())

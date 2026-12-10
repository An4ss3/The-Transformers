"""Extraction-only runner for the official claims (M2 demonstration).

Usage (from the repository root)::

    uv run python scripts/m2_extract.py --mode deterministic
    uv run python scripts/m2_extract.py --mode mock
    uv run python scripts/m2_extract.py --mode live --confirm-free-tier-synthetic --max-attempts 12

Writes one handoff JSON per claim plus ``summary.json`` to ``results/m2/<mode>/``.
No fraud score, coverage decision or routing is produced. Live mode never falls
back to mock evidence; without a usable Gemini configuration it reports
``LIVE GEMINI NOT VERIFIED`` and degrades to deterministic results.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from vericlaim.agents.extraction import ExtractionMode, default_mock_provider, extract_claim
from vericlaim.core.config import load_settings
from vericlaim.ingestion.attachments import AttachmentLoader
from vericlaim.ingestion.normalizer import load_policy_register, normalize_claim_file
from vericlaim.providers.base import ProviderError, StructuredExtractionProvider
from vericlaim.providers.budget import BudgetedProvider
from vericlaim.providers.gemini import GeminiProvider

REPO = Path(__file__).resolve().parents[1]
CLAIM_FILES = (REPO / "data/sample-claim/claim.json", REPO / "data/synthetic-dataset/claims.json")
POLICIES = REPO / "data/synthetic-dataset/policies.json"


def _provider(
    mode: ExtractionMode, max_attempts: int
) -> tuple[StructuredExtractionProvider | None, str | None]:
    if mode is ExtractionMode.DETERMINISTIC:
        return None, None
    if mode is ExtractionMode.MOCK:
        return default_mock_provider(), None
    try:
        gemini = GeminiProvider.from_settings(load_settings())
    except ProviderError as exc:
        return None, f"live mode unavailable: {exc.error.message}"
    return BudgetedProvider(gemini, max_attempts), None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=[m.value for m in ExtractionMode], required=True)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--claims", nargs="*", default=None, help="claim IDs (default: all)")
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=12,
        help="live mode: hard cap on outbound Gemini HTTP attempts for the whole run, retries "
        "included (default 12 = 6 image calls x worst case 2 attempts)",
    )
    parser.add_argument(
        "--confirm-free-tier-synthetic",
        action="store_true",
        help="live mode: confirm a free-tier project and synthetic data only",
    )
    args = parser.parse_args(argv)
    mode = ExtractionMode(args.mode)
    if mode is ExtractionMode.LIVE and not args.confirm_free_tier_synthetic:
        parser.error("live mode requires --confirm-free-tier-synthetic")
    out = args.out or REPO / "results" / "m2" / mode.value
    out.mkdir(parents=True, exist_ok=True)

    policies = load_policy_register(POLICIES, display_root=REPO)
    loader = AttachmentLoader([REPO / "data"], display_root=REPO)
    provider, reason = _provider(mode, args.max_attempts)
    if mode is ExtractionMode.LIVE and provider is None:
        print(f"LIVE GEMINI NOT VERIFIED: {reason}")

    summary: dict[str, object] = {
        "mode": mode.value,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "notice": "Extraction only: no fraud score, coverage decision or routing.",
        "claims": [],
        "normalization_failures": [],
    }
    for path in CLAIM_FILES:
        result = normalize_claim_file(path, policies=policies, display_root=REPO)
        for pointer, error in result.failures:
            summary["normalization_failures"].append(  # type: ignore[union-attr]
                {"file": path.name, "pointer": pointer, "errors": [e.message for e in error.errors]}
            )
        for context in result.contexts:
            claim_id = context.claim.claim_id
            if args.claims and claim_id not in args.claims:
                continue
            handoff = extract_claim(
                context,
                loader=loader,
                mode=mode,
                provider=provider,
                provider_unavailable_reason=reason,
            )
            (out / f"{claim_id}.json").write_text(
                handoff.model_dump_json(indent=2), encoding="utf-8"
            )
            store = handoff.store
            entry = {
                "claim_id": claim_id,
                "normalization": "ok",
                "mode": mode.value,
                "simulated": handoff.simulated,
                "live_inference": handoff.live_inference,
                "valid": handoff.valid,
                "agents": {
                    a.agent_name: {
                        "status": a.status.value,
                        "evidence": len(a.evidence_ids),
                        "errors": len(a.errors),
                        "latency_ms": a.metadata.latency_ms,
                    }
                    for a in handoff.agents
                },
                "evidence_ids": [e.evidence_id for e in store.evidences],
                "source_refs": sorted({e.source_ref for e in store.evidences if e.source_ref}),
                "missing_information": [g.gap_id for g in handoff.gaps],
                "errors": [
                    {
                        "code": e.code.value,
                        "component": e.component,
                        "attachment_id": e.attachment_id,
                        "message": e.message,
                    }
                    for e in store.agent_failures
                ],
                "provider_calls": [c.model_dump(mode="json") for c in handoff.provider_calls],
                "latency_ms": handoff.latency_ms,
            }
            summary["claims"].append(entry)  # type: ignore[union-attr]
            agents = " ".join(
                f"{k.split('-')[0]}={v['status']}({v['evidence']})"
                for k, v in entry["agents"].items()
            )
            print(
                f"[{mode.value.upper()}{' SIMULATED' if handoff.simulated else ''}] {claim_id}: "
                f"{agents} evidence={len(store.evidences)} gaps={len(handoff.gaps)} "
                f"errors={len(store.agent_failures)} valid={handoff.valid} "
                f"{handoff.latency_ms:.1f} ms"
            )
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"wrote {out.relative_to(REPO).as_posix()}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Offline M3 reasoning runner for the official claims (no API call).

Usage::

    uv run python scripts/m3_reason.py                      # M2 deterministic extraction
    uv run python scripts/m3_reason.py --fixtures           # committed M2 handoff fixtures
                                                            # (SIMULATED image evidence)
    uv run python scripts/m3_reason.py --handoff path.json  # any saved ExtractionHandoff

Writes ``results/m3/<source>/<CLAIM>.json`` (full ReasoningResult) and
``results/m3/<source>/<CLAIM>.decision.json`` (official-style decision).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from evaluation.m3.runner import fixture_handoffs, official_handoffs  # noqa: E402

from vericlaim.agents.extraction import ExtractionHandoff  # noqa: E402
from vericlaim.reasoning.config import ReasoningConfig  # noqa: E402
from vericlaim.reasoning.output import official_decision  # noqa: E402
from vericlaim.reasoning.service import reason_claim  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline M3 reasoning")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--fixtures", action="store_true")
    group.add_argument("--handoff", type=Path, nargs="+")
    args = parser.parse_args(argv)
    if args.fixtures:
        source, handoffs = "fixtures-simulated", fixture_handoffs()
        config = ReasoningConfig(include_simulated_evidence=True)
    elif args.handoff:
        source, config = "handoff", ReasoningConfig()
        handoffs = {}
        for path in args.handoff:
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw.pop("_fixture_notice", None)
            handoff = ExtractionHandoff.model_validate(raw)
            handoffs[handoff.claim_id] = handoff
    else:
        source, handoffs, config = "deterministic", official_handoffs(), ReasoningConfig()
    out = REPO / "results" / "m3" / source
    out.mkdir(parents=True, exist_ok=True)
    for claim_id, handoff in handoffs.items():
        result = reason_claim(handoff, config=config)
        (out / f"{claim_id}.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
        official = official_decision(result)
        if official is not None:
            (out / f"{claim_id}.decision.json").write_text(
                json.dumps(official, indent=2), encoding="utf-8"
            )
        d = result.decision or result.rejected_decision
        summary = (
            (
                f"{d.coverage_decision.value}/{d.route.value}/{d.fraud_risk.value} "
                f"score={d.fraud_score} eligible={d.eligible_amount_eur}"
            )
            if d
            else "-"
        )
        tag = " [SIMULATED evidence included]" if result.simulated_evidence_included else ""
        print(
            f"{claim_id}: {result.status} {summary} "
            f"actions={len(result.recommended_actions)} {result.latency_ms} ms{tag}"
        )
        for e in result.errors:
            print(f"   error: {e.message}")
    print(f"wrote {out.relative_to(REPO).as_posix()}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())

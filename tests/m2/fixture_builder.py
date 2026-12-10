"""Build the M2 -> M3 handoff fixtures and the label-free SVG variants.

Run from the repository root::

    uv run python -m tests.m2.fixture_builder

Outputs (all clearly labeled synthetic/simulated):

* ``tests/fixtures/m2/svg_label_free/*.svg``: the official SVGs with every text
  element removed (graphics untouched). The originals are never modified.
* ``tests/fixtures/m2/handoff/<CLAIM>.json``: extraction handoffs for the five
  official claims. Form and document evidence come from the real deterministic
  agents; vision evidence comes from the hand-authored *simulated* responses in
  ``simulated_vision_responses.json`` (marked ``simulated: true`` everywhere).
  Timing fields and ``attachment_sha256`` (which depends on checkout line endings)
  are set to ``null`` so the files are reproducible on every machine.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from tests.m2.helpers import DATA, official_contexts, official_loader
from vericlaim.agents.extraction import ExtractionMode, extract_claim
from vericlaim.agents.vocabulary import slug
from vericlaim.core.enums import AttachmentType
from vericlaim.ingestion.attachments import AttachmentLimits
from vericlaim.ingestion.images import sanitize_svg
from vericlaim.providers.mock import MockProvider, MockResponse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "m2"
SVG_DIR = FIXTURES / "svg_label_free"
HANDOFF_DIR = FIXTURES / "handoff"
RESPONSES = FIXTURES / "simulated_vision_responses.json"
# Timings vary per run; raw-byte digests vary with checkout line endings (core.autocrlf).
VOLATILE_KEYS = frozenset({"started_at", "finished_at", "latency_ms", "attachment_sha256"})
FIXTURE_NOTICE = (
    "SYNTHETIC M2->M3 HANDOFF FIXTURE. Form and document evidence: deterministic M2 agents on "
    "official synthetic data. Vision evidence: hand-authored SIMULATED responses "
    "(tests/fixtures/m2/simulated_vision_responses.json), not AI inference and not ground "
    "truth. Timing fields and attachment_sha256 nulled for reproducibility."
)


def lf_sha256(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def strip_timing(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (None if k in VOLATILE_KEYS else strip_timing(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [strip_timing(v) for v in value]
    return value


def build_label_free_svgs() -> dict[str, bytes]:
    limits = AttachmentLimits()
    out: dict[str, bytes] = {}
    for path in sorted((DATA / "sample-claim").glob("*.svg")):
        safe, _ = sanitize_svg(path.read_bytes(), limits, strip_text=True)
        out[path.name] = safe + b"\n"
    return out


def build_handoffs() -> dict[str, dict[str, Any]]:
    scripted = json.loads(RESPONSES.read_text(encoding="utf-8"))["responses"]
    loader = official_loader()
    result: dict[str, dict[str, Any]] = {}
    for claim_id, context in official_contexts().items():
        responses: dict[str, MockResponse] = {}
        for attachment in context.claim.attachments_of(AttachmentType.IMAGE):
            loaded = loader.load(attachment, context.base_dir)
            entry = scripted.get(lf_sha256(loaded.data))
            if entry is not None:
                request_id = f"req-{slug(claim_id)}-{attachment.attachment_id}-vision"
                responses[request_id] = MockResponse(
                    entry["fields"], entry.get("self_reported_confidence")
                )
        handoff = extract_claim(
            context, loader=loader, mode=ExtractionMode.MOCK, provider=MockProvider(responses)
        )
        data = strip_timing(json.loads(handoff.model_dump_json()))
        result[claim_id] = {"_fixture_notice": FIXTURE_NOTICE, **data}
    return result


def render(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    SVG_DIR.mkdir(parents=True, exist_ok=True)
    HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
    for name, content in build_label_free_svgs().items():
        (SVG_DIR / name).write_bytes(content)
        print(f"wrote {SVG_DIR.relative_to(FIXTURES.parents[2])}/{name}")
    for claim_id, data in build_handoffs().items():
        target = HANDOFF_DIR / f"{claim_id}.json"
        target.write_text(render(data), encoding="utf-8", newline="\n")
        print(f"wrote {target.relative_to(FIXTURES.parents[2])}")


if __name__ == "__main__":
    main()

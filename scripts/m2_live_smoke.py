"""Opt-in live Gemini smoke test. NOT part of pytest.

``--only vision`` / ``--only document`` sends a single generation request;
the default (``both``) sends 2. Outbound attempts are capped at
``requests * (1 + AI_MAX_RETRIES)``, so with ``AI_MAX_RETRIES=0`` and ``--only vision``
exactly 1 attempt is possible. Retries happen only for transient errors.

Run only after confirming that the configured Google project is on the FREE tier
(no billing) and that sending synthetic test inputs to the Gemini API is allowed::

    uv run python scripts/m2_live_smoke.py --list-models --i-confirm-free-tier-and-synthetic-data
    uv run python scripts/m2_live_smoke.py --i-confirm-free-tier-and-synthetic-data

Inputs sent: the label-free rendering of the official synthetic SVG
``damage-left-side.svg`` and a 3-line synthetic estimate text. Nothing else.
The API key is read from ``.env``/environment and is never printed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from vericlaim.agents.prompts import (
    DOCUMENT_INSTRUCTIONS,
    DOCUMENT_OUTPUT_SCHEMA,
    DOCUMENT_TASK,
    VISION_INSTRUCTIONS,
    VISION_OUTPUT_SCHEMA,
    VISION_TASK,
)
from vericlaim.agents.vision import validate_vision_fields
from vericlaim.core.config import load_settings
from vericlaim.ingestion.attachments import AttachmentLimits, FileKind, LoadedAttachment
from vericlaim.ingestion.images import prepare_image
from vericlaim.providers.base import ExtractionRequest, ProviderError
from vericlaim.providers.budget import BudgetedProvider
from vericlaim.providers.gemini import GeminiProvider

REPO = Path(__file__).resolve().parents[1]
SVG = REPO / "data" / "sample-claim" / "damage-left-side.svg"
SYNTHETIC_TEXT = (
    "DOCUMENT SYNTHETIQUE - DEVIS\nReference: DEV-SMOKE-1\n"
    "Le montant a regler s'eleve a 1 640,00 EUR toutes taxes comprises, devis du 18/11/2026.\n"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Opt-in live Gemini smoke test")
    parser.add_argument(
        "--i-confirm-free-tier-and-synthetic-data", action="store_true", dest="confirmed"
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="list models available to the key (no generation request)",
    )
    parser.add_argument(
        "--only",
        choices=("vision", "document", "both"),
        default="both",
        help="run only the vision or only the document request (default: both)",
    )
    args = parser.parse_args(argv)
    if not args.confirmed:
        print(
            "Refusing to run: pass --i-confirm-free-tier-and-synthetic-data after checking "
            "that the project has no billing and only synthetic data will be sent."
        )
        return 2
    settings = load_settings()
    if settings.gemini_api_key is None:
        print("LIVE GEMINI NOT VERIFIED: GEMINI_API_KEY is not configured")
        return 1
    if args.list_models:
        provider = GeminiProvider(api_key=settings.gemini_api_key, model="list-only")
        for model in provider._get_client().models.list():
            actions = getattr(model, "supported_actions", None) or []
            if "generateContent" in actions:
                print(model.name)
        return 0
    try:
        gemini = GeminiProvider.from_settings(settings)
    except ProviderError as exc:
        print(f"LIVE GEMINI NOT VERIFIED: {exc.error.message}")
        return 1
    limits = AttachmentLimits()
    loaded = LoadedAttachment(
        attachment_id="att-1",
        source_ref=SVG.name,
        display_path="data/sample-claim/damage-left-side.svg",
        kind=FileKind.SVG,
        media_type="image/svg+xml",
        data=SVG.read_bytes(),
        sha256="n/a",
    )
    image = prepare_image(loaded, limits, strip_svg_text=True)
    requests = [
        (
            ExtractionRequest(
                request_id="smoke-vision-1",
                task=VISION_TASK,
                modality="image",
                media_type=image.media_type,
                output_schema=VISION_OUTPUT_SCHEMA,
                instructions=VISION_INSTRUCTIONS,
            ),
            image.data,
        ),
        (
            ExtractionRequest(
                request_id="smoke-document-1",
                task=DOCUMENT_TASK,
                modality="pdf",
                media_type="text/plain",
                output_schema=DOCUMENT_OUTPUT_SCHEMA,
                instructions=DOCUMENT_INSTRUCTIONS,
            ),
            SYNTHETIC_TEXT.encode(),
        ),
    ]
    if args.only != "both":
        requests = [
            r
            for r in requests
            if r[0].task == (VISION_TASK if args.only == "vision" else DOCUMENT_TASK)
        ]
    provider = BudgetedProvider(gemini, max_attempts=len(requests) * (1 + gemini.max_retries))
    print(
        f"running {args.only}: {len(requests)} request(s), at most "
        f"{provider.max_attempts} outbound attempt(s), model={gemini.model}"
    )
    ok = 0
    for request, content in requests:
        try:
            response = provider.extract(request, content)
        except ProviderError as exc:
            print(f"{request.request_id}: FAILED {exc.error.code.value}: {exc.error.message}")
            continue
        extra = ""
        if request.task == VISION_TASK:
            problems = validate_vision_fields(dict(response.fields))
            extra = f" semantic_problems={problems}"
        print(
            f"{request.request_id}: OK model={response.model} latency_ms={response.latency_ms} "
            f"fields={dict(response.fields)}{extra}"
        )
        ok += 1
    for record in gemini.call_records:
        print(
            f"call {record.request_id}: outcome={record.outcome} attempts={record.attempts} "
            f"latency_ms={record.latency_ms} tokens(prompt/output/total)="
            f"{record.prompt_tokens}/{record.output_tokens}/{record.total_tokens}"
        )
    print(f"outbound attempts: {provider.used_attempts}/{provider.max_attempts}")
    print("LIVE GEMINI VERIFIED" if ok == len(requests) else "LIVE GEMINI NOT VERIFIED")
    return 0 if ok == len(requests) else 1


if __name__ == "__main__":
    sys.exit(main())

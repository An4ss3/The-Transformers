"""M4.2 FastAPI application (local prototype; bind to 127.0.0.1).

Run::

    uv run uvicorn vericlaim.api.main:app --host 127.0.0.1 --port 8000

Every endpoint goes through the same :class:`~vericlaim.pipeline.coordinator.Coordinator`
as the Streamlit workspace and the CLI. A decision is returned only for a published run
(``decided`` and L3-validated); other runs return structured diagnostics with HTTP 409.

There is no authentication: this is a local, single-user prototype, not a service to
expose publicly.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import Body, FastAPI, HTTPException, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from vericlaim.agents.vocabulary import CANONICAL_PARTS, DAMAGE_TYPES, IMAGE_QUALITIES, SEVERITIES
from vericlaim.api.assistant import reply as assistant_reply
from vericlaim.api.uploads import MAX_UPLOAD_BODY_BYTES, UploadRequestError, read_upload
from vericlaim.assistant.service import Assistant, AssistantError, AssistantRequest
from vericlaim.core.base import ContractModel
from vericlaim.pipeline import exports, views
from vericlaim.pipeline.actions import MAX_CHANGES, ActionError, run_replay, run_what_if
from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.models import (
    RUN_ID_PATTERN,
    AnalysisRequest,
    AnalysisRun,
    ClaimEntry,
    LivePlan,
    RunMode,
    RunStatus,
)
from vericlaim.pipeline.runs import RunStore
from vericlaim.pipeline.uploads import UploadError, analyze_upload
from vericlaim.reasoning.config import ReasoningConfig, Thresholds
from vericlaim.reasoning.replay import ReplayReport
from vericlaim.reasoning.whatif import AddObservation, AddRepairEstimate, ReplaceValue

MAX_BODY_BYTES = 64 * 1024
RunId = Annotated[str, Path(pattern=RUN_ID_PATTERN, description="Run identifier, run-<12 hex>")]
ChangeItem = Annotated[
    AddRepairEstimate | ReplaceValue | AddObservation, Field(discriminator="kind")
]


class WhatIfRequest(ContractModel):
    changes: tuple[ChangeItem, ...] = Field(min_length=1, max_length=MAX_CHANGES)


class ReplayRequest(ContractModel):
    low_below: float | None = Field(default=None, ge=0, le=1)
    high_at_or_above: float | None = Field(default=None, ge=0, le=1)
    """Optional alternative thresholds: replay then reports a new scenario."""


class ErrorBody(ContractModel):
    code: str
    message: str
    details: Any = None


def _error(status: int, code: str, message: str, details: Any = None) -> HTTPException:
    return HTTPException(
        status_code=status, detail={"code": code, "message": message, "details": details}
    )


def create_app(
    coordinator: Coordinator | None = None,
    store: RunStore | None = None,
    *,
    assistant: Assistant | None = None,
) -> FastAPI:
    coord = coordinator or Coordinator()
    runs = store if store is not None else RunStore()
    chat = assistant or Assistant()
    app = FastAPI(
        title="VeriClaim API",
        version="0.4.0",
        summary="Evidence-first insurance intelligence (The Transformers, AXA HackShield 2026)",
        description=(
            "Local prototype API. Every decision passes TrustGate L1/L2/L3 before it is "
            "returned; fraud review is a request for human investigation, not proof of "
            "fraud. No authentication: bind to 127.0.0.1 only."
        ),
    )
    app.state.coordinator = coord
    app.state.runs = runs

    @app.middleware("http")
    async def limit_body(request: Request, call_next):  # type: ignore[no-untyped-def]
        length = request.headers.get("content-length")
        limit = (
            MAX_UPLOAD_BODY_BYTES if request.url.path == "/api/claims/upload" else MAX_BODY_BYTES
        )
        if length is not None and (
            not length.isascii() or not length.isdigit() or len(length) > 10 or int(length) > limit
        ):
            return JSONResponse(
                status_code=413,
                content={"error": {"code": "invalid_input", "message": "request body too large"}},
            )
        return await call_next(request)

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        detail = (
            exc.detail
            if isinstance(exc.detail, dict)
            else {"code": "error", "message": str(exc.detail)}
        )
        return JSONResponse(status_code=exc.status_code, content={"error": detail})

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        problems = [
            {"loc": [str(p) for p in e.get("loc", ())], "message": e.get("msg", "")}
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "invalid_input",
                    "message": "invalid request",
                    "details": problems,
                }
            },
        )

    def get_run(run_id: str) -> AnalysisRun:
        run = runs.get(run_id)
        if run is None:
            raise _error(404, "not_found", f"run {run_id} not found (runs are kept in memory)")
        return run

    @app.get("/health", tags=["service"])
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "vericlaim",
            "modes": [m.value for m in RunMode],
            "default_mode": RunMode.DETERMINISTIC.value,
            "runs_in_memory": len(runs),
            "run_capacity": runs.capacity,
        }

    @app.get("/api/assistant", tags=["assistant"])
    def assistant_status() -> dict[str, str | bool | None]:
        return chat.status()

    @app.post("/api/assistant", tags=["assistant"])
    def assistant_message(request: AssistantRequest) -> dict[str, Any]:
        try:
            return assistant_reply(chat, request, coord, runs)
        except AssistantError as exc:
            raise _error(exc.status, "assistant_unavailable", str(exc)) from None

    @app.get("/api/claims", tags=["claims"])
    def list_claims() -> list[ClaimEntry]:
        """Official sample and synthetic claims (no expected label)."""
        return list(coord.catalog())

    @app.get("/api/claims/{claim_id}/live-plan", tags=["claims"])
    def live_plan(claim_id: str, max_attempts: int | None = None) -> LivePlan:
        """Planned Gemini attempt budget; makes no provider call."""
        try:
            return coord.live_plan(claim_id, max_attempts)
        except KeyError:
            raise _error(404, "not_found", f"unknown claim {claim_id!r}") from None

    @app.post("/api/claims/analyze", status_code=201, tags=["claims"])
    def analyze(request: AnalysisRequest) -> dict[str, Any]:
        """Run the full pipeline: normalization, M2 extraction, M3 reasoning, TrustGate L1-L3.

        Live mode requires ``confirm_live_synthetic=true`` and a configured Gemini key.
        """
        run = coord.analyze(request)
        if run.status is RunStatus.INVALID_INPUT:
            raise _error(404, "not_found", run.errors[0].message if run.errors else "invalid claim")
        if run.status is RunStatus.LIVE_NOT_AUTHORIZED:
            raise _error(400, "live_not_authorized", run.errors[0].message)
        run = run.model_copy(update={"input_origin": "catalogue"})
        runs.add(run)
        return views.summary(run)

    @app.post(
        "/api/claims/upload",
        status_code=201,
        tags=["claims"],
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "multipart/form-data": {
                        "schema": {
                            "type": "object",
                            "required": ["claim"],
                            "properties": {
                                "claim": {"type": "string", "format": "binary"},
                                "attachments": {
                                    "type": "array",
                                    "items": {"type": "string", "format": "binary"},
                                },
                                "mode": {
                                    "type": "string",
                                    "enum": [mode.value for mode in RunMode],
                                },
                                "claim_id": {"type": "string"},
                                "confirm_live_synthetic": {"type": "boolean"},
                                "max_attempts": {"type": "integer"},
                            },
                        }
                    }
                },
            }
        },
    )
    async def upload(request: Request) -> dict[str, Any]:
        """Stage a synthetic JSON dossier and its attachments, then use the same M4 pipeline."""
        try:
            name, claim, attachments, options = await read_upload(request)
            run = await run_in_threadpool(
                analyze_upload,
                coord,
                name,
                claim,
                attachments,
                mode=options.mode,
                claim_id=options.claim_id,
                confirm_live_synthetic=options.confirm_live_synthetic,
                max_attempts=options.max_attempts,
            )
        except UploadRequestError as exc:
            raise _error(exc.status, "invalid_input", str(exc)) from None
        except UploadError as exc:
            raise _error(422, "invalid_input", str(exc)) from None
        if run.status is RunStatus.INVALID_INPUT:
            raise _error(422, "invalid_input", "the uploaded file contains no matching valid claim")
        if run.status is RunStatus.LIVE_NOT_AUTHORIZED:
            raise _error(
                400, "live_not_authorized", "live mode requires synthetic-data confirmation"
            )
        run = run.model_copy(update={"input_origin": "upload"})
        runs.add(run)
        return views.summary(run)

    @app.get("/api/scenarios/options", tags=["runs"])
    def scenario_options() -> dict[str, tuple[str, ...]]:
        return {
            "parts": CANONICAL_PARTS,
            "damage_types": DAMAGE_TYPES,
            "severities": SEVERITIES,
            "image_qualities": IMAGE_QUALITIES,
        }

    @app.get("/api/runs", tags=["runs"])
    def list_runs() -> list[dict[str, Any]]:
        return [views.summary(r) for r in runs.list()]

    @app.get("/api/runs/{run_id}", tags=["runs"])
    def get_run_summary(run_id: RunId) -> dict[str, Any]:
        run = get_run(run_id)
        return {
            **views.summary(run),
            "execution": run.execution.model_dump(mode="json"),
            "stages": [s.model_dump(mode="json") for s in run.stages],
        }

    @app.get("/api/runs/{run_id}/decision", tags=["runs"])
    def get_decision(run_id: RunId) -> dict[str, Any]:
        """Official-format decision; HTTP 409 with diagnostics when nothing is publishable."""
        run = get_run(run_id)
        decision = exports.decision_output(run)
        if decision is None:
            raise _error(
                409,
                "no_validated_decision",
                f"run status {run.status.value}: no L3-validated decision to publish",
                exports.diagnostic_output(run),
            )
        return {"decision": decision, "metadata": exports.markers(run)}

    @app.get("/api/runs/{run_id}/evidence", tags=["runs"])
    def get_evidence(run_id: RunId) -> dict[str, Any]:
        run = get_run(run_id)
        try:
            official = exports.evidence_store_output(run)
        except exports.ExportError as exc:
            raise _error(409, "schema_invalid", str(exc)) from exc
        return {"official_evidence_store": official, "evidence": views.evidence_rows(run)}

    @app.get("/api/runs/{run_id}/reasoning", tags=["runs"])
    def get_reasoning(run_id: RunId) -> dict[str, Any]:
        run = get_run(run_id)
        r = run.reasoning
        return {
            "findings": views.finding_rows(run),
            "fraud": views.fraud_view(run),
            "clauses": views.clause_rows(run, coord.contract),
            "recommended_actions": [a.model_dump(mode="json") for a in r.recommended_actions]
            if r
            else [],
            "reasoning": [i.model_dump(mode="json") for i in r.decision.reasoning]
            if r and r.decision
            else [],
        }

    @app.get("/api/runs/{run_id}/images", tags=["runs"])
    def list_images(run_id: RunId) -> dict[str, Any]:
        return {
            "images": [
                {
                    **preview.model_dump(mode="json"),
                    "has_original": preview.original_png is not None,
                }
                for preview in get_run(run_id).images
            ]
        }

    @app.get(
        "/api/runs/{run_id}/images/{attachment_id}/{variant}",
        tags=["runs"],
        response_class=Response,
        responses={200: {"content": {"image/png": {}}}},
    )
    def get_image(
        run_id: RunId,
        attachment_id: str,
        variant: Literal["inference", "original"],
    ) -> Response:
        preview = next(
            (item for item in get_run(run_id).images if item.attachment_id == attachment_id),
            None,
        )
        if preview is None:
            raise _error(404, "not_found", "image preview not found")
        content = preview.original_png if variant == "original" else preview.inference_png
        if content is None:
            raise _error(404, "not_found", "image preview variant not found")
        return Response(
            content,
            media_type="image/png",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/api/runs/{run_id}/graph", tags=["runs"])
    def get_graph(run_id: RunId) -> dict[str, Any]:
        return views.graph_view(get_run(run_id))

    @app.get("/api/runs/{run_id}/audit", tags=["runs"])
    def get_audit(run_id: RunId) -> dict[str, Any]:
        return exports.audit_output(get_run(run_id))

    @app.post("/api/runs/{run_id}/what-if", tags=["runs"])
    def post_what_if(run_id: RunId, request: WhatIfRequest) -> dict[str, Any]:
        """Hypothetical scenario on the run's evidence (no model call, never a decision)."""
        run = get_run(run_id)
        try:
            comparison = run_what_if(run, request.changes, coord.contract)
        except (ActionError, ValueError) as exc:
            raise _error(422, "invalid_input", str(exc)) from exc
        return exports.whatif_output(run, comparison)

    @app.post("/api/runs/{run_id}/replay", tags=["runs"])
    def post_replay(
        run_id: RunId, request: Annotated[ReplayRequest | None, Body()] = None
    ) -> ReplayReport:
        run = get_run(run_id)
        config = None
        if request and (request.low_below is not None or request.high_at_or_above is not None):
            base = run.reasoning.config if run.reasoning else ReasoningConfig()
            thresholds = Thresholds(
                low_below=request.low_below
                if request.low_below is not None
                else base.thresholds.low_below,
                high_at_or_above=request.high_at_or_above
                if request.high_at_or_above is not None
                else base.thresholds.high_at_or_above,
            )
            config = base.model_copy(update={"thresholds": thresholds})
        try:
            return run_replay(run, coord.contract, config)
        except ActionError as exc:
            raise _error(409, "replay_unavailable", str(exc)) from exc

    return app


app = create_app()

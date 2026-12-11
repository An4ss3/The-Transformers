"""M4.1 end-to-end coordinator: raw claim -> M2 extraction -> M3 reasoning -> envelope.

The coordinator is plain code with a fixed sequence of stages (no model decides which
step runs):

1. normalize the claim file (M2 ingestion) and resolve the policy;
2. resolve attachments through ``AttachmentLoader`` (path containment, size limits);
3. build the provider for the explicit mode (none / scripted mock / budgeted Gemini);
4. run M2 extraction (Form, Document, Vision agents);
5. validate the extraction handoff (TrustGate L1/L2 on the store, evidence issues);
6. run M3 ``reason_claim()`` (snapshot, BlindJudge, TrustGate L1/L2/L3);
7. return an :class:`AnalysisRun`; a decision is publishable only when
   ``run.published`` (status ``decided`` and ``reasoning.l3_validated``).

Modes never switch silently: live mode without the explicit opt-in sends nothing; live
mode with an unusable Gemini configuration runs the deterministic agents and records the
reason (vision reported as not observed), never mock evidence.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from vericlaim.agents.extraction import ExtractionHandoff, ExtractionMode, extract_claim
from vericlaim.agents.vocabulary import slug
from vericlaim.core.config import Settings, load_settings
from vericlaim.core.enums import AttachmentType, ErrorCode
from vericlaim.core.errors import StructuredError
from vericlaim.core.trace import utc_now
from vericlaim.ingestion.attachments import AttachmentError, AttachmentLoader
from vericlaim.ingestion.images import ImageProcessingError, prepare_image
from vericlaim.ingestion.models import ClaimContext
from vericlaim.ingestion.normalizer import (
    PolicyRegister,
    load_policy_register,
    normalize_claim_file,
)
from vericlaim.pipeline.models import (
    EXTRACTION_MODE,
    AnalysisRequest,
    AnalysisRun,
    ClaimEntry,
    ExecutionInfo,
    ImagePreview,
    LivePlan,
    LiveStatus,
    ModalityStatus,
    RunMode,
    RunStatus,
    StageTiming,
)
from vericlaim.providers.base import ProviderError, StructuredExtractionProvider
from vericlaim.providers.budget import BudgetedProvider
from vericlaim.providers.gemini import GeminiProvider
from vericlaim.providers.mock import MockProvider, MockResponse
from vericlaim.reasoning.config import DEFAULT_CONFIG, ReasoningConfig
from vericlaim.reasoning.service import reason_claim
from vericlaim.retrieval.contract import Contract, load_contract

COMPONENT = "app-coordinator"
REPO_ROOT = Path(__file__).resolve().parents[3]
OFFICIAL_CLAIM_FILES = ("data/sample-claim/claim.json", "data/synthetic-dataset/claims.json")
OFFICIAL_POLICIES = "data/synthetic-dataset/policies.json"
SIMULATION_RESPONSES = "tests/fixtures/m2/simulated_vision_responses.json"
"""Hand-authored SIMULATED vision responses, keyed by the SHA-256 of the LF-normalized
attachment. Content-keyed (never claim- or label-keyed); documented in M2."""
MAX_LIVE_ATTEMPTS = 50
"""Cap for one interactive live run."""
MAX_GLOBAL_ATTEMPTS = 200
"""Cap for a shared multi-claim live session (benchmark)."""
_MODALITY = {"form-agent": "form", "document-agent": "document", "vision-agent": "vision"}

ProviderFactory = Callable[[Settings], StructuredExtractionProvider]


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 3)


def _err(code: ErrorCode, message: str) -> StructuredError:
    return StructuredError(code=code, message=message[:500], component=COMPONENT, recoverable=False)


def lf_sha256(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def new_run_id() -> str:
    return f"run-{secrets.token_hex(6)}"


@dataclass
class LiveSession:
    """One live provider shared by several runs, with a single global attempt budget.

    ``provider`` is ``None`` when Gemini is not usable; ``unavailable`` then says why and
    every run degrades explicitly (never to simulated evidence).
    """

    provider: BudgetedProvider | None
    unavailable: str | None
    max_attempts: int

    @property
    def used_attempts(self) -> int:
        return self.provider.used_attempts if self.provider else 0


@dataclass(frozen=True)
class ClaimSource:
    """Where a claim comes from: its file, the attachment roots and the policy register."""

    claim_file: Path
    roots: tuple[Path, ...]
    display_root: Path
    policies: PolicyRegister


class Coordinator:
    """Single application service used by the CLI, the FastAPI app and Streamlit."""

    def __init__(
        self,
        *,
        repo_root: Path = REPO_ROOT,
        settings_loader: Callable[[], Settings] = load_settings,
        live_provider_factory: ProviderFactory | None = None,
        contract: Contract | None = None,
    ) -> None:
        self.repo_root = repo_root
        self._settings_loader = settings_loader
        self._live_factory = live_provider_factory
        self.contract = contract or load_contract()
        self.policies = load_policy_register(repo_root / OFFICIAL_POLICIES, display_root=repo_root)

    # --- catalog ----------------------------------------------------------------------------
    def _official_contexts(self) -> dict[str, tuple[ClaimContext, ClaimSource]]:
        out: dict[str, tuple[ClaimContext, ClaimSource]] = {}
        for rel in OFFICIAL_CLAIM_FILES:
            path = self.repo_root / rel
            source = ClaimSource(path, (self.repo_root / "data",), self.repo_root, self.policies)
            result = normalize_claim_file(path, policies=self.policies, display_root=self.repo_root)
            for ctx in result.contexts:
                out[ctx.claim.claim_id] = (ctx, source)
        return out

    def catalog(self) -> tuple[ClaimEntry, ...]:
        """Official sample and synthetic claims (no expected label is read)."""
        return tuple(entry(ctx) for ctx, _ in self._official_contexts().values())

    # --- live plan --------------------------------------------------------------------------
    def live_plan(self, claim_id: str, max_attempts: int | None = None) -> LivePlan:
        found = self._official_contexts().get(claim_id)
        if found is None:
            raise KeyError(claim_id)
        return self._plan(found[0], max_attempts)

    def _plan(self, ctx: ClaimContext, max_attempts: int | None) -> LivePlan:
        settings = self._settings_loader()
        images = len(ctx.claim.attachments_of(AttachmentType.IMAGE))
        docs = len(ctx.claim.attachments) - images
        per_request = 1 + settings.ai_max_retries
        planned = (images + docs) * per_request
        cap = planned if max_attempts is None else max_attempts
        return LivePlan(
            claim_id=ctx.claim.claim_id,
            gemini_configured=settings.gemini_configured,
            model=settings.gemini_model,
            image_requests=images,
            document_requests_max=docs,
            attempts_per_request=per_request,
            max_attempts=min(cap, MAX_LIVE_ATTEMPTS),
            timeout_seconds=settings.ai_timeout_seconds,
        )

    def benchmark_plan(self, claim_ids: list[str] | None = None) -> dict[str, object]:
        """Planned worst case for a multi-claim live run (no provider call)."""
        plans = [
            self.live_plan(e.claim_id)
            for e in self.catalog()
            if claim_ids is None or e.claim_id in claim_ids
        ]
        return {
            "claims": [p.model_dump() for p in plans],
            "image_requests": sum(p.image_requests for p in plans),
            "document_requests_max": sum(p.document_requests_max for p in plans),
            "worst_case_attempts": sum(
                (p.image_requests + p.document_requests_max) * p.attempts_per_request for p in plans
            ),
        }

    def live_session(self, max_attempts: int) -> LiveSession:
        """Create the shared live provider for a benchmark (no request is sent here)."""
        if not 0 <= max_attempts <= MAX_GLOBAL_ATTEMPTS:
            raise ValueError(f"max_attempts must be in [0, {MAX_GLOBAL_ATTEMPTS}]")
        settings = self._settings_loader()
        if not settings.gemini_configured:
            reason = "live mode unavailable: GEMINI_API_KEY and GEMINI_MODEL must both be set"
            return LiveSession(None, reason, max_attempts)
        try:
            inner = (self._live_factory or GeminiProvider.from_settings)(settings)
        except ProviderError as exc:
            return LiveSession(None, f"live mode unavailable: {exc.error.message}", max_attempts)
        if inner.simulated:
            raise ValueError("live mode refuses a simulated provider")
        return LiveSession(BudgetedProvider(inner, max_attempts), None, max_attempts)

    # --- analysis ---------------------------------------------------------------------------
    def analyze(
        self, request: AnalysisRequest, *, live_session: LiveSession | None = None
    ) -> AnalysisRun:
        t0 = time.perf_counter()
        contexts = self._official_contexts()
        found = contexts.get(request.claim_id)
        if found is None:
            return self._failed(
                request.claim_id,
                "unknown",
                request.mode,
                RunStatus.INVALID_INPUT,
                _err(ErrorCode.INVALID_INPUT, f"unknown claim {request.claim_id!r}"),
            )
        ctx, source = found
        return self.analyze_context(
            ctx,
            source,
            request.mode,
            confirm_live_synthetic=request.confirm_live_synthetic,
            max_attempts=request.max_attempts,
            normalization_ms=_ms(t0),
            live_session=live_session,
        )

    def analyze_file(
        self,
        claim_file: Path,
        *,
        claim_id: str | None,
        roots: tuple[Path, ...],
        display_root: Path,
        mode: RunMode,
        confirm_live_synthetic: bool = False,
        max_attempts: int | None = None,
        policies: PolicyRegister | None = None,
    ) -> AnalysisRun:
        """Analyze a claim from any claim file (uploads, evaluation datasets).

        ``policies`` defaults to the official synthetic register.
        """
        t0 = time.perf_counter()
        register = policies or self.policies
        source = ClaimSource(claim_file, roots, display_root, register)
        result = normalize_claim_file(claim_file, policies=register, display_root=display_root)
        label = claim_file.name
        if not result.contexts:
            errors = [e for _, failure in result.failures for e in failure.errors] or [
                _err(ErrorCode.INVALID_INPUT, "no claim found in the file")
            ]
            return self._failed(
                claim_id or "unknown", label, mode, RunStatus.INVALID_INPUT, *errors
            )
        contexts = {c.claim.claim_id: c for c in result.contexts}
        ctx = contexts.get(claim_id) if claim_id else result.contexts[0]
        if ctx is None:
            return self._failed(
                claim_id or "unknown",
                label,
                mode,
                RunStatus.INVALID_INPUT,
                _err(ErrorCode.INVALID_INPUT, f"claim {claim_id!r} not in the file"),
            )
        return self.analyze_context(
            ctx,
            source,
            mode,
            confirm_live_synthetic=confirm_live_synthetic,
            max_attempts=max_attempts,
            normalization_ms=_ms(t0),
        )

    def analyze_context(
        self,
        ctx: ClaimContext,
        source: ClaimSource,
        mode: RunMode,
        *,
        confirm_live_synthetic: bool = False,
        max_attempts: int | None = None,
        normalization_ms: float | None = None,
        live_session: LiveSession | None = None,
    ) -> AnalysisRun:
        t_total = time.perf_counter()
        claim_id = ctx.claim.claim_id
        stages = [
            StageTiming(
                stage="normalization",
                status="ok",
                duration_ms=normalization_ms,
                detail=f"policy {ctx.policy_resolution}; {len(ctx.gaps)} ingestion gap(s); "
                f"{len(ctx.rejected_attachments)} rejected attachment(s)",
            )
        ]
        if mode is RunMode.LIVE and not confirm_live_synthetic:
            return self._failed(
                claim_id,
                ctx.source_file,
                mode,
                RunStatus.LIVE_NOT_AUTHORIZED,
                _err(
                    ErrorCode.INVALID_INPUT,
                    "live mode requires explicit confirmation that only synthetic data is sent "
                    "to a free-tier Gemini project; no request was sent",
                ),
            )
        loader = AttachmentLoader(list(source.roots), display_root=source.display_root)
        t = time.perf_counter()
        provider, info, unavailable = self._provider(ctx, mode, loader, max_attempts, live_session)
        attempts_before = provider.used_attempts if isinstance(provider, BudgetedProvider) else 0
        refused_before = provider.refused_calls if isinstance(provider, BudgetedProvider) else 0
        provider_setup_ms = _ms(t)

        t = time.perf_counter()
        handoff = extract_claim(
            ctx,
            loader=loader,
            mode=EXTRACTION_MODE[mode],
            provider=provider,
            provider_unavailable_reason=unavailable,
        )
        extraction_ms = _ms(t)
        info = _with_usage(info, handoff, provider, attempts_before, refused_before)
        provider_status = "unavailable" if unavailable else "ok"
        provider_detail = unavailable or (info.provider or "no AI provider (deterministic)")
        if info.live_status == "not_required":
            provider_status = "skipped"
            provider_detail = "no provider inference needed"
        stages.append(
            StageTiming(
                stage="provider_setup",
                status=provider_status,
                duration_ms=provider_setup_ms,
                detail=provider_detail,
            )
        )
        stages.append(
            StageTiming(
                stage="extraction",
                status="ok" if handoff.valid else "invalid",
                duration_ms=extraction_ms,
                detail=f"{len(handoff.store.evidences)} evidence item(s); "
                f"{len(handoff.store.agent_failures)} agent error(s)",
            )
        )
        for agent in handoff.agents:
            stages.append(
                StageTiming(
                    stage=f"extraction:{agent.agent_name}",
                    status=agent.status.value,
                    duration_ms=agent.metadata.latency_ms,
                    detail=agent.skip_reason,
                )
            )
        t = time.perf_counter()
        images = self._previews(ctx, loader)
        stages.append(
            StageTiming(
                stage="grounding_previews",
                status="ok",
                duration_ms=_ms(t),
                detail=f"{len(images)} image(s) re-rendered for display (not sent anywhere)",
            )
        )
        timings = {"normalization_ms": normalization_ms or 0.0, "extraction_ms": extraction_ms}
        return self._finish(handoff, info, mode, stages, timings, images, ctx.source_file, t_total)

    def reason_handoff(self, handoff: ExtractionHandoff, requested_mode: RunMode) -> AnalysisRun:
        """Re-run M3 on a saved M2 handoff, offline (no provider, no new model call).

        Used to re-evaluate a recorded live run. The extraction latency is the one recorded
        in the handoff; reasoning latency is measured now.
        """
        if EXTRACTION_MODE[requested_mode] is not handoff.mode:
            raise ValueError(
                f"handoff mode {handoff.mode.value} does not match {requested_mode.value}"
            )
        info = ExecutionInfo(
            requested_mode=requested_mode,
            extraction_mode=handoff.mode,
            provider=next((c.provider for c in handoff.provider_calls), None),
            model=next((c.model for c in handoff.provider_calls if c.model), None),
            attempts_used=sum(c.attempts for c in handoff.provider_calls) or None,
            reevaluated_from_handoff=True,
        )
        info = _with_usage(info, handoff, None, 0, 0)
        stages = [
            StageTiming(
                stage="extraction",
                status="recorded",
                duration_ms=handoff.latency_ms,
                detail="loaded from a saved handoff; no provider call in this run",
            )
        ]
        timings = {"extraction_ms": handoff.latency_ms or 0.0}
        return self._finish(
            handoff,
            info,
            requested_mode,
            stages,
            timings,
            (),
            handoff.source_file,
            time.perf_counter(),
        )

    def _finish(
        self,
        handoff: ExtractionHandoff,
        info: ExecutionInfo,
        mode: RunMode,
        stages: list[StageTiming],
        timings: dict[str, float],
        images: tuple[ImagePreview, ...],
        claim_source: str,
        t_total: float,
    ) -> AnalysisRun:
        normalization_ms = timings.get("normalization_ms", 0.0)
        claim_id = handoff.claim_id
        common = {
            "run_id": new_run_id(),
            "created_at": utc_now(),
            "claim_id": claim_id,
            "claim_source": claim_source,
            "execution": info,
            "modalities": modalities(handoff),
            "handoff": handoff,
            "images": images,
        }
        if not handoff.valid:
            issues = [i.message for i in handoff.validation.issues] + list(handoff.evidence_issues)
            timings["total_ms"] = round(_ms(t_total) + normalization_ms, 3)
            return AnalysisRun(
                status=RunStatus.EXTRACTION_INVALID,
                stages=(*stages, StageTiming(stage="reasoning", status="skipped")),
                errors=(
                    _err(
                        ErrorCode.SCHEMA_INVALID,
                        "extraction handoff failed validation: " + "; ".join(issues[:5]),
                    ),
                    *handoff.store.agent_failures,
                ),
                timings_ms=timings,
                **common,
            )

        config = (
            ReasoningConfig(include_simulated_evidence=True)
            if mode is RunMode.SIMULATION
            else DEFAULT_CONFIG
        )
        t = time.perf_counter()
        result = reason_claim(handoff, config=config, contract=self.contract)
        reasoning_ms = _ms(t)
        timings["reasoning_ms"] = reasoning_ms
        timings["total_ms"] = round(_ms(t_total) + normalization_ms, 3)
        levels = (
            ", ".join(level.value for level in result.validation.levels_checked)
            if result.validation
            else "none"
        )
        stages.append(
            StageTiming(
                stage="reasoning",
                status=result.status,
                duration_ms=reasoning_ms,
                detail=f"TrustGate levels checked: {levels}; validation {result.validation_status}",
            )
        )
        if result.status == "decided" and result.l3_validated:
            status = RunStatus.DECIDED
        elif result.status == "rejected" or (result.status == "decided"):
            status = RunStatus.DECISION_REJECTED
        else:
            status = RunStatus.REASONING_ERROR
        return AnalysisRun(
            status=status,
            stages=tuple(stages),
            reasoning=result,
            errors=(*result.errors, *handoff.store.agent_failures),
            timings_ms=timings,
            **common,
        )

    # --- helpers ----------------------------------------------------------------------------
    def _failed(
        self,
        claim_id: str,
        source: str,
        mode: RunMode,
        status: RunStatus,
        *errors: StructuredError,
    ) -> AnalysisRun:
        return AnalysisRun(
            run_id=new_run_id(),
            created_at=utc_now(),
            claim_id=claim_id,
            claim_source=source,
            status=status,
            execution=ExecutionInfo(requested_mode=mode, extraction_mode=EXTRACTION_MODE[mode]),
            stages=(StageTiming(stage="normalization", status=status.value),),
            errors=errors,
        )

    def _provider(
        self,
        ctx: ClaimContext,
        mode: RunMode,
        loader: AttachmentLoader,
        max_attempts: int | None,
        live_session: LiveSession | None = None,
    ) -> tuple[StructuredExtractionProvider | None, ExecutionInfo, str | None]:
        base = {"requested_mode": mode, "extraction_mode": EXTRACTION_MODE[mode]}
        if mode is RunMode.DETERMINISTIC:
            return None, ExecutionInfo(**base), None
        if mode is RunMode.SIMULATION:
            provider = self._simulation_provider(ctx, loader)
            return (
                provider,
                ExecutionInfo(
                    **base,
                    simulated=True,
                    simulation_source=f"runtime MockProvider scripted from {SIMULATION_RESPONSES}",
                    provider=provider.name,
                    model="mock-deterministic",
                ),
                None,
            )
        if live_session is not None:
            shared = live_session.provider
            if shared is None:
                reason = live_session.unavailable or "live mode unavailable"
                return None, ExecutionInfo(**base, live_unavailable_reason=reason), reason
            return (
                shared,
                ExecutionInfo(
                    **base,
                    provider=shared.name,
                    model=shared.model,
                    attempt_budget=live_session.max_attempts,
                    budget_scope="global",
                ),
                None,
            )
        plan = self._plan(ctx, max_attempts)
        settings = self._settings_loader()
        if not settings.gemini_configured:
            reason = "live mode unavailable: GEMINI_API_KEY and GEMINI_MODEL must both be set"
            return None, ExecutionInfo(**base, live_unavailable_reason=reason), reason
        try:
            inner = (self._live_factory or GeminiProvider.from_settings)(settings)
        except ProviderError as exc:
            reason = f"live mode unavailable: {exc.error.message}"
            return None, ExecutionInfo(**base, live_unavailable_reason=reason), reason
        if inner.simulated:
            raise ValueError("live mode refuses a simulated provider")
        provider = BudgetedProvider(inner, plan.max_attempts)
        return (
            provider,
            ExecutionInfo(
                **base,
                provider=provider.name,
                model=provider.model,
                attempt_budget=plan.max_attempts,
                budget_scope="run",
            ),
            None,
        )

    def _simulation_provider(self, ctx: ClaimContext, loader: AttachmentLoader) -> MockProvider:
        path = self.repo_root / SIMULATION_RESPONSES
        scripted = json.loads(path.read_text(encoding="utf-8"))["responses"]
        responses: dict[str, MockResponse] = {}
        for attachment in ctx.claim.attachments_of(AttachmentType.IMAGE):
            try:
                loaded = loader.load(attachment, ctx.base_dir)
            except AttachmentError:
                continue  # the vision agent reports the load failure itself
            entry = scripted.get(lf_sha256(loaded.data))
            if entry is not None:
                request_id = f"req-{slug(ctx.claim.claim_id)}-{attachment.attachment_id}-vision"
                responses[request_id] = MockResponse(
                    entry["fields"], entry.get("self_reported_confidence")
                )
        # Unscripted images and any document request fail explicitly (nothing is invented).
        return MockProvider(responses)

    def _previews(self, ctx: ClaimContext, loader: AttachmentLoader) -> tuple[ImagePreview, ...]:
        previews = []
        for attachment in ctx.claim.attachments_of(AttachmentType.IMAGE):
            try:
                loaded = loader.load(attachment, ctx.base_dir)
                model_input = prepare_image(loaded, loader.limits, strip_svg_text=True)
                original = prepare_image(loaded, loader.limits, strip_svg_text=False)
            except (AttachmentError, ImageProcessingError):
                continue
            previews.append(
                ImagePreview(
                    attachment_id=attachment.attachment_id,
                    file_name=Path(attachment.source_ref).name,
                    inference_png=model_input.data,
                    original_png=original.data if original.data != model_input.data else None,
                    width=model_input.width,
                    height=model_input.height,
                    steps=model_input.steps,
                    synthetic_rendering=model_input.synthetic_rendering,
                    labels_removed=any(s.startswith("svg_text_removed") for s in model_input.steps),
                )
            )
        return tuple(previews)


def entry(ctx: ClaimContext) -> ClaimEntry:
    claim = ctx.claim
    images = len(claim.attachments_of(AttachmentType.IMAGE))
    itype = claim.incident.incident_type
    return ClaimEntry(
        claim_id=claim.claim_id,
        source_file=ctx.source_file,
        incident_type=getattr(itype, "value", itype),
        incident_date=str(claim.incident.date),
        declared_amount=claim.financials.declared_amount,
        attachment_count=len(claim.attachments),
        image_count=images,
        document_count=len(claim.attachments) - images,
    )


def modalities(handoff: ExtractionHandoff) -> tuple[ModalityStatus, ...]:
    out = []
    for agent in handoff.agents:
        meta = agent.metadata
        out.append(
            ModalityStatus(
                modality=_MODALITY.get(agent.agent_name, "form"),  # type: ignore[arg-type]
                agent=agent.agent_name,
                status=agent.status.value,
                evidence_count=len(agent.evidence_ids),
                error_count=len(agent.errors),
                simulated=meta.simulated,
                live=bool(meta.provider) and not meta.simulated,
                skip_reason=agent.skip_reason,
                observed=bool(agent.evidence_ids),
            )
        )
    return tuple(out)


def _with_usage(
    info: ExecutionInfo,
    handoff: ExtractionHandoff,
    provider: StructuredExtractionProvider | None,
    attempts_before: int,
    refused_before: int,
) -> ExecutionInfo:
    external = sum(1 for c in handoff.provider_calls if c.external_request)
    update: dict[str, object] = {
        "simulated": handoff.simulated,
        "live_inference": handoff.live_inference,
        "external_requests": external,
    }
    if isinstance(provider, BudgetedProvider):
        update["attempts_used"] = provider.used_attempts - attempts_before
        update["refused_calls"] = provider.refused_calls - refused_before
        update["budget_attempts_used_total"] = provider.used_attempts
    if handoff.mode is ExtractionMode.LIVE:
        vision = next((a for a in handoff.agents if a.agent_name == "vision-agent"), None)
        has_images = bool(handoff.claim.attachments_of(AttachmentType.IMAGE))
        vision_ok = vision is not None and (
            vision.status.value == "success"
            or (vision.status.value == "skipped" and not has_images)
        )
        calls_ok = all(c.outcome == "success" for c in handoff.provider_calls)
        update["live_complete"] = handoff.live_inference and vision_ok and calls_ok
        update["live_status"] = _live_status(handoff, has_images, vision_ok, calls_ok)
    if update.get("live_status") == "not_required":
        update["live_unavailable_reason"] = None
    elif handoff.mode is ExtractionMode.LIVE and not handoff.live_inference:
        update["live_unavailable_reason"] = info.live_unavailable_reason or (
            "no successful live provider call (see provider errors)"
        )
    return info.model_copy(update=update)


def _live_status(
    handoff: ExtractionHandoff, has_images: bool, vision_ok: bool, calls_ok: bool
) -> LiveStatus:
    """Actual live execution, independent of the requested mode (see ``ExecutionInfo``).

    A handoff written by the current extraction agents carries ``live_no_call_needed``: the
    agents report whether any modality needed a model (an image, a scanned page, or a text
    document whose key fields deterministic parsing could not settle). That flag decides
    directly, so a document that needed the model is never "not required" merely because
    no provider was configured. Older handoffs without the field fall back to a
    conservative derivation: no image, no provider call and no agent error.
    """
    if "live_no_call_needed" in handoff.model_fields_set:
        required = not handoff.live_no_call_needed
    else:
        required = (
            has_images
            or bool(handoff.provider_calls)
            or any(a.errors for a in handoff.agents)
            or bool(handoff.store.agent_failures)
        )
    if not required:
        return "not_required"
    if handoff.live_inference:
        return "live_complete" if vision_ok and calls_ok else "live_partial"
    return "live_failed"


__all__ = ["ClaimSource", "Coordinator", "entry", "lf_sha256", "modalities"]

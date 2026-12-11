"""Vision Agent (M2.6): provider-independent visual damage observation.

Per image attachment: secure load -> safe decoding / SVG sanitization and
rasterization (text labels removed by default) -> one structured request to the
provider -> local semantic validation -> vocabulary evidence with grounding.

Without a provider the agent still loads and checks every image, then reports
``provider_unavailable`` and a ``not_observed`` gap: it never substitutes
observations. Mock providers yield evidence explicitly marked ``[SIMULATED]``.
"""

from __future__ import annotations

import time
from typing import Any

from vericlaim.agents.common import (
    CONFIDENCE_VISION_CAP,
    CONFIDENCE_VISION_DEFAULT,
    AgentRun,
    RunState,
    record_provider_call,
)
from vericlaim.agents.prompts import (
    VISION_INSTRUCTIONS,
    VISION_OUTPUT_SCHEMA,
    VISION_PROMPT_VERSION,
    VISION_SCHEMA_VERSION,
    VISION_TASK,
)
from vericlaim.agents.vocabulary import (
    DAMAGE_PRESENCE,
    ObservationStatus,
    QualityState,
    SemanticField,
    ValueStatus,
    ValueType,
    build_evidence,
    slug,
)
from vericlaim.core.agent_result import AgentResult
from vericlaim.core.claim import Attachment, NormalizedClaim
from vericlaim.core.enums import AttachmentType, ErrorCode, ExtractionMethod, SourceType
from vericlaim.core.evidence import Provenance
from vericlaim.ingestion.attachments import AttachmentError, AttachmentLoader, LoadedAttachment
from vericlaim.ingestion.images import ImageProcessingError, PreparedImage, prepare_image
from vericlaim.ingestion.models import ClaimContext, GapKind, IngestionGap
from vericlaim.providers.base import (
    ExtractionRequest,
    ProviderError,
    StructuredExtractionProvider,
)

AGENT_NAME = "vision-agent"


def validate_vision_fields(fields: dict[str, Any]) -> list[str]:
    """Semantic checks beyond the JSON schema. Any problem rejects the whole response."""
    problems: list[str] = []
    visible = set(fields["visible_parts"])
    quality = fields["image_quality"]
    seen: set[str] = set()
    if not fields["vehicle_visible"] and visible:
        problems.append("vehicle_visible is false but visible_parts is not empty")
    for index, obs in enumerate(fields["observations"]):
        where = f"observations[{index}] ({obs['part']})"
        status = ObservationStatus(obs["status"])
        damage, severity = obs["damage_type"], obs["severity"]
        if obs["part"] in seen:
            problems.append(f"{where}: duplicate observation for the same part")
        seen.add(obs["part"])
        if status is ObservationStatus.DAMAGE_VISIBLE and (damage == "none" or severity == "none"):
            problems.append(f"{where}: damage_visible requires a damage type and severity")
        if status is ObservationStatus.NO_DAMAGE_VISIBLE and (damage, severity) != ("none", "none"):
            problems.append(f"{where}: no_damage_visible requires damage_type and severity 'none'")
        if status in (ObservationStatus.REGION_NOT_VISIBLE, ObservationStatus.INCONCLUSIVE) and (
            damage not in ("unknown", "none") or severity not in ("unknown", "none")
        ):
            problems.append(f"{where}: {status.value} cannot state a damage type or severity")
        if status is ObservationStatus.REGION_NOT_VISIBLE and obs["part"] in visible:
            problems.append(f"{where}: region_not_visible for a part listed as visible")
        if status is not ObservationStatus.REGION_NOT_VISIBLE and obs["part"] not in visible:
            problems.append(f"{where}: observation about a part not listed as visible")
        if quality == "unusable" and status in (
            ObservationStatus.DAMAGE_VISIBLE,
            ObservationStatus.NO_DAMAGE_VISIBLE,
        ):
            problems.append(f"{where}: an unusable image cannot support a conclusion")
        bbox = obs.get("bbox")
        if bbox is not None:
            if status not in (ObservationStatus.DAMAGE_VISIBLE, ObservationStatus.INCONCLUSIVE):
                problems.append(f"{where}: bbox only allowed for visible or inconclusive damage")
            elif not (bbox["x_min"] < bbox["x_max"] and bbox["y_min"] < bbox["y_max"]):
                problems.append(f"{where}: bbox is not a valid rectangle (min must be < max)")
    return problems


class VisionAgent:
    def __init__(
        self,
        context: ClaimContext,
        loader: AttachmentLoader,
        provider: StructuredExtractionProvider | None = None,
        *,
        strip_svg_text: bool = True,
        unavailable_reason: str | None = None,
    ) -> None:
        self.context = context
        self.loader = loader
        self.provider = provider
        self.strip_svg_text = strip_svg_text
        self.unavailable_reason = unavailable_reason

    @property
    def name(self) -> str:
        return AGENT_NAME

    def run(self, claim: NormalizedClaim) -> AgentResult:
        return self.run_detailed(claim).result

    def run_detailed(self, claim: NormalizedClaim) -> AgentRun:
        state = RunState(agent_name=AGENT_NAME)
        if claim != self.context.claim:
            state.error(ErrorCode.INVALID_INPUT, "claim does not match the ingestion context")
            return state.finish()
        images = claim.attachments_of(AttachmentType.IMAGE)
        if not images:
            return state.finish(skip_reason="the claim has no image attachment")
        state.inference_needed = True
        if self.provider is not None:
            state.provider, state.simulated = self.provider.name, self.provider.simulated
            state.model = getattr(self.provider, "model", None)
        for attachment in images:
            self._one(state, claim, attachment)
        return state.finish()

    def _not_observed(self, state: RunState, attachment: Attachment, why: str) -> None:
        state.gaps.append(
            IngestionGap(
                gap_id=f"gap-visual-observation-not-observed-{attachment.attachment_id}",
                kind=GapKind.NOT_OBSERVED,
                field="visual_observation",
                description=f"no visual observation for {attachment.attachment_id}: {why}",
                attachment_id=attachment.attachment_id,
                expected_source_type=SourceType.IMAGE,
            )
        )

    def _one(self, state: RunState, claim: NormalizedClaim, attachment: Attachment) -> None:
        att = attachment.attachment_id
        try:
            loaded = self.loader.load(attachment, self.context.base_dir)
            prepared = prepare_image(loaded, self.loader.limits, strip_svg_text=self.strip_svg_text)
        except AttachmentError as exc:
            state.add_error(exc.error)
            self._not_observed(state, attachment, "attachment unavailable or rejected")
            return
        except ImageProcessingError as exc:
            state.error(exc.code, f"{att}: {exc}", attachment_id=att)
            self._not_observed(state, attachment, str(exc))
            return
        if self.provider is None:
            reason = self.unavailable_reason or "no image analysis provider configured"
            state.error(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"{att}: {reason}; image not analysed",
                attachment_id=att,
            )
            self._not_observed(state, attachment, reason)
            return
        request = ExtractionRequest(
            request_id=f"req-{slug(claim.claim_id)}-{att}-vision",
            task=VISION_TASK,
            modality=AttachmentType.IMAGE,
            attachment_id=att,
            media_type=prepared.media_type,
            output_schema=VISION_OUTPUT_SCHEMA,
            instructions=VISION_INSTRUCTIONS,
        )
        t0 = time.perf_counter()
        try:
            response = self.provider.extract(request, prepared.data)
        except ProviderError as exc:
            record_provider_call(
                state,
                self.provider,
                request,
                outcome=exc.error.code.value,
                latency_ms=(time.perf_counter() - t0) * 1000,
                model=state.model,
            )
            state.add_error(exc.error.model_copy(update={"attachment_id": att}))
            self._not_observed(state, attachment, exc.error.code.value)
            return
        state.model = response.model
        record_provider_call(
            state,
            self.provider,
            request,
            outcome="success",
            latency_ms=response.latency_ms or (time.perf_counter() - t0) * 1000,
            model=response.model,
        )
        fields = dict(response.fields)
        problems = validate_vision_fields(fields)
        if problems:
            state.error(
                ErrorCode.SCHEMA_INVALID,
                f"{att}: vision output rejected: {'; '.join(problems[:3])}",
                attachment_id=att,
            )
            self._not_observed(state, attachment, "provider output failed validation")
            return
        _Emitter(
            state,
            loaded,
            prepared,
            response.provider,
            response.model,
            response.simulated,
            request.request_id,
            _generation_schema_version(self.provider, request.task),
        ).emit(fields)


def _generation_schema_version(provider: object, task: str) -> str | None:
    lookup = getattr(provider, "generation_schema_version", None)
    if not callable(lookup):
        return None
    version = lookup(task)
    return version if isinstance(version, str) and version else None


class _Emitter:
    def __init__(
        self,
        state: RunState,
        loaded: LoadedAttachment,
        prepared: PreparedImage,
        provider: str,
        model: str,
        simulated: bool,
        request_id: str,
        generation_schema_version: str | None = None,
    ) -> None:
        self.state, self.loaded, self.prepared = state, loaded, prepared
        self.provider, self.model, self.simulated = provider, model, simulated
        self.att = loaded.attachment_id
        self.grounding = {
            "original_ref": loaded.source_ref,
            "attachment_sha256": loaded.sha256,
            "preprocessing": prepared.metadata(),
            "request_id": request_id,
            "prompt_version": VISION_PROMPT_VERSION,
            "schema_version": VISION_SCHEMA_VERSION,
            "observation_method": "simulated_ai_vision" if simulated else "ai_vision",
            "synthetic_rendering": prepared.synthetic_rendering,
        }
        if generation_schema_version is not None:
            # Provider-facing decoding schema (e.g. vision-gen-v1). "schema_version" stays the
            # strict contract the output was validated against (vision-schema-v1).
            self.grounding["generation_schema_version"] = generation_schema_version
        prefix = "[SIMULATED] " if simulated else ""
        kind = "rendered synthetic drawing" if prepared.synthetic_rendering else "image"
        self.lead = f"{prefix}Visual analysis of {kind} {loaded.display_path}"

    def _provenance(self, field: str, value: Any, location: str) -> Provenance:
        return Provenance(
            extraction_method=ExtractionMethod.AI_STRUCTURED_EXTRACTION,
            source_format=self.loaded.media_type,
            field_name=field,
            extracted_value=value,
            source_location=location,
            provider=self.provider,
            model=self.model,
            simulated=self.simulated,
        )

    def _add(
        self,
        *,
        suffix: str,
        field: SemanticField,
        value: Any,
        value_type: ValueType,
        text: str,
        confidence: float,
        basis: str,
        quality: QualityState,
        reasons: list[str],
        location: str,
        extra: dict[str, Any],
        raw: Any,
    ) -> None:
        self.state.evidences.append(
            build_evidence(
                evidence_id=f"ev-image-{self.att}-{suffix}",
                source_type=SourceType.IMAGE,
                claim=text,
                confidence=confidence,
                confidence_basis=basis,
                source_ref=f"{self.loaded.display_path}#{location}",
                field=field,
                value=value,
                value_type=value_type,
                value_status=ValueStatus.OBSERVED,
                quality=quality,
                quality_reasons=reasons,
                attachment_id=self.att,
                extra={"source_category": "image", **self.grounding, **extra},
                provenance=self._provenance(field.value, raw, location),
            )
        )

    def emit(self, fields: dict[str, Any]) -> None:
        quality = fields["image_quality"]
        degraded = quality in ("poor", "unusable")
        issues = list(fields.get("quality_issues") or [])
        if quality == "unusable":
            self.state.error(
                ErrorCode.LOW_QUALITY,
                f"{self.att}: image reported as unusable",
                attachment_id=self.att,
            )
        reasons = [f"image quality reported as {quality}", *issues] if degraded else []
        self._add(
            suffix="image-quality",
            field=SemanticField.IMAGE_QUALITY,
            value=quality,
            value_type=ValueType.ENUM,
            text=f"{self.lead}: image quality '{quality}', view '{fields['view']}'.",
            confidence=CONFIDENCE_VISION_DEFAULT,
            basis="fixed_rule:vision_default",
            quality=QualityState.LOW_QUALITY if degraded else QualityState.SUFFICIENT,
            reasons=reasons,
            location="image",
            extra={
                "view": fields["view"],
                "vehicle_visible": fields["vehicle_visible"],
                "quality_issues": issues,
            },
            raw={k: fields.get(k) for k in ("image_quality", "view", "vehicle_visible")},
        )
        visible = sorted(set(fields["visible_parts"]))
        self._add(
            suffix="visible-parts",
            field=SemanticField.VISIBLE_PARTS,
            value=visible,
            value_type=ValueType.LIST,
            text=f"{self.lead}: visible parts: {', '.join(visible) or 'none identified'}.",
            confidence=CONFIDENCE_VISION_DEFAULT,
            basis="fixed_rule:vision_default",
            quality=QualityState.SUFFICIENT if visible else QualityState.UNOBSERVABLE,
            reasons=[] if visible else ["no vehicle part identified in the image"],
            location="image",
            extra={},
            raw=fields["visible_parts"],
        )
        for obs in fields["observations"]:
            self._observation(obs, degraded)

    def _observation(self, obs: dict[str, Any], degraded: bool) -> None:
        status = ObservationStatus(obs["status"])
        part = obs["part"]
        reported = obs.get("confidence")
        confidence = (
            min(CONFIDENCE_VISION_CAP, reported)
            if reported is not None
            else CONFIDENCE_VISION_DEFAULT
        )
        conclusive = status in (
            ObservationStatus.DAMAGE_VISIBLE,
            ObservationStatus.NO_DAMAGE_VISIBLE,
        )
        if not conclusive:
            quality, reasons = QualityState.UNOBSERVABLE, [f"observation status {status.value}"]
        elif degraded:
            quality, reasons = QualityState.LOW_QUALITY, ["observed on a degraded image"]
        else:
            quality, reasons = QualityState.SUFFICIENT, []
        bbox = obs.get("bbox")
        localization = None
        if bbox is not None:
            localization = {
                **bbox,
                "coordinate_system": "normalized_xyxy_model_input",
                "estimated_by": "model",
            }
        phrase = {
            ObservationStatus.DAMAGE_VISIBLE: (
                f"{obs['severity']} {obs['damage_type'].replace('_', ' ')} visible on {part}"
            ),
            ObservationStatus.NO_DAMAGE_VISIBLE: f"no damage visible on {part}",
            ObservationStatus.REGION_NOT_VISIBLE: f"{part} is not visible",
            ObservationStatus.INCONCLUSIVE: f"inconclusive for {part}",
        }[status]
        self._add(
            suffix=f"obs-{slug(part)}",
            field=SemanticField.DAMAGE_OBSERVATION,
            value=status.value,
            value_type=ValueType.OBSERVATION,
            text=f"{self.lead}: {phrase}.",
            confidence=confidence,
            basis="model_reported_capped" if reported is not None else "fixed_rule:vision_default",
            quality=quality,
            reasons=reasons,
            location=f"region={part}",
            extra={
                "observation_status": status.value,
                "damage_part": part,
                "damage_presence": DAMAGE_PRESENCE[status],
                "damage_type": obs["damage_type"],
                "damage_severity": obs["severity"],
                "bbox": localization,
                "localization_status": "model_estimated" if bbox else "not_provided",
                "model_reported_confidence": reported,
                "notes": obs.get("notes"),
            },
            raw=dict(obs),
        )

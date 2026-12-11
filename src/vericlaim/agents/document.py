"""Document Agent (M2.4): deterministic-first extraction with adaptive AI fallback.

Strategy per document attachment:

1. Load securely and read text (TXT, text-layer PDF) or detect a scanned PDF.
2. Deterministic labeled-line parsing (``document_parser``). Values keep their
   line (and page) reference and the original text.
3. Only if key fields (repair amount, estimate date, document type) are missing,
   conflicting or ambiguous **and** a provider is available, ask the provider for
   structured extraction. Scanned PDFs are read from bounded page renderings.
4. AI values are accepted only after local checks: the quotation must occur in
   the text layer and must itself support the value. On scanned pages, which
   have no text layer, values are marked ``model_asserted`` with lower confidence.
5. A deterministic value is never overwritten. Disagreement is recorded on the
   deterministic evidence (``cross_check``) and lowers its quality to ``partial``.
"""

from __future__ import annotations

import re
import time
from typing import Any

from vericlaim.agents.common import (
    CONFIDENCE_AI_UNVERIFIED_CAP,
    CONFIDENCE_AI_VERIFIED_CAP,
    CONFIDENCE_CONFLICT,
    CONFIDENCE_DOC_ITEM,
    CONFIDENCE_DOC_LABELED,
    AgentRun,
    RunState,
    record_provider_call,
)
from vericlaim.agents.document_parser import (
    Candidate,
    ValueParseError,
    parse_date_text,
    parse_document_lines,
    parse_money,
)
from vericlaim.agents.prompts import (
    DOCUMENT_INSTRUCTIONS,
    DOCUMENT_OUTPUT_SCHEMA,
    DOCUMENT_PROMPT_VERSION,
    DOCUMENT_SCHEMA_VERSION,
    DOCUMENT_TASK,
)
from vericlaim.agents.vocabulary import (
    QualityState,
    SemanticField,
    ValueStatus,
    ValueType,
    build_evidence,
    normalize_text,
    slug,
)
from vericlaim.core.agent_result import AgentResult
from vericlaim.core.claim import NormalizedClaim
from vericlaim.core.enums import AttachmentType, ErrorCode, ExtractionMethod, SourceType
from vericlaim.core.evidence import Provenance
from vericlaim.ingestion.attachments import AttachmentError, AttachmentLoader, LoadedAttachment
from vericlaim.ingestion.documents import DocumentReadError, DocumentText, read_document
from vericlaim.ingestion.models import ClaimContext, GapKind, IngestionGap
from vericlaim.providers.base import (
    ExtractionRequest,
    ProviderError,
    StructuredExtractionProvider,
)

AGENT_NAME = "document-agent"
KEY_FIELDS = (SemanticField.REPAIR_AMOUNT, SemanticField.ESTIMATE_DATE)
# Defence in depth only: imperative phrasing typical of injected instructions.
_INSTRUCTION_RE = re.compile(
    r"\b(ignore|disregard|instructions?|you are|set the|override|reveal|prompt|api key|"
    r"ignorez|ignorer|consignes?)\b"
)


def _gap(kind: GapKind, field: str, description: str, attachment_id: str) -> IngestionGap:
    return IngestionGap(
        gap_id=f"gap-{slug(field)}-{slug(kind.value)}-{attachment_id}",
        kind=kind,
        field=field,
        description=description,
        attachment_id=attachment_id,
        expected_source_type=SourceType.PDF,
    )


def _contains(haystack_norm: str, quote: str) -> bool:
    needle = normalize_text(quote)
    return bool(needle) and needle in haystack_norm


class DocumentAgent:
    def __init__(
        self,
        context: ClaimContext,
        loader: AttachmentLoader,
        provider: StructuredExtractionProvider | None = None,
        *,
        adaptive: bool = True,
    ) -> None:
        self.context = context
        self.loader = loader
        self.provider = provider
        self.adaptive = adaptive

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
        documents = claim.attachments_of(AttachmentType.PDF)
        if not documents:
            return state.finish(skip_reason="the claim has no document attachment")
        for attachment in documents:
            try:
                loaded = self.loader.load(attachment, self.context.base_dir)
            except AttachmentError as exc:
                state.add_error(exc.error)
                state.gaps.append(
                    _gap(
                        GapKind.ATTACHMENT_UNAVAILABLE,
                        "document",
                        exc.error.message,
                        attachment.attachment_id,
                    )
                )
                continue
            try:
                document = read_document(loaded, self.loader.limits)
            except DocumentReadError as exc:
                state.error(
                    exc.code,
                    f"{attachment.attachment_id}: {exc}",
                    attachment_id=attachment.attachment_id,
                )
                state.gaps.append(
                    _gap(
                        GapKind.ATTACHMENT_UNAVAILABLE,
                        "document",
                        str(exc),
                        attachment.attachment_id,
                    )
                )
                continue
            _DocumentRun(self, state, claim, loaded, document).execute()
        return state.finish()


class _DocumentRun:
    def __init__(
        self,
        agent: DocumentAgent,
        state: RunState,
        claim: NormalizedClaim,
        loaded: LoadedAttachment,
        document: DocumentText,
    ) -> None:
        self.agent, self.state, self.claim = agent, state, claim
        self.loaded, self.document = loaded, document
        self.att = loaded.attachment_id
        self.text_norm = normalize_text(document.full_text)
        self.deterministic: dict[SemanticField, dict[str, Any]] = {}
        self.cross_checks: dict[SemanticField, dict[str, Any]] = {}

    # --- helpers ------------------------------------------------------------------------
    def _id(self, field: SemanticField) -> str:
        return f"ev-pdf-{self.att}-{field.value.replace('_', '-')}"

    def _ref(self, location: str) -> str:
        return f"{self.loaded.display_path}#{location}"

    def _error(self, code: ErrorCode, message: str) -> None:
        self.state.error(code, f"{self.att}: {message}", attachment_id=self.att)

    def _gap(self, kind: GapKind, field: SemanticField, description: str) -> None:
        self.state.gaps.append(_gap(kind, field.value, description, self.att))

    # --- main flow ----------------------------------------------------------------------
    def execute(self) -> None:
        kind = self.document.kind
        if kind == "pdf_empty":
            self._error(ErrorCode.LOW_QUALITY, "PDF contains no text and no images")
            self._gap(
                GapKind.ATTACHMENT_UNAVAILABLE,
                SemanticField.DOCUMENT_TYPE,
                "empty PDF: nothing can be extracted",
            )
            return
        if kind == "pdf_scanned":
            self._scanned()
            return
        outcome = parse_document_lines(self.document.lines)
        for line, problem in outcome.problems:
            self._error(
                ErrorCode.EXTRACTION_FAILED, f"{line.location()}: value not extracted, {problem}"
            )
        self._collect(outcome.candidates)
        missing = [
            f
            for f in (*KEY_FIELDS, SemanticField.DOCUMENT_TYPE)
            if f not in self.deterministic or self.deterministic[f]["conflict"]
        ]
        if missing and self.agent.adaptive:
            self.state.inference_needed = True
            if self.agent.provider is not None:
                self._ai_text()
        self._emit_deterministic()
        for field in KEY_FIELDS:
            if field not in self.deterministic and not self._ai_emitted(field):
                self._gap(
                    GapKind.NOT_FOUND_IN_SOURCE,
                    field,
                    f"{field.value} not found in {self.loaded.display_path}",
                )

    def _ai_emitted(self, field: SemanticField) -> bool:
        return any(e.evidence_id == self._id(field) for e in self.state.evidences)

    # --- deterministic ------------------------------------------------------------------
    def _collect(self, candidates: list[Candidate]) -> None:
        by_field: dict[SemanticField, list[Candidate]] = {}
        for candidate in candidates:
            by_field.setdefault(candidate.field, []).append(candidate)
        for field, items in by_field.items():
            if field is SemanticField.REPAIR_AMOUNT:
                best = min(c.extra["label_priority"] for c in items)
                top = [c for c in items if c.extra["label_priority"] == best]
                values = {(c.value, c.extra["currency"]) for c in top}
                self.deterministic[field] = {
                    "items": top,
                    "all": items,
                    "conflict": len(values) > 1,
                }
            elif field in (SemanticField.REPAIR_PARTS, SemanticField.REPAIR_OPERATIONS):
                self.deterministic[field] = {"items": items, "conflict": False}
            else:
                values = {c.value for c in items}
                self.deterministic[field] = {"items": items, "conflict": len(values) > 1}

    def _provenance(self, candidate: Candidate) -> Provenance:
        return Provenance(
            extraction_method=ExtractionMethod.DETERMINISTIC_PARSER,
            source_format=self.loaded.media_type,
            field_name=candidate.label,
            extracted_value=candidate.raw_value,
            source_location=candidate.line.location(),
        )

    def _emit_deterministic(self) -> None:
        f = SemanticField
        for field, data in self.deterministic.items():
            items: list[Candidate] = data["items"]
            first = items[0]
            common = {
                "document_kind": self.document.kind,
                "raw_text": first.line.text,
                "parsing_rule": first.rule,
            }
            cross = self.cross_checks.get(field)
            reasons = []
            if cross is not None:
                common["cross_check"] = cross
                if cross["agreement"] == "conflict":
                    reasons.append("AI-assisted reading disagrees with the deterministic value")
            if field in (f.REPAIR_PARTS, f.REPAIR_OPERATIONS):
                self._emit_list(field, items, common)
                continue
            if data["conflict"]:
                candidates = [
                    {
                        "value": c.value,
                        "location": c.line.location(),
                        "text": c.line.text,
                        **{k: v for k, v in c.extra.items() if k != "label_priority"},
                    }
                    for c in items
                ]
                values = ", ".join(str(c.value) for c in items)
                self._emit(
                    field,
                    value=None,
                    status=ValueStatus.CONFLICTING,
                    value_type=_value_type(field),
                    candidate=first,
                    confidence=CONFIDENCE_CONFLICT,
                    basis="fixed_rule:conflicting_values",
                    quality=QualityState.PARTIAL,
                    reasons=["the document states several different values", *reasons],
                    extra={**common, "candidates": candidates},
                    text=f"The document {self.loaded.display_path} states conflicting "
                    f"{field.value.replace('_', ' ')} values: {values}.",
                )
                self._error(
                    ErrorCode.EXTRACTION_FAILED,
                    f"conflicting {field.value} values ({values}); none selected",
                )
                continue
            extra = dict(common)
            if field is f.REPAIR_AMOUNT:
                extra.update(
                    currency=first.extra["currency"], amount_basis=first.extra["amount_basis"]
                )
                others = [c for c in data["all"] if c not in items]
                if others:
                    extra["other_amounts"] = [
                        {
                            "value": c.value,
                            "currency": c.extra["currency"],
                            "amount_basis": c.extra["amount_basis"],
                            "location": c.line.location(),
                        }
                        for c in others
                    ]
                if first.extra["currency"] is None:
                    reasons.append("no currency is written next to the amount")
            text = _statement(field, first.value, first.extra, self.loaded.display_path)
            self._emit(
                field,
                value=first.value,
                status=ValueStatus.STATED,
                value_type=_value_type(field),
                candidate=first,
                confidence=CONFIDENCE_DOC_LABELED,
                basis="fixed_rule:labeled_line",
                quality=QualityState.PARTIAL if reasons else QualityState.SUFFICIENT,
                reasons=reasons,
                extra=extra,
                text=text,
            )

    def _emit_list(
        self, field: SemanticField, items: list[Candidate], common: dict[str, Any]
    ) -> None:
        canonical = sorted({c.value for c in items if c.value})
        unmapped = [c.raw_value for c in items if not c.value]
        entries = [
            {
                "canonical": c.value,
                "raw": c.raw_value,
                "location": c.line.location(),
                **c.extra,
            }
            for c in items
        ]
        label = "parts" if field is SemanticField.REPAIR_PARTS else "operations"
        reasons = (
            [f"{len(unmapped)} {label} could not be mapped to the vocabulary"] if unmapped else []
        )
        lines = sorted({c.line.location() for c in items})
        self._emit(
            field,
            value=canonical,
            status=ValueStatus.STATED,
            value_type=ValueType.LIST,
            candidate=items[0],
            confidence=CONFIDENCE_DOC_ITEM,
            basis="fixed_rule:labeled_line_item",
            quality=QualityState.PARTIAL if reasons else QualityState.SUFFICIENT,
            reasons=reasons,
            extra={
                **common,
                "raw_values": [c.raw_value for c in items],
                "items": entries,
                "unmapped_raw_values": unmapped,
                "locations": lines,
            },
            text=f"The document {self.loaded.display_path} lists repair {label}: "
            f"{', '.join(c.raw_value for c in items)}.",
        )

    def _emit(
        self,
        field: SemanticField,
        *,
        value: Any,
        status: ValueStatus,
        value_type: ValueType,
        candidate: Candidate,
        confidence: float,
        basis: str,
        quality: QualityState,
        reasons: list[str],
        extra: dict[str, Any],
        text: str,
    ) -> None:
        self.state.evidences.append(
            build_evidence(
                evidence_id=self._id(field),
                source_type=SourceType.PDF,
                claim=text,
                confidence=confidence,
                confidence_basis=basis,
                source_ref=self._ref(candidate.line.location()),
                field=field,
                value=value,
                value_type=value_type,
                value_status=status,
                quality=quality,
                quality_reasons=reasons,
                attachment_id=self.att,
                extra={
                    "source_category": "document",
                    "media_type": self.loaded.media_type,
                    **extra,
                },
                provenance=self._provenance(candidate),
            )
        )

    # --- AI-assisted --------------------------------------------------------------------
    def _request(self, suffix: str, media_type: str) -> ExtractionRequest:
        return ExtractionRequest(
            request_id=f"req-{slug(self.claim.claim_id)}-{self.att}-{suffix}",
            task=DOCUMENT_TASK,
            modality=AttachmentType.PDF,
            attachment_id=self.att,
            media_type=media_type,
            output_schema=DOCUMENT_OUTPUT_SCHEMA,
            instructions=DOCUMENT_INSTRUCTIONS,
        )

    def _call(self, request: ExtractionRequest, content: bytes) -> dict[str, Any] | None:
        provider = self.agent.provider
        if provider is None:  # pragma: no cover - guarded by callers
            return None
        self.state.provider = provider.name
        self.state.simulated = provider.simulated
        t0 = time.perf_counter()
        try:
            response = provider.extract(request, content)
        except ProviderError as exc:
            record_provider_call(
                self.state,
                provider,
                request,
                outcome=exc.error.code.value,
                latency_ms=(time.perf_counter() - t0) * 1000,
                model=getattr(provider, "model", None),
            )
            self.state.add_error(exc.error.model_copy(update={"attachment_id": self.att}))
            return None
        self.state.model = response.model
        record_provider_call(
            self.state,
            provider,
            request,
            outcome="success",
            latency_ms=response.latency_ms or (time.perf_counter() - t0) * 1000,
            model=response.model,
        )
        return {
            "fields": response.fields,
            "provider": response.provider,
            "model": response.model,
            "simulated": response.simulated,
            "request_id": request.request_id,
            "confidence": response.self_reported_confidence,
        }

    def _ai_text(self) -> None:
        request = self._request("document", "text/plain")
        result = self._call(request, self.document.full_text.encode("utf-8"))
        if result is not None:
            self._merge_ai(result, verified_text=True, page=None)

    def _scanned(self) -> None:
        self.state.inference_needed = True
        if self.agent.provider is None or not self.agent.adaptive:
            self._error(
                ErrorCode.EXTRACTION_FAILED,
                "scanned PDF has no text layer and no AI provider is available",
            )
            for field in KEY_FIELDS:
                self._gap(GapKind.NOT_OBSERVED, field, "scanned PDF not read: no AI provider")
            return
        for page, png in enumerate(self.document.rendered_pages, start=1):
            result = self._call(self._request(f"page-{page}", "image/png"), png)
            if result is not None:
                self._merge_ai(result, verified_text=False, page=page)
        for field in KEY_FIELDS:
            if not self._ai_emitted(field):
                self._gap(
                    GapKind.NOT_FOUND_IN_SOURCE,
                    field,
                    f"{field.value} not read from the scanned PDF",
                )

    def _merge_ai(self, result: dict[str, Any], *, verified_text: bool, page: int | None) -> None:
        fields = result["fields"]
        f = SemanticField
        proposals: dict[SemanticField, dict[str, Any]] = {}
        doc_type = fields.get("document_type")
        if doc_type and doc_type != "unknown":
            proposals[f.DOCUMENT_TYPE] = {"value": doc_type, "quote": None, "raw": doc_type}
        if fields.get("estimate_reference"):
            ref = fields["estimate_reference"]
            proposals[f.ESTIMATE_REFERENCE] = {
                "value": ref["value"],
                "quote": ref["quote"],
                "raw": ref,
            }
        if fields.get("estimate_date") and fields["estimate_date"].get("value"):
            item = fields["estimate_date"]
            proposals[f.ESTIMATE_DATE] = {
                "value": item["value"],
                "quote": item["quote"],
                "raw": item,
            }
        if fields.get("repair_amount"):
            item = fields["repair_amount"]
            proposals[f.REPAIR_AMOUNT] = {
                "value": float(item["value"]),
                "quote": item["quote"],
                "raw": item,
                "currency": item.get("currency"),
            }
        for field, proposal in proposals.items():
            problem = self._check_proposal(field, proposal, verified_text)
            if problem:
                self._error(
                    ErrorCode.SCHEMA_INVALID, f"AI-proposed {field.value} rejected: {problem}"
                )
                continue
            existing = self.deterministic.get(field)
            agrees = None
            if existing and not existing["conflict"]:
                agrees = existing["items"][0].value == proposal["value"]
            cross = {
                "method": ExtractionMethod.AI_STRUCTURED_EXTRACTION.value,
                "provider": result["provider"],
                "model": result["model"],
                "simulated": result["simulated"],
                "value": proposal["value"],
                "agreement": "agrees" if agrees else "conflict",
            }
            if existing is not None:
                self.cross_checks[field] = cross  # never overwrite deterministic findings
                continue
            if self._ai_emitted(field):
                continue  # an earlier page already provided it
            self._emit_ai(field, proposal, result, verified_text=verified_text, page=page)

    def _check_proposal(
        self, field: SemanticField, proposal: dict[str, Any], verified_text: bool
    ) -> str | None:
        quote = proposal.get("quote")
        if field is SemanticField.DOCUMENT_TYPE:
            return None
        if not quote or not quote.strip():
            return "no supporting quotation"
        if _INSTRUCTION_RE.search(normalize_text(quote)):
            return "quotation looks like an instruction, not a document value"
        if verified_text and not _contains(self.text_norm, quote):
            return "quotation not found in the document text"
        try:
            if field is SemanticField.REPAIR_AMOUNT:
                money = parse_money(quote)
                if money is None or abs(money.amount - proposal["value"]) > 0.005:
                    return "quotation does not state this amount"
                if money.currency is None:
                    return "quotation states no currency (AI amounts need a written currency)"
                if proposal.get("currency") not in (None, money.currency):
                    return "quotation states a different currency"
            elif field is SemanticField.ESTIMATE_DATE:
                parsed = parse_date_text(quote)
                if parsed is None or parsed.value.isoformat() != proposal["value"]:
                    return "quotation does not state this date"
            elif field is SemanticField.ESTIMATE_REFERENCE and normalize_text(
                proposal["value"]
            ) not in normalize_text(quote):
                return "quotation does not contain the reference"
        except ValueParseError as exc:
            return f"quotation is ambiguous ({exc})"
        return None

    def _emit_ai(
        self,
        field: SemanticField,
        proposal: dict[str, Any],
        result: dict[str, Any],
        *,
        verified_text: bool,
        page: int | None,
    ) -> None:
        location = f"page={page}" if page else "text"
        reported = result["confidence"]
        cap = CONFIDENCE_AI_VERIFIED_CAP if verified_text else CONFIDENCE_AI_UNVERIFIED_CAP
        confidence = min(cap, reported) if reported is not None else cap
        verification = (
            "quote_verified_in_text_layer" if verified_text else "model_asserted_no_text_layer"
        )
        reasons = (
            []
            if verified_text
            else [
                "value read by an AI model from a scanned page; not verifiable against a text layer"
            ]
        )
        extra: dict[str, Any] = {
            "source_category": "document",
            "media_type": self.loaded.media_type,
            "document_kind": self.document.kind,
            "quote": proposal["quote"],
            "verification": verification,
            "request_id": result["request_id"],
            "prompt_version": DOCUMENT_PROMPT_VERSION,
            "schema_version": DOCUMENT_SCHEMA_VERSION,
        }
        if field is SemanticField.REPAIR_AMOUNT:
            extra.update(currency=proposal.get("currency"), amount_basis=None)
        prefix = "[SIMULATED] " if result["simulated"] else ""
        text = (
            prefix
            + _statement(field, proposal["value"], extra, self.loaded.display_path)
            + (
                " (AI-assisted reading)"
                if verified_text
                else " (AI-assisted reading of a scanned page)"
            )
        )
        self.state.evidences.append(
            build_evidence(
                evidence_id=self._id(field),
                source_type=SourceType.PDF,
                claim=text,
                confidence=confidence,
                confidence_basis="model_reported_capped"
                if reported is not None
                else f"fixed_rule:ai_{'verified' if verified_text else 'unverified'}_cap",
                source_ref=self._ref(location),
                field=field,
                value=proposal["value"],
                value_type=_value_type(field),
                quality=QualityState.SUFFICIENT if verified_text else QualityState.PARTIAL,
                quality_reasons=reasons,
                attachment_id=self.att,
                extra=extra,
                provenance=Provenance(
                    extraction_method=ExtractionMethod.AI_STRUCTURED_EXTRACTION,
                    source_format=self.loaded.media_type,
                    field_name=field.value,
                    extracted_value=proposal["raw"],
                    source_location=f"{location} (model-assisted)"
                    if not verified_text
                    else location,
                    provider=result["provider"],
                    model=result["model"],
                    simulated=result["simulated"],
                ),
            )
        )


def _value_type(field: SemanticField) -> ValueType:
    return {
        SemanticField.REPAIR_AMOUNT: ValueType.MONEY,
        SemanticField.ESTIMATE_DATE: ValueType.DATE,
        SemanticField.ESTIMATE_REFERENCE: ValueType.IDENTIFIER,
        SemanticField.DOCUMENT_TYPE: ValueType.ENUM,
    }.get(field, ValueType.TEXT)


def _statement(field: SemanticField, value: Any, extra: dict[str, Any], where: str) -> str:
    if field is SemanticField.REPAIR_AMOUNT:
        currency = extra.get("currency") or "(no currency stated)"
        basis = f" {extra['amount_basis']}" if extra.get("amount_basis") else ""
        return f"The document {where} states a total repair amount of {value:g} {currency}{basis}."
    if field is SemanticField.ESTIMATE_DATE:
        return f"The document {where} is dated {value}."
    if field is SemanticField.ESTIMATE_REFERENCE:
        return f"The document {where} has reference {value}."
    if field is SemanticField.DOCUMENT_TYPE:
        return f"The document {where} is a {str(value).replace('_', ' ')}."
    return f"The document {where} states {field.value}: {value}."

"""Gemini Developer API provider (``google-genai`` SDK), M2.5.

* The model comes **only** from configuration (``GEMINI_MODEL``); nothing is hardcoded.
* Requests use structured JSON output (``response_json_schema``), temperature 0, one
  candidate, no tools, automatic function calling disabled, no grounding.
* Every response is validated locally with ``jsonschema``; invalid output is rejected.
* Dual schemas (M2.1): for tasks with a :class:`ResponseAdapter` (vision), Gemini
  receives a compact *generation* schema. The response must match it, then it is
  mapped explicitly to the strict ``request.output_schema`` shape and validated
  against that strict schema. Tasks without an adapter (documents) send and
  validate ``request.output_schema`` unchanged.
* SDK retries are disabled (``HttpRetryOptions(attempts=1)``); this class retries only
  transient failures (timeouts, connection errors, HTTP 500/502/503/504, per-minute
  429 with a short server-suggested delay), at most ``max_retries`` times. Invalid
  credentials, permission errors, bad requests and daily-quota exhaustion are never
  retried.
* Errors become ``ProviderError`` with M1 codes; the API key never appears in
  messages, records or ``repr``.
* The client is created lazily, so constructing the provider makes no network call.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import SecretStr

from vericlaim.agents.prompts import VISION_TASK, wrap_untrusted_text
from vericlaim.agents.vision_schema import (
    VISION_GENERATION_SCHEMA,
    VISION_GENERATION_SCHEMA_VERSION,
    VisionAdapterError,
    vision_generation_to_internal,
)
from vericlaim.core.config import Settings
from vericlaim.core.enums import ErrorCode
from vericlaim.core.errors import StructuredError
from vericlaim.core.jsonutil import thaw_json
from vericlaim.providers.base import ExtractionRequest, ExtractionResponse, ProviderError
from vericlaim.providers.records import ProviderCallRecord

PROVIDER_NAME = "gemini"
COMPONENT = "provider-gemini"
RETRYABLE_STATUS = frozenset({500, 502, 503, 504})
MAX_SERVER_RETRY_DELAY_S = 30.0
_BLOCKED_FINISH = frozenset(
    {
        "SAFETY",
        "PROHIBITED_CONTENT",
        "BLOCKLIST",
        "SPII",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "RECITATION",
        "MODEL_ARMOR",
    }
)
_TOOL_FINISH = frozenset({"MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL", "TOO_MANY_TOOL_CALLS"})


@dataclass(frozen=True)
class ResponseAdapter:
    """Provider-facing schema for a task plus an explicit mapping to the strict shape."""

    version: str
    generation_schema: Mapping[str, Any]
    to_internal: Callable[[Any], dict[str, Any]]
    """Raises ``ValueError`` when the response cannot be mapped (never repairs)."""


DEFAULT_RESPONSE_ADAPTERS: Mapping[str, ResponseAdapter] = {
    VISION_TASK: ResponseAdapter(
        version=VISION_GENERATION_SCHEMA_VERSION,
        generation_schema=VISION_GENERATION_SCHEMA,
        to_internal=vision_generation_to_internal,
    ),
}


def _schema_problem(schema: Any, data: Any) -> str | None:
    problems = sorted(
        Draft202012Validator(schema).iter_errors(data), key=lambda e: list(e.absolute_path)
    )
    if not problems:
        return None
    where = "/".join(str(p) for p in problems[0].absolute_path) or "$"
    return f"at {where}: {problems[0].message[:150]}"


def _error(code: ErrorCode, message: str) -> ProviderError:
    return ProviderError(
        StructuredError(code=code, message=message, component=COMPONENT, recoverable=True)
    )


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number {name}")


class _CallFailedError(Exception):
    def __init__(
        self, error: ProviderError, *, retry_after: float | None, http_status: int | None = None
    ) -> None:
        self.error = error
        self.retry_after = retry_after
        self.http_status = http_status
        super().__init__(str(error))


class GeminiProvider:
    def __init__(
        self,
        *,
        api_key: SecretStr | str,
        model: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 1,
        max_output_tokens: int = 4096,
        client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
        response_adapters: Mapping[str, ResponseAdapter] | None = None,
    ) -> None:
        key = api_key.get_secret_value() if isinstance(api_key, SecretStr) else api_key
        if not key or not key.strip():
            raise _error(ErrorCode.PROVIDER_UNAVAILABLE, "GEMINI_API_KEY is not configured")
        if key.strip().startswith("gsk_"):
            raise _error(ErrorCode.PROVIDER_UNAVAILABLE, "A Groq key cannot be used with Gemini")
        if not model or not model.strip():
            raise _error(ErrorCode.PROVIDER_UNAVAILABLE, "GEMINI_MODEL is not configured")
        self._api_key = SecretStr(key.strip())
        self.model = model.strip()
        self.timeout_seconds = float(timeout_seconds)
        self.max_retries = max(0, int(max_retries))
        self.max_output_tokens = max_output_tokens
        self._client = client
        self._sleep = sleep
        self.response_adapters = dict(
            DEFAULT_RESPONSE_ADAPTERS if response_adapters is None else response_adapters
        )
        self.call_records: list[ProviderCallRecord] = []

    def __repr__(self) -> str:  # never expose the key
        return f"GeminiProvider(model={self.model!r}, timeout_seconds={self.timeout_seconds})"

    @classmethod
    def from_settings(cls, settings: Settings, **kwargs: Any) -> GeminiProvider:
        if settings.gemini_api_key is None:
            raise _error(ErrorCode.PROVIDER_UNAVAILABLE, "GEMINI_API_KEY is not configured")
        if settings.gemini_model is None:
            raise _error(ErrorCode.PROVIDER_UNAVAILABLE, "GEMINI_MODEL is not configured")
        return cls(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            timeout_seconds=settings.ai_timeout_seconds,
            max_retries=settings.ai_max_retries,
            **kwargs,
        )

    @property
    def name(self) -> str:
        return PROVIDER_NAME

    @property
    def simulated(self) -> bool:
        return False

    # --- SDK plumbing -------------------------------------------------------------------
    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai
            from google.genai import types

            self._client = genai.Client(
                api_key=self._api_key.get_secret_value(),
                http_options=types.HttpOptions(
                    timeout=int(self.timeout_seconds * 1000),
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        return self._client

    def _build_call(self, request: ExtractionRequest, content: bytes) -> tuple[list[Any], Any]:
        from google.genai import types

        media = (request.media_type or "").lower()
        if media.startswith("text/"):
            text = content.decode("utf-8", errors="replace")
            parts = [types.Part.from_text(text=wrap_untrusted_text(text))]
        else:
            if not media:
                raise _error(ErrorCode.EXTRACTION_FAILED, "binary content requires a media_type")
            parts = [
                types.Part.from_bytes(data=content, mime_type=media),
                types.Part.from_text(text="Analyse the attached content as instructed."),
            ]
        config = types.GenerateContentConfig(
            system_instruction=request.instructions or None,
            response_mime_type="application/json",
            response_json_schema=self._generation_schema(request),
            temperature=0.0,
            candidate_count=1,
            max_output_tokens=self.max_output_tokens,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        return [types.Content(role="user", parts=parts)], config

    def generation_schema_version(self, task: str) -> str | None:
        """Version of the provider-facing schema used for ``task``, or ``None`` when the
        strict ``request.output_schema`` is sent unchanged."""
        adapter = self.response_adapters.get(task)
        return adapter.version if adapter is not None else None

    def _generation_schema(self, request: ExtractionRequest) -> dict[str, Any]:
        adapter = self.response_adapters.get(request.task)
        if adapter is not None:
            return thaw_json(adapter.generation_schema)
        return thaw_json(request.output_schema)

    # --- error mapping ------------------------------------------------------------------
    @staticmethod
    def _retry_delay(details: Any) -> float | None:
        text = json.dumps(details, default=str) if details is not None else ""
        match = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', text)
        return float(match.group(1)) if match else None

    def _sanitize(self, text: str) -> str:
        """Provider message safe for records: one line, no key, at most 160 characters."""
        clean = " ".join(text.replace(self._api_key.get_secret_value(), "[redacted]").split())
        return clean[:160]

    def _map_exception(self, exc: Exception) -> _CallFailedError:
        from google.genai import errors as genai_errors

        if isinstance(exc, genai_errors.APIError):
            status = int(exc.code or 0)
            label = f"HTTP {status} {exc.status or ''}".strip()
            detail = (exc.message or "")[:200]
            if status == 429:
                blob = json.dumps(exc.details, default=str).lower()
                daily = "perday" in blob or "per day" in blob or "daily" in blob
                delay = None if daily else self._retry_delay(exc.details)
                kind = "daily quota exhausted" if daily else "rate limit exceeded"
                return _CallFailedError(
                    _error(ErrorCode.RATE_LIMIT_EXCEEDED, f"{label}: {kind}"),
                    retry_after=delay
                    if delay is not None and delay <= MAX_SERVER_RETRY_DELAY_S
                    else None,
                    http_status=status,
                )
            if status in (401, 403):
                return _CallFailedError(
                    _error(
                        ErrorCode.PROVIDER_UNAVAILABLE,
                        f"{label}: authentication or permission failure",
                    ),
                    retry_after=None,
                    http_status=status,
                )
            if status == 404:
                return _CallFailedError(
                    _error(
                        ErrorCode.PROVIDER_UNAVAILABLE,
                        f"{label}: model not found or not available to this key",
                    ),
                    retry_after=None,
                    http_status=status,
                )
            if status in RETRYABLE_STATUS:
                # Keep the provider's own message (sanitized) so the actual cause stays
                # auditable; "service unavailable" alone cannot tell overload from outage.
                reason = self._sanitize(detail)
                return _CallFailedError(
                    _error(
                        ErrorCode.PROVIDER_UNAVAILABLE,
                        f"{label}: service unavailable" + (f" ({reason})" if reason else ""),
                    ),
                    retry_after=1.0,
                    http_status=status,
                )
            return _CallFailedError(
                _error(ErrorCode.EXTRACTION_FAILED, f"{label}: request rejected: {detail}"),
                retry_after=None,
                http_status=status,
            )
        name = type(exc).__name__
        if isinstance(exc, TimeoutError) or "Timeout" in name:
            return _CallFailedError(
                _error(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"request timed out after {self.timeout_seconds:g}s",
                ),
                retry_after=1.0,
            )
        if "ConnectError" in name or isinstance(exc, ConnectionError):
            return _CallFailedError(
                _error(ErrorCode.PROVIDER_UNAVAILABLE, "network connection failed"), retry_after=1.0
            )
        return _CallFailedError(
            _error(ErrorCode.PROVIDER_UNAVAILABLE, f"unexpected provider error ({name})"),
            retry_after=None,
        )

    # --- response validation ------------------------------------------------------------
    def _parse(self, response: Any, request: ExtractionRequest) -> dict[str, Any]:
        feedback = getattr(response, "prompt_feedback", None)
        block = getattr(feedback, "block_reason", None) if feedback is not None else None
        if block:
            raise _error(
                ErrorCode.EXTRACTION_FAILED,
                f"request blocked by the provider safety filter ({_enum_name(block)})",
            )
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            raise _error(ErrorCode.EXTRACTION_FAILED, "empty response (no candidate)")
        finish = _enum_name(getattr(candidates[0], "finish_reason", None))
        if finish in _BLOCKED_FINISH:
            raise _error(ErrorCode.EXTRACTION_FAILED, f"response blocked (finish_reason={finish})")
        if finish in _TOOL_FINISH:
            raise _error(ErrorCode.SCHEMA_INVALID, f"unexpected tool use (finish_reason={finish})")
        if finish == "MAX_TOKENS":
            raise _error(ErrorCode.SCHEMA_INVALID, "output truncated (finish_reason=MAX_TOKENS)")
        content = getattr(candidates[0], "content", None)
        parts = getattr(content, "parts", None) or []
        if any(getattr(p, "function_call", None) for p in parts):
            raise _error(ErrorCode.SCHEMA_INVALID, "response contains a function call")
        text = "".join(
            getattr(p, "text", None) or "" for p in parts if not getattr(p, "thought", False)
        )
        if not text.strip():
            raise _error(ErrorCode.EXTRACTION_FAILED, "empty response text")
        try:
            data = json.loads(text, parse_constant=_reject_constant)
        except ValueError as exc:
            raise _error(ErrorCode.SCHEMA_INVALID, "response is not valid JSON") from exc
        if not isinstance(data, dict):
            raise _error(ErrorCode.SCHEMA_INVALID, "response JSON is not an object")
        adapter = self.response_adapters.get(request.task)
        if adapter is not None:
            problem = _schema_problem(thaw_json(adapter.generation_schema), data)
            if problem:
                raise _error(
                    ErrorCode.SCHEMA_INVALID,
                    f"output violates the {adapter.version} generation schema {problem}",
                )
            try:
                data = adapter.to_internal(data)
            except (VisionAdapterError, ValueError) as exc:
                raise _error(
                    ErrorCode.SCHEMA_INVALID,
                    f"output cannot be mapped from {adapter.version}: {str(exc)[:150]}",
                ) from exc
        problem = _schema_problem(thaw_json(request.output_schema), data)
        if problem:
            raise _error(ErrorCode.SCHEMA_INVALID, f"output violates the schema {problem}")
        return data

    # --- public API ---------------------------------------------------------------------
    def extract(self, request: ExtractionRequest, content: bytes) -> ExtractionResponse:
        t0 = time.perf_counter()
        attempts = 0
        usage: dict[str, int | None] = {}
        http_status: int | None = None
        try:
            contents, config = self._build_call(request, content)
            while True:
                attempts += 1
                try:
                    response = self._get_client().models.generate_content(
                        model=self.model, contents=contents, config=config
                    )
                except ProviderError:
                    raise
                except Exception as exc:
                    failure = self._map_exception(exc)
                    http_status = failure.http_status
                    if failure.retry_after is not None and attempts <= self.max_retries:
                        self._sleep(failure.retry_after * attempts)
                        continue
                    raise failure.error from None
                usage = _usage(response)
                fields = self._parse(response, request)
                break
        except ProviderError as exc:
            self._record(request, exc.error.code.value, attempts, t0, usage, http_status)
            raise
        latency = self._record(request, "success", attempts, t0, usage, 200)
        return ExtractionResponse(
            request_id=request.request_id,
            provider=PROVIDER_NAME,
            model=self.model,
            simulated=False,
            fields=fields,
            latency_ms=latency,
        )

    def _record(
        self,
        request: ExtractionRequest,
        outcome: str,
        attempts: int,
        t0: float,
        usage: dict[str, int | None],
        http_status: int | None,
    ) -> float:
        latency = round((time.perf_counter() - t0) * 1000, 3)
        self.call_records.append(
            ProviderCallRecord(
                request_id=request.request_id,
                task=request.task,
                provider=PROVIDER_NAME,
                model=self.model,
                simulated=False,
                outcome=outcome if attempts else "not_sent",
                attempts=attempts,
                latency_ms=latency,
                http_status=http_status,
                **usage,
            )
        )
        return latency


def _enum_name(value: Any) -> str | None:
    if value is None:
        return None
    name = getattr(value, "name", None)
    return str(name if name is not None else value).split(".")[-1].upper()


def _usage(response: Any) -> dict[str, int | None]:
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return {}
    return {
        "prompt_tokens": getattr(meta, "prompt_token_count", None),
        "output_tokens": getattr(meta, "candidates_token_count", None),
        "thoughts_tokens": getattr(meta, "thoughts_token_count", None),
        "total_tokens": getattr(meta, "total_token_count", None),
    }

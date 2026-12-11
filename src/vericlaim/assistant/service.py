"""Translate an explicit request to one bounded command executed by FastAPI."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from importlib.resources import files
from threading import BoundedSemaphore
from typing import Annotated, Literal, get_args

from google import genai
from google.genai import errors as gemini_errors
from google.genai import types
from httpx import HTTPError, HTTPStatusError, post
from pydantic import Field, StringConstraints, ValidationError, model_validator

from vericlaim.core.base import ContractModel, EvidenceId, Identifier
from vericlaim.core.config import Settings, load_settings
from vericlaim.pipeline import views
from vericlaim.pipeline.models import RUN_ID_PATTERN, AnalysisRun, ClaimEntry

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
Reference = Annotated[str, StringConstraints(pattern=RUN_ID_PATTERN)]
Command = Literal[
    "answer",
    "analyze",
    "open",
    "replay",
    "export_decision",
    "export_evidence",
    "what_if_amount",
]
_COMMANDS = list(get_args(Command))
_EVIDENCE_REFERENCE = re.compile(r"\bev-[a-zA-Z0-9_-]+\b")
_CLAIM_REFERENCE = re.compile(r"\bclm-[a-z0-9-]+", re.IGNORECASE)
_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": _COMMANDS},
        "answer": {"type": "string"},
        "insufficient": {"type": "boolean"},
        "answer_scope": {"type": ["string", "null"], "enum": ["general", "dossier", None]},
        "citations": {"type": "array", "items": {"type": "string"}},
        "claim_id": {"type": ["string", "null"]},
        "mode": {"type": ["string", "null"], "enum": ["deterministic", "simulation", None]},
        "amount": {"type": ["number", "null"]},
    },
    "required": [
        "action",
        "answer",
        "insufficient",
        "answer_scope",
        "citations",
        "claim_id",
        "mode",
        "amount",
    ],
}


class AssistantError(ValueError):
    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class Turn(ContractModel):
    role: Literal["user", "assistant"]
    text: Annotated[str, StringConstraints(min_length=1, max_length=1500)]


class AssistantRequest(ContractModel):
    question: Question
    run_id: Reference | None = None
    confirm_synthetic: bool = False
    history: Annotated[tuple[Turn, ...], Field(max_length=6)] = ()


class AssistantPlan(ContractModel):
    action: Command
    answer: Annotated[str, StringConstraints(max_length=1500)] = ""
    insufficient: bool = False
    answer_scope: Literal["general", "dossier"] | None = None
    citations: Annotated[tuple[EvidenceId, ...], Field(max_length=8)] = ()
    claim_id: Identifier | None = None
    mode: Literal["deterministic", "simulation"] | None = None
    amount: Annotated[float, Field(ge=0, le=1_000_000_000, strict=True)] | None = None

    @model_validator(mode="after")
    def check_action_parameters(self) -> AssistantPlan:
        if self.answer_scope is not None and self.action != "answer":
            raise ValueError("answer_scope is allowed only for answer")
        if self.answer_scope == "general" and self.citations:
            raise ValueError("general answers cannot cite dossier evidence")
        if self.claim_id is not None and self.action not in ("analyze", "open"):
            raise ValueError("claim_id is allowed only for open and analyze")
        if self.mode is not None and self.action != "analyze":
            raise ValueError("mode is allowed only for analyze")
        if (self.amount is not None) != (self.action == "what_if_amount"):
            raise ValueError("amount is required and allowed only for what_if_amount")
        return self


def _generate(settings: Settings, model: str, instructions: str, data: str) -> str:
    if settings.gemini_api_key is None or settings.gemini_api_key.get_secret_value().startswith(
        "gsk_"
    ):
        raise ValueError("assistant has no Gemini key")
    with genai.Client(
        api_key=settings.gemini_api_key.get_secret_value(),
        http_options=types.HttpOptions(
            timeout=int(settings.ai_timeout_seconds * 1000),
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    ) as client:
        result = client.models.generate_content(
            model=model,
            contents=data,
            config=types.GenerateContentConfig(
                system_instruction=instructions,
                response_mime_type="application/json",
                response_json_schema=_SCHEMA,
                temperature=0,
                max_output_tokens=2048,
            ),
        )
    return result.text or ""


def _generate_groq(settings: Settings, model: str, instructions: str, data: str) -> str:
    key = settings.groq_api_key
    if key is None or not key.get_secret_value().startswith("gsk_"):
        raise ValueError("assistant has no Groq key")
    options = {"reasoning_effort": "low"} if model.startswith("openai/gpt-oss-") else {}
    context = json.loads(data).get("selected_run")
    references = [item["id"] for item in context["evidence"]] if context else []
    citation_item = {"type": "string", **({"enum": references} if references else {})}
    schema = {
        **_SCHEMA,
        "additionalProperties": False,
        "properties": {
            **_SCHEMA["properties"],
            "answer": {"type": "string", "maxLength": 1500},
            "citations": {
                "type": "array",
                "items": citation_item,
                "maxItems": 8 if references else 0,
            },
        },
    }
    response = post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {key.get_secret_value()}"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": data},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "vericlaim_action",
                    "strict": True,
                    "schema": schema,
                },
            },
            "max_completion_tokens": 2048,
            "temperature": 0,
            **options,
        },
        timeout=settings.ai_timeout_seconds,
        follow_redirects=False,
    )
    response.raise_for_status()
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid model response") from exc
    return content if isinstance(content, str) else ""


def _context(run: AnalysisRun | None) -> tuple[dict | None, set[str]]:
    if run is None or not run.reasoning or not run.reasoning.decision:
        return None, set()

    decision = run.reasoning.decision
    rows = sorted(views.evidence_rows(run), key=lambda row: not row["cited_by_decision"])
    proof = [
        {
            "id": row["evidence_id"],
            "source": row["source_type"],
            "observation": row["claim"][:240],
            "simulated": row["simulated"],
        }
        for row in rows[:36]
    ]
    proof_ids = {item["id"] for item in proof}
    return {
        "claim_id": run.claim_id,
        "mode": run.marker,
        "decision": {
            "coverage": decision.coverage_decision.value,
            "route": decision.route.value,
            "fraud_risk": decision.fraud_risk.value,
            "fraud_score": decision.fraud_score,
            "eligible_amount_eur": decision.eligible_amount_eur,
        },
        "evidence": proof,
        "contributions": [
            {
                "rule_id": item["rule_id"],
                "category": item["category"],
                "weight": item["weight"],
                "evidence_ids": [ref for ref in item["evidence_ids"] if ref in proof_ids],
            }
            for item in (views.fraud_view(run) or {}).get("contributions", [])[:12]
        ],
        "missing": [item.description[:140] for item in run.missing_evidence[:8]],
    }, proof_ids


class Assistant:
    def __init__(
        self,
        settings_loader: Callable[[], Settings] = load_settings,
        generate: Callable[[Settings, str, str, str], str] | None = None,
    ) -> None:
        self._settings = settings_loader
        self._generate = generate
        self._slot = BoundedSemaphore(1)

    @staticmethod
    def _active_model(settings: Settings) -> str | None:
        if not settings.vericlaim_assistant_enabled:
            return None
        if settings.vericlaim_assistant_provider == "groq":
            key = settings.groq_api_key
            if key is None or not key.get_secret_value().startswith("gsk_"):
                return None
            return settings.vericlaim_assistant_model or "openai/gpt-oss-120b"
        key = settings.gemini_api_key
        if key is None or key.get_secret_value().startswith("gsk_"):
            return None
        return settings.vericlaim_assistant_model or settings.gemini_model

    def status(self) -> dict[str, str | bool | None]:
        settings = self._settings()
        model = self._active_model(settings)
        return {
            "configured": bool(model),
            "model": model,
            "provider": settings.vericlaim_assistant_provider,
        }

    def plan(
        self,
        request: AssistantRequest,
        run: AnalysisRun | None,
        claims: tuple[ClaimEntry, ...],
    ) -> AssistantPlan:
        if not request.confirm_synthetic:
            raise AssistantError(
                "Confirmez l'envoi de données synthétiques au fournisseur du chat.", 400
            )
        if run is not None and (run.input_origin != "catalogue" or not run.published):
            raise AssistantError("Sélectionnez une décision validée du catalogue synthétique.", 409)
        settings = self._settings()
        model = self._active_model(settings)
        if not model:
            raise AssistantError("Configurez la clé du fournisseur du chat côté API.", 503)
        context, references = _context(run)
        data = json.dumps(
            {
                "question": request.question,
                "history": [item.model_dump(mode="json") for item in request.history],
                "catalogue": [
                    {"claim_id": item.claim_id, "incident_type": item.incident_type}
                    for item in claims
                ],
                "selected_run": context,
            },
            ensure_ascii=False,
        )
        directory = files("vericlaim.assistant")
        prompt = "\n\n".join(
            directory.joinpath(name).read_text(encoding="utf-8")
            for name in (
                "SYSTEM_PROMPT.md",
                "SKILLS.md",
            )
        )
        if not self._slot.acquire(blocking=False):
            raise AssistantError("Une requête assistant est déjà en cours.", 429)
        try:
            adapter = self._generate or (
                _generate_groq if settings.vericlaim_assistant_provider == "groq" else _generate
            )
            result = AssistantPlan.model_validate_json(adapter(settings, model, prompt, data))
        except ValidationError as exc:
            raise AssistantError("Le modèle a renvoyé une réponse non conforme.", 502) from exc
        except (gemini_errors.APIError, HTTPStatusError) as exc:
            upstream = exc.response.status_code if isinstance(exc, HTTPStatusError) else exc.code
            if upstream == 429:
                raise AssistantError(
                    "Quota du fournisseur temporairement indisponible.", 429
                ) from exc
            if upstream in (401, 403):
                raise AssistantError("La clé est refusée par le fournisseur du chat.", 503) from exc
            if upstream in (400, 404, 422):
                raise AssistantError(
                    "Le fournisseur a refusé le modèle ou sa configuration.", 503
                ) from exc
            raise AssistantError(
                "Le fournisseur du chat est temporairement indisponible.", 503
            ) from exc
        except (HTTPError, OSError, ValueError) as exc:
            raise AssistantError(
                "Le fournisseur du chat est temporairement indisponible.", 503
            ) from exc
        finally:
            self._slot.release()
        if result.action == "answer":
            cited = set(result.citations)
            inline = set(_EVIDENCE_REFERENCE.findall(result.answer))
            if not result.answer or not cited <= references or not inline <= cited:
                raise AssistantError("La réponse cite des preuves non vérifiables.", 502)
            if run is None and result.answer_scope != "general":
                raise AssistantError(
                    "Sélectionnez ou analysez d'abord un dossier du catalogue.", 422
                )
            if result.answer_scope == "general" and _CLAIM_REFERENCE.search(result.answer):
                raise AssistantError(
                    "Une réponse générale ne peut pas porter sur un dossier précis.", 502
                )
            if (
                run is not None
                and result.answer_scope != "general"
                and not result.insufficient
                and not cited
            ):
                raise AssistantError("La réponse ne cite aucune preuve du dossier.", 502)
        return result

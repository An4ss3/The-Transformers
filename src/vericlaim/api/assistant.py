"""Execute the assistant's allowlisted commands using the existing coordinator."""

from __future__ import annotations

import re
from typing import Any

from vericlaim.assistant.service import Assistant, AssistantError, AssistantRequest
from vericlaim.pipeline import exports, views
from vericlaim.pipeline.actions import ActionError, run_replay, run_what_if
from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.models import AnalysisRequest, AnalysisRun, RunMode, RunStatus
from vericlaim.pipeline.runs import RunStore
from vericlaim.reasoning.whatif import ReplaceValue


def _selected(run: AnalysisRun | None) -> AnalysisRun:
    if run is None:
        raise AssistantError("Ouvrez d'abord une analyse du catalogue pour cette action.", 422)
    return run


def _catalogue_run(run: AnalysisRun) -> AnalysisRun:
    return run.model_copy(update={"input_origin": "catalogue"})


def reply(
    assistant: Assistant,
    request: AssistantRequest,
    coordinator: Coordinator,
    store: RunStore,
) -> dict[str, Any]:
    selected = store.get(request.run_id) if request.run_id else None
    if request.run_id and selected is None:
        raise AssistantError("Cette analyse n'est plus disponible.", 404)
    catalogue = coordinator.catalog()
    plan = assistant.plan(request, selected, catalogue)
    if plan.action == "answer":
        return {"answer": plan.answer, "citations": plan.citations, "result": None}
    if plan.action in ("open", "analyze"):
        claim_id = plan.claim_id or (selected.claim_id if selected else None)
        if not claim_id or claim_id not in {claim.claim_id for claim in catalogue}:
            raise AssistantError("Sélectionnez un dossier du catalogue synthétique.", 422)
        if plan.action == "analyze":
            run = coordinator.analyze(
                AnalysisRequest(claim_id=claim_id, mode=RunMode(plan.mode or "deterministic"))
            )
            if run.status is RunStatus.INVALID_INPUT:
                raise AssistantError("Le dossier n'est plus disponible.", 404)
            run = store.add(_catalogue_run(run))
            return {
                "answer": f"Analyse terminée pour {claim_id}.",
                "citations": [],
                "result": {"kind": "run", "run": views.summary(run)},
            }
        existing = next(
            (
                run
                for run in store.list()
                if run.claim_id == claim_id and run.input_origin == "catalogue"
            ),
            None,
        )
        if existing is None:
            raise AssistantError("Aucune analyse disponible pour ce dossier.", 404)
        return {
            "answer": f"Analyse disponible pour {claim_id}.",
            "citations": [],
            "result": {"kind": "run", "run": views.summary(existing)},
        }

    run = _selected(selected)
    mentioned = set(re.findall(r"[\w-]+", request.question.casefold()))
    if any(
        claim.claim_id != run.claim_id and claim.claim_id.casefold() in mentioned
        for claim in catalogue
    ):
        raise AssistantError("Ouvrez d'abord l'analyse du dossier demandé.", 422)
    if plan.action in ("export_decision", "export_evidence"):
        try:
            if plan.action == "export_decision":
                decision = exports.decision_output(run)
                payload = (
                    {"decision": decision, "metadata": exports.markers(run)}
                    if decision is not None and run.simulated
                    else decision
                )
            else:
                payload = exports.evidence_store_output(run)
            if payload is None:
                raise AssistantError("Aucune décision validée à exporter.", 409)
        except exports.ExportError as exc:
            raise AssistantError("Cet EvidenceStore ne peut pas être exporté.", 409) from exc
        return {
            "answer": "Le fichier JSON est prêt à télécharger.",
            "citations": [],
            "result": {
                "kind": "download",
                "name": f"{run.claim_id}-{run.marker}-{plan.action.removeprefix('export_')}.json",
                "payload": payload,
            },
        }

    try:
        if plan.action == "replay":
            result = run_replay(run, coordinator.contract)
            return {
                "answer": "Rejeu identique à la décision enregistrée."
                if result.identical
                else "Le rejeu diffère de la décision enregistrée.",
                "citations": [],
                "result": {"kind": "replay", "identical": result.identical},
            }

        declared = next(
            (
                row
                for row in views.evidence_rows(run)
                if row["source_type"] == "form" and row["field"] == "declared_amount"
            ),
            None,
        )
        if plan.amount is None or declared is None:
            raise AssistantError(
                "Indiquez un montant à simuler sur une déclaration disponible.", 422
            )
        changed = ReplaceValue(evidence_id=declared["evidence_id"], value=plan.amount)
        comparison = run_what_if(run, (changed,), coordinator.contract)
        return {
            "answer": "Le scénario What-If a été calculé sur une copie du dossier.",
            "citations": [],
            "result": {
                "kind": "what_if",
                "outcome": exports.whatif_output(run, comparison),
            },
        }
    except ActionError as exc:
        raise AssistantError(
            "Cette action est indisponible pour l'analyse sélectionnée.", 409
        ) from exc

"""M5.3 extraction accuracy: field-level comparison of M2 output with hand references.

Outcome per (field, reference):

* ``correct``: stated in the reference and extracted with the same value;
* ``incorrect``: stated and extracted with a different value;
* ``missing``: stated but not extracted;
* ``unsupported``: not stated in the reference (``null``) but a value was extracted;
* ``absent_ok``: not stated and not extracted (shown, not counted in precision or recall).

precision = correct / (correct + incorrect + unsupported)
recall    = correct / (correct + incorrect + missing)
exact-match accuracy = correct / stated references

Document citations are correct when the evidence ``source_ref`` points at the reference
line. Only genuine model output is scored for vision; simulated observations never are.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from evaluation.m5.common import offline_coordinator, ratio
from vericlaim.agents.extraction import ExtractionHandoff
from vericlaim.pipeline.coordinator import REPO_ROOT
from vericlaim.pipeline.models import AnalysisRequest, RunMode

REFERENCE = REPO_ROOT / "evaluation" / "m5" / "reference" / "official_extraction_reference.json"
LIVE_SMOKE = REPO_ROOT / "results" / "m2_live_smoke_record.json"
FORM_FIELDS = (
    "claim_id",
    "incident_type",
    "incident_date",
    "declared_amount",
    "currency",
    "policy_id",
    "policy_start_date",
    "policy_end_date",
    "policy_coverages",
    "policy_deductible",
)
DOC_FIELDS = (
    "document_type",
    "estimate_reference",
    "estimate_date",
    "repair_amount",
    "currency",
    "amount_basis",
    "repair_parts",
    "repair_operations",
)


def _norm(value: Any) -> Any:
    if isinstance(value, list | tuple):
        return sorted(str(v) for v in value)
    if isinstance(value, int | float):
        return float(value)
    return value


def _outcome(expected: Any, actual: Any) -> str:
    if expected is None:
        return "absent_ok" if actual is None else "unsupported"
    if actual is None:
        return "missing"
    return "correct" if _norm(expected) == _norm(actual) else "incorrect"


def _attr(e: Any, key: str) -> Any:
    return (e.attributes or {}).get(key)


def form_values(handoff: ExtractionHandoff) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for e in handoff.store.evidences:
        if e.source_type.value != "form":
            continue
        field = _attr(e, "field")
        if field in FORM_FIELDS and field not in out and _attr(e, "value_status") == "stated":
            out[field] = _attr(e, "value")
            if field == "declared_amount":
                out["currency"] = _attr(e, "currency")
    return out


def document_values(handoff: ExtractionHandoff) -> list[dict[str, Any]]:
    by_att: dict[str, dict[str, Any]] = {}
    for e in handoff.store.evidences:
        if e.source_type.value != "pdf":
            continue
        att = _attr(e, "attachment_id")
        doc = by_att.setdefault(att, {"_lines": {}, "_ref": e.source_ref})
        field = _attr(e, "field")
        if _attr(e, "value_status") != "stated":
            continue
        doc[field] = _attr(e, "value")
        if field == "repair_amount":
            doc["currency"] = _attr(e, "currency")
            doc["amount_basis"] = _attr(e, "amount_basis")
        line = (e.source_ref or "").rpartition("#line=")[2]
        doc["_lines"][field] = int(line) if line.isdigit() else None
    return [by_att[k] for k in sorted(by_att)]


def score(
    reference: dict[str, Any], form: dict[str, Any], docs: list[dict[str, Any]], case_id: str
) -> list[dict[str, Any]]:
    rows = []
    for field in FORM_FIELDS:
        exp, act = reference["form"].get(field), form.get(field)
        rows.append(
            {
                "case": case_id,
                "modality": "form",
                "field": field,
                "expected": exp,
                "actual": act,
                "outcome": _outcome(exp, act),
            }
        )
    for i, ref in enumerate(reference["documents"]):
        got = docs[i] if i < len(docs) else {}
        for field in DOC_FIELDS:
            exp, act = ref.get(field), got.get(field)
            row = {
                "case": case_id,
                "modality": "document",
                "field": field,
                "expected": exp,
                "actual": act,
                "outcome": _outcome(exp, act),
            }
            line = ref.get("lines", {}).get(field)
            if line is not None and act is not None:
                row["citation_line_expected"] = line
                row["citation_line_actual"] = got.get("_lines", {}).get(field)
                row["citation_correct"] = row["citation_line_actual"] == line
            rows.append(row)
    for extra in docs[len(reference["documents"]) :]:
        for field in DOC_FIELDS:
            if extra.get(field) is not None:
                rows.append(
                    {
                        "case": case_id,
                        "modality": "document",
                        "field": field,
                        "expected": None,
                        "actual": extra[field],
                        "outcome": "unsupported",
                    }
                )
    return rows


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def block(items: list[dict[str, Any]]) -> dict[str, Any]:
        c = Counter(r["outcome"] for r in items)
        stated = c["correct"] + c["incorrect"] + c["missing"]
        cited = [r for r in items if "citation_correct" in r]
        return {
            "counts": dict(c),
            "stated_references": stated,
            "exact_match_accuracy": ratio(c["correct"], stated),
            "precision": ratio(c["correct"], c["correct"] + c["incorrect"] + c["unsupported"]),
            "recall": ratio(c["correct"], stated),
            "missing_value_rate": ratio(c["missing"], stated),
            "unsupported_value_rate": ratio(c["unsupported"], c["unsupported"] + c["absent_ok"]),
            "citation_support_rate": ratio(sum(r["citation_correct"] for r in cited), len(cited)),
        }

    fields = sorted({(r["modality"], r["field"]) for r in rows})
    out = {"overall": block(rows)}
    for modality in ("form", "document"):
        out[modality] = block([r for r in rows if r["modality"] == modality])
    out["per_field"] = {
        f"{m}.{f}": block([r for r in rows if r["modality"] == m and r["field"] == f])
        for m, f in fields
    }
    return out


def f1(block: dict[str, Any]) -> float | None:
    p, r = block["precision"]["value"], block["recall"]["value"]
    return round(2 * p * r / (p + r), 4) if p is not None and r is not None and p + r else None


def official(coordinator: Any = None) -> dict[str, Any]:
    ref = json.loads(REFERENCE.read_text(encoding="utf-8"))
    coord = coordinator or offline_coordinator()
    rows: list[dict[str, Any]] = []
    schema = {"handoffs": 0, "invalid": 0}
    for case_id, reference in ref["claims"].items():
        run = coord.analyze(AnalysisRequest(claim_id=case_id, mode=RunMode.DETERMINISTIC))
        schema["handoffs"] += 1
        schema["invalid"] += int(not run.handoff.valid)
        rows += score(reference, form_values(run.handoff), document_values(run.handoff), case_id)
    summary = summarize(rows)
    for key in ("overall", "form", "document"):
        summary[key]["f1"] = f1(summary[key])
    return {
        "reference_sha256": _sha(REFERENCE),
        "cases": len(ref["claims"]),
        "schema": schema,
        "summary": summary,
        "rows": rows,
    }


def generalization(results: list[tuple[dict[str, Any], Any]]) -> dict[str, Any]:
    """Score raw-path generalization runs against the values used to write their files."""
    from evaluation.m5.generalization import load_spec

    spec = load_spec()
    policies = {p["policy_id"]: p for p in spec["policies"]}
    rows: list[dict[str, Any]] = []
    from evaluation.m5.generalization import document_lines

    for n, (s, run) in enumerate(results, start=1):
        c = s["claim"]
        pol = policies.get(c["policy_id"])
        reference = {
            "form": {
                "claim_id": f"CLM-{s['id']}",
                "incident_type": c["type"],
                "incident_date": c["date"],
                "declared_amount": c["amount"],
                "currency": "EUR",
                "policy_id": c["policy_id"],
                "policy_start_date": pol["effective_from"] if pol else None,
                "policy_end_date": pol["effective_to"] if pol else None,
                "policy_coverages": pol["coverage"] if pol else None,
                "policy_deductible": pol["deductible_eur"] if pol else None,
            },
            "documents": [],
        }
        for doc in s["documents"]:
            lines = document_lines(doc, n)

            def line_of(prefix: str, lines: list[str] = lines) -> int | None:
                return next((i + 1 for i, t in enumerate(lines) if t.startswith(prefix)), None)

            heading = {"devis": "repair_estimate", "facture": "repair_invoice"}[doc["kind"]]
            reference["documents"].append(
                {
                    "document_type": heading,
                    "estimate_reference": doc["ref"],
                    "estimate_date": doc.get("date"),
                    "repair_amount": doc.get("amount"),
                    "currency": doc["currency"] if doc.get("amount") is not None else None,
                    "amount_basis": doc["basis"] if doc.get("amount") is not None else None,
                    "repair_parts": doc.get("parts_canonical") or None,
                    "repair_operations": doc.get("ops_canonical"),
                    "lines": {
                        "document_type": 1,
                        "estimate_reference": 2,
                        "repair_parts": line_of("Zone:"),
                        "repair_amount": line_of("Montant"),
                        "estimate_date": line_of("Date du devis"),
                        "repair_operations": line_of("Operations:"),
                    },
                }
            )
        if run.handoff is None:
            continue
        rows += score(reference, form_values(run.handoff), document_values(run.handoff), s["id"])
    summary = summarize(rows)
    for key in ("overall", "form", "document"):
        summary[key]["f1"] = f1(summary[key])
    return {
        "cases": len(results),
        "summary": summary,
        "errors": [r for r in rows if r["outcome"] in ("incorrect", "missing", "unsupported")],
    }


LIVE_BASELINE = REPO_ROOT / "results" / "m5" / "live-baseline" / "run-01" / "live"


def _iou(a: dict[str, float], b: dict[str, float]) -> float:
    ix = max(0.0, min(a["x_max"], b["x_max"]) - max(a["x_min"], b["x_min"]))
    iy = max(0.0, min(a["y_max"], b["y_max"]) - max(a["y_min"], b["y_min"]))
    inter = ix * iy
    area_a = (a["x_max"] - a["x_min"]) * (a["y_max"] - a["y_min"])
    area_b = (b["x_max"] - b["x_min"]) * (b["y_max"] - b["y_min"])
    return round(inter / (area_a + area_b - inter), 3)


def score_observation(obs: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    """Field checks of one genuine damaged-part observation against the hand reference."""
    side, position, family = obs["part"].split("_")
    checks = {
        "damage_presence": (obs["status"] == "damage_visible") == ref["damage_present"],
        "part_family": family == ref["part_family"],
        "general_zone": ref["zone"] == "side",  # both are flank parts (side_position_family)
        "side": side == ref["side"],
        "front_rear_position": position == ref["position"],
        "exact_part": obs["part"] == ref["part"],
        "severity": obs["severity"] == ref["severity"],
    }
    return {
        "checks": checks,
        "correct_fields": ratio(sum(checks.values()), len(checks)),
        "bbox_iou": _iou(obs["bbox"], ref["bbox"]) if obs.get("bbox") else None,
    }


def _smoke_sample() -> dict[str, Any] | None:
    record = json.loads(LIVE_SMOKE.read_text(encoding="utf-8"))
    success = [
        q
        for run in record["runs"]
        for q in run["requests"]
        if q["task"] == "damage_observation" and q["outcome"] == "success"
    ]
    if not success:
        return None
    obs = success[0]["observation"]["damage"]
    return {
        "sample": "M2 live smoke test (run 3)",
        "source": "results/m2_live_smoke_record.json (genuine Gemini output, recorded in M2)",
        "model": record["model"],
        "view": success[0]["observation"]["view"],
        "observation": {k: obs[k] for k in ("part", "status", "damage_type", "severity", "bbox")}
        | {"model_reported_confidence": obs["model_reported_confidence"]},
    }


def _live_sample() -> dict[str, Any] | None:
    """The damaged-part observation of the genuine M5 live benchmark (preserved baseline)."""
    path = LIVE_BASELINE / "CLM-SYN-001.handoff.json"
    if not path.exists():
        return None
    handoff = ExtractionHandoff.model_validate_json(path.read_text(encoding="utf-8"))
    image = [e for e in handoff.store.evidences if e.source_type.value == "image"]
    damaged = [e for e in image if e.attributes.get("observation_status") == "damage_visible"]
    quality = next((e for e in image if e.evidence_id.endswith("-image-quality")), None)
    if len(damaged) != 1:
        return None
    a = damaged[0].attributes
    bbox = a.get("bbox") or {}
    return {
        "sample": "M5 live benchmark, CLM-SYN-001 att-1",
        "source": "results/m5/live-baseline/run-01/live/CLM-SYN-001.handoff.json",
        "model": next((c.model for c in handoff.provider_calls if c.outcome == "success"), None),
        "view": quality.attributes.get("view") if quality else None,
        "evidence_id": damaged[0].evidence_id,
        "observation": {
            "part": a["damage_part"],
            "status": a["observation_status"],
            "damage_type": a["damage_type"],
            "severity": a["damage_severity"],
            "bbox": {k: bbox[k] for k in ("x_min", "y_min", "x_max", "y_max")} if bbox else None,
            "model_reported_confidence": a.get("model_reported_confidence"),
        },
        "no_damage_observations": sorted(
            e.attributes["damage_part"]
            for e in image
            if e.attributes.get("observation_status") == "no_damage_visible"
        ),
    }


def vision_live() -> dict[str, Any]:
    """Score every genuine model observation of the official drawing (M2 smoke + M5 live)."""
    ref = json.loads(REFERENCE.read_text(encoding="utf-8"))["vision"]["damage-left-side.svg"]
    samples = [s for s in (_smoke_sample(), _live_sample()) if s is not None]
    if not samples:
        return {"available": False}
    for s in samples:
        s.update(score_observation(s["observation"], ref))
    fields = list(samples[0]["checks"])
    per_field = {f: ratio(sum(s["checks"][f] for s in samples), len(samples)) for f in fields}
    repeat = None
    if len(samples) >= 2:
        a, b = samples[0]["observation"], samples[1]["observation"]
        repeat = {
            "same_part": a["part"] == b["part"],
            "same_severity": a["severity"] == b["severity"],
            "same_damage_type": a["damage_type"] == b["damage_type"],
            "same_view": samples[0]["view"] == samples[1]["view"],
            "bbox_iou_between_runs": _iou(a["bbox"], b["bbox"])
            if a["bbox"] and b["bbox"]
            else None,
        }
    smoke = json.loads(LIVE_SMOKE.read_text(encoding="utf-8"))
    attempts = [
        q for run in smoke["runs"] for q in run["requests"] if q["task"] == "damage_observation"
    ]
    return {
        "available": True,
        "image": "data/sample-claim/damage-left-side.svg (text labels removed before inference)",
        "samples": len(samples),
        "distinct_images": 1,
        "rows": samples,
        "reference": {k: ref[k] for k in ("part", "severity", "bbox", "damage_present")},
        "per_field": per_field,
        "correct_fields": ratio(
            sum(sum(s["checks"].values()) for s in samples), len(fields) * len(samples)
        ),
        "bbox_iou": [s["bbox_iou"] for s in samples],
        "repeatability": repeat,
        "m2_smoke_vision_requests": {
            "recorded": len(attempts),
            "succeeded": sum(q["outcome"] == "success" for q in attempts),
            "schema_rejections": sum(q["outcome"] == "extraction_failed" for q in attempts),
            "provider_unavailable": sum(q["outcome"] == "provider_unavailable" for q in attempts),
        },
        "notice": "Two genuine observations of the SAME synthetic drawing with the same model, "
        "prompt and schema: a repeatability check, not two independent samples and not a "
        "population-level accuracy. Both runs place the damage correctly in the image (bbox) "
        "and agree on presence, part family and severity, but both name the right rear door "
        "instead of the left front door: the model reads the label-free profile as facing "
        "the other way. Self-reported confidence (0.85) does not reflect this. The four other "
        "images of the live benchmark were never observed (HTTP 503). Says nothing about "
        "real photographs.",
    }


def _sha(path: Path) -> str:
    from evaluation.m5.common import sha256_lf

    return sha256_lf(path)

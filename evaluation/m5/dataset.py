"""Load the frozen synthetic specifications and materialize raw claim files."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

DATASET = Path(__file__).with_name("cases.json")


def load_cases() -> tuple[list[dict[str, Any]], str]:
    raw = DATASET.read_bytes().replace(b"\r\n", b"\n")
    digest = hashlib.sha256(raw).hexdigest()
    if digest != DATASET.with_suffix(".sha256").read_text(encoding="utf-8").strip():
        raise ValueError("M5 case specifications differ from the frozen SHA-256")
    cases = json.loads(raw)
    ids = {case["id"] for case in cases}
    if not cases or len(ids) != len(cases):
        raise ValueError("M5 case specifications must be nonempty with unique claim IDs")
    return cases, digest


def write_case(case: dict[str, Any], folder: Path) -> Path:
    folder.mkdir()
    declaration = case["declaration"]
    claim = {
        "claim_id": case["id"],
        "policy_id": "POL-SYN-AUTO-001",
        "incident": {
            "date": declaration["date"],
            "type": "collision",
            "description": "Lateral collision with damage to the left front fender and door.",
        },
        "estimated_amount_eur": declaration["amount"],
        "attachments": ["estimate.txt"],
        "reported_by": "policyholder",
    }
    if estimate := case["estimate"]:
        (folder / "estimate.txt").write_text(
            "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\n"
            f"Reference: DEV-{case['id'].removeprefix('CLM-M5-')}\n"
            "Zone: aile avant gauche et portiere avant gauche\n"
            f"Montant total TTC: {estimate['amount']} {estimate['currency']}\n"
            f"Date du devis: {estimate['date']}\n",
            encoding="utf-8",
        )
    target = folder / "claim.json"
    target.write_text(json.dumps([claim]) + "\n", encoding="utf-8")
    return target

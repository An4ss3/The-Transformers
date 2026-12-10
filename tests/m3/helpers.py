"""M3 test helpers (reuse the developer-authored scenario builder)."""

from __future__ import annotations

from functools import cache

from evaluation.m3.scenarios import Builder, add_document, base_collision

from vericlaim.agents.extraction import ExtractionHandoff
from vericlaim.reasoning.config import DEFAULT_CONFIG, ReasoningConfig
from vericlaim.reasoning.service import ReasoningResult, reason_claim
from vericlaim.retrieval.contract import Contract, load_contract

__all__ = ["Builder", "add_document", "base_collision", "contract", "official", "reason"]


@cache
def contract() -> Contract:
    return load_contract()


@cache
def _official() -> dict[str, ExtractionHandoff]:
    from evaluation.m3.runner import official_handoffs

    return official_handoffs()


def official(claim_id: str) -> ExtractionHandoff:
    return _official()[claim_id]


def reason(source, config: ReasoningConfig = DEFAULT_CONFIG, **kw) -> ReasoningResult:
    return reason_claim(source, config=config, contract=contract(), **kw)

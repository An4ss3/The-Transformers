"""Contract clauses represented as Evidence entries.

The official decision example cites clause IDs (``C-01``) next to evidence IDs,
but the official schema only accepts evidence IDs matching ``^ev-[a-z0-9-]+$``.
VeriClaim resolves this without changing any AXA file:

* each clause becomes an evidence entry ``ev-contract-<clause id lowercased>``
  (``C-01`` -> ``ev-contract-c-01``) with ``source_type="contract"``;
* the original identifier is preserved verbatim in ``attributes.clause_id``;
* decisions cite evidence IDs only; :func:`cited_clause_ids` derives the clause
  list for evaluation against ``expected-results.json`` ``required_citations``.

Reverse mapping always reads ``attributes.clause_id``; the evidence ID is never
parsed back, so the lowercase transformation cannot lose information.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from vericlaim.core.base import EVIDENCE_ID_PATTERN
from vericlaim.core.enums import ExtractionMethod, SourceType
from vericlaim.core.evidence import CLAUSE_ID_KEY, PROVENANCE_KEY, Evidence, Provenance

CLAUSE_ID_PATTERN = r"^[A-Z]{1,4}-[0-9]{1,3}$"
CONTRACT_EVIDENCE_PREFIX = "ev-contract-"
_CLAUSE_RE = re.compile(CLAUSE_ID_PATTERN)
_EVIDENCE_RE = re.compile(EVIDENCE_ID_PATTERN)


def clause_evidence_id(clause_id: str) -> str:
    """Map an official clause ID to its evidence ID (``C-01`` -> ``ev-contract-c-01``)."""
    if not _CLAUSE_RE.match(clause_id):
        raise ValueError(f"unsupported clause identifier: {clause_id!r}")
    evidence_id = CONTRACT_EVIDENCE_PREFIX + clause_id.lower()
    if not _EVIDENCE_RE.match(evidence_id):  # defensive; guaranteed by the pattern above
        raise ValueError(f"clause {clause_id!r} does not map to a valid evidence ID")
    return evidence_id


def build_clause_evidence(
    clause_id: str,
    *,
    text: str,
    source_ref: str,
    title: str | None = None,
    confidence: float = 1.0,
) -> Evidence:
    """Build the evidence entry for a clause parsed from a contract document.

    ``confidence`` reflects certainty that the clause text was read correctly,
    not that the clause applies to the claim (applicability is decided in M3).
    """
    attributes: dict[str, object] = {
        CLAUSE_ID_KEY: clause_id,
        "clause_text": text,
        PROVENANCE_KEY: Provenance(
            extraction_method=ExtractionMethod.CONTRACT_PARSER,
            source_format="contract_markdown",
            source_location=source_ref,
        ).model_dump(mode="json", exclude_none=True),
    }
    if title is not None:
        attributes["clause_title"] = title
    return Evidence(
        evidence_id=clause_evidence_id(clause_id),
        source_type=SourceType.CONTRACT,
        claim=f"Contract clause {clause_id}" + (f" ({title})" if title else "") + f": {text}",
        confidence=confidence,
        source_ref=source_ref,
        attributes=attributes,
    )


def clause_index(evidences: Iterable[Evidence]) -> Mapping[str, str]:
    """Map ``clause_id -> evidence_id`` for contract evidence that records a clause."""
    index: dict[str, str] = {}
    for evidence in evidences:
        clause_id = evidence.clause_id
        if clause_id is None:
            continue
        if clause_id in index and index[clause_id] != evidence.evidence_id:
            raise ValueError(f"clause {clause_id} is recorded by more than one evidence entry")
        index[clause_id] = evidence.evidence_id
    return index


def cited_clause_ids(citations: Iterable[str], evidences: Iterable[Evidence]) -> tuple[str, ...]:
    """Derived clause IDs for evaluation compatibility, sorted and de-duplicated.

    Citations that are not contract evidence are ignored; unknown citations are
    not this function's concern (TrustGate L2 rejects them).
    """
    by_id = {e.evidence_id: e for e in evidences}
    clauses = {
        by_id[c].clause_id for c in citations if c in by_id and by_id[c].clause_id is not None
    }
    return tuple(sorted(c for c in clauses if c is not None))

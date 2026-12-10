"""Official contract ingestion (M3.2.1) and clause retrieval (M3.2.2).

Clauses are parsed from the Markdown contract exactly as written (``## Clause
C-01 - Title`` followed by its paragraph). Text is never rewritten. Each clause
becomes M1 contract evidence through :func:`build_clause_evidence`, so its ID
is ``ev-contract-c-01`` and ``attributes.clause_id`` is ``C-01``.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from vericlaim.core.evidence import Evidence
from vericlaim.evidence.clauses import build_clause_evidence
from vericlaim.retrieval.bm25 import BM25, Ranked

CONTRACT_RELATIVE_PATH = (
    Path("data") / "synthetic-dataset" / "contracts" / "auto-policy-synthetic.md"
)
_HEADING = re.compile(r"^##\s+Clause\s+([A-Z]{1,4}-\d{1,3})\s*[-\u2013\u2014:]\s*(.+?)\s*$")


def repository_root() -> Path:
    # src/vericlaim/retrieval/contract.py -> parents[3] is the repository root.
    return Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class ContractClause:
    clause_id: str
    title: str
    text: str
    line: int


@dataclass(frozen=True)
class Contract:
    source_ref: str
    sha256: str
    """SHA-256 of the LF-normalized contract file (decision replay input)."""
    clauses: tuple[ContractClause, ...]

    def evidence(self) -> tuple[Evidence, ...]:
        return tuple(
            build_clause_evidence(
                c.clause_id,
                text=c.text,
                title=c.title,
                source_ref=f"{self.source_ref}#clause={c.clause_id}&line={c.line}",
            )
            for c in self.clauses
        )

    def index(self) -> BM25:
        return BM25({c.clause_id: f"{c.title}. {c.title}. {c.text}" for c in self.clauses})


def parse_contract(text: str, *, source_ref: str) -> Contract:
    lines = text.replace("\r\n", "\n").split("\n")
    clauses: list[ContractClause] = []
    current: tuple[str, str, int] | None = None
    body: list[str] = []

    def close() -> None:
        if current is not None:
            content = " ".join(b.strip() for b in body if b.strip())
            if not content:
                raise ValueError(f"clause {current[0]} has no text")
            clauses.append(ContractClause(current[0], current[1], content, current[2]))

    for number, line in enumerate(lines, start=1):
        match = _HEADING.match(line)
        if match:
            close()
            current, body = (match.group(1), match.group(2), number), []
        elif line.startswith("#"):
            close()
            current, body = None, []
        elif current is not None:
            body.append(line)
    close()
    ids = [c.clause_id for c in clauses]
    if not clauses or len(ids) != len(set(ids)):
        raise ValueError("contract has no clauses or duplicate clause IDs")
    digest = hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()
    return Contract(source_ref=source_ref, sha256=digest, clauses=tuple(clauses))


def load_contract(path: Path | None = None) -> Contract:
    path = path or repository_root() / CONTRACT_RELATIVE_PATH
    root = repository_root()
    try:
        ref = path.resolve().relative_to(root).as_posix()
    except ValueError:
        ref = path.name
    return parse_contract(path.read_text(encoding="utf-8"), source_ref=ref)


def retrieve(index: BM25, query: str) -> list[Ranked]:
    """Ranked clauses for a query built from structured claim facts."""
    return index.rank(query)

"""Lightweight BM25 (Okapi) over contract clauses, standard library only.

Tokens are accent-folded, lowercased words. A small FR/EN synonym table maps
claim vocabulary onto contract vocabulary, so a French claim ("panne moteur")
can retrieve an English clause ("mechanical failure"). Ties are broken by
document ID so rankings are deterministic.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from vericlaim.agents.vocabulary import normalize_text

_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "the",
        "to",
        "when",
        "with",
        "without",
        "le",
        "la",
        "les",
        "de",
        "des",
        "du",
        "un",
        "une",
        "et",
        "ou",
        "en",
        "au",
        "aux",
        "est",
        "sur",
        "par",
        "pour",
        "dans",
    ]
)

SYNONYMS: Mapping[str, tuple[str, ...]] = {
    "choc": ("collision",),
    "accident": ("collision",),
    "impact": ("collision",),
    "accrochage": ("collision",),
    "carrosserie": ("collision", "damage"),
    "panne": ("mechanical", "failure"),
    "moteur": ("mechanical",),
    "engine": ("mechanical",),
    "breakdown": ("mechanical", "failure"),
    "mecanique": ("mechanical",),
    "franchise": ("deductible",),
    "devis": ("estimate", "repair", "evidence"),
    "estimate": ("evidence", "repair"),
    "facture": ("evidence", "repair"),
    "photo": ("evidence", "damage"),
    "image": ("evidence", "damage"),
    "dommage": ("damage",),
    "dommages": ("damage",),
    "degats": ("damage",),
    "contradiction": ("contradictions", "fraud"),
    "incoherence": ("contradictions", "fraud"),
    "fraude": ("fraud",),
    "reparation": ("repair",),
    "montant": ("amount",),
    "vol": ("theft",),
    "bris": ("glass",),
    "glace": ("glass",),
    "couvert": ("covered",),
    "garantie": ("coverage", "covered"),
    "exclusion": ("excluded",),
    "exclu": ("excluded",),
}


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", normalize_text(text).replace("_", " "))
    return [w for w in words if w not in _STOPWORDS and len(w) > 1]


def expand(tokens: Iterable[str]) -> list[str]:
    out: list[str] = []
    for token in tokens:
        out.append(token)
        out.extend(SYNONYMS.get(token, ()))
    return out


@dataclass(frozen=True)
class Ranked:
    doc_id: str
    score: float
    rank: int


class BM25:
    def __init__(self, documents: Mapping[str, str], *, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.ids = tuple(sorted(documents))
        self.tokens = {d: tokenize(documents[d]) for d in self.ids}
        self.lengths = {d: len(t) for d, t in self.tokens.items()}
        self.avg_len = (sum(self.lengths.values()) / len(self.ids)) if self.ids else 0.0
        self.freq = {d: Counter(t) for d, t in self.tokens.items()}
        df: Counter[str] = Counter()
        for toks in self.tokens.values():
            df.update(set(toks))
        n = len(self.ids)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def score(self, query_tokens: Sequence[str], doc_id: str) -> float:
        freq, length = self.freq[doc_id], self.lengths[doc_id]
        total = 0.0
        for token in query_tokens:
            tf = freq.get(token, 0)
            if not tf:
                continue
            norm = tf + self.k1 * (1 - self.b + self.b * length / (self.avg_len or 1))
            total += self.idf.get(token, 0.0) * tf * (self.k1 + 1) / norm
        return total

    def rank(self, query: str | Sequence[str]) -> list[Ranked]:
        tokens = expand(tokenize(query) if isinstance(query, str) else query)
        scored = sorted(
            ((round(self.score(tokens, d), 6), d) for d in self.ids),
            key=lambda item: (-item[0], item[1]),
        )
        return [Ranked(doc_id=d, score=s, rank=i) for i, (s, d) in enumerate(scored, start=1)]

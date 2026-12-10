"""Deterministic repair-document parser (French and English labels).

The parser reads ``label: value`` lines and recognises a small, documented label
set. It extracts only what a line explicitly states and never guesses:

* Amounts are parsed with French conventions (space or NBSP thousands, comma
  decimals) and unambiguous English forms. ``1.850`` or ``1,850`` without more
  context are **rejected as ambiguous**.
* Dates accept ISO ``YYYY-MM-DD``, French day-first ``DD/MM/YYYY`` and French
  month names. Two-digit years and impossible dates are rejected.
* Several different values for one field are reported as a conflict, never
  resolved by picking one.

Lines that match no label (including instructions embedded in the document)
are ignored: document text can never change extraction behaviour.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from vericlaim.agents.vocabulary import (
    SemanticField,
    canonical_operation,
    canonical_part,
    normalize_text,
)
from vericlaim.ingestion.documents import TextLine

# --- numbers and money ------------------------------------------------------------------------

_SPACES = " \u00a0\u202f\u2009"
_CURRENCIES = {
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "$": "USD",
    "usd": "USD",
    "£": "GBP",
    "gbp": "GBP",
    "chf": "CHF",
}
_CURRENCY_RE = r"€|\$|£|\b(?:eur|euros?|usd|gbp|chf)\b"
_NUMBER_RE = rf"\d(?:[\d.,'{_SPACES}]*\d)?"
_MONEY_RE = re.compile(
    rf"(?P<pre>{_CURRENCY_RE})?[{_SPACES}]*(?P<num>{_NUMBER_RE})[{_SPACES}]*(?P<post>{_CURRENCY_RE})?",
    re.IGNORECASE,
)


class ValueParseError(ValueError):
    """A value is present but ambiguous or malformed; it is not guessed."""


def parse_number(token: str) -> float:
    s = token.strip()
    sp = f"[{_SPACES}]"
    if re.fullmatch(r"\d+", s):
        return float(s)
    if re.fullmatch(rf"\d{{1,3}}(?:{sp}\d{{3}})+(?:[.,]\d{{1,2}})?", s):
        return float(re.sub(sp, "", s).replace(",", "."))
    if re.fullmatch(r"\d+[.,]\d{1,2}", s):
        return float(s.replace(",", "."))
    if re.fullmatch(r"\d+[.,]\d{3}", s):
        raise ValueParseError(f"ambiguous number {s!r}: thousands separator or decimal?")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d{1,2}", s):
        return float(s.replace(".", "").replace(",", "."))
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+\.\d{1,2}", s):
        return float(s.replace(",", ""))
    if re.fullmatch(r"\d{1,3}(?:\.\d{3}){2,}", s):
        return float(s.replace(".", ""))
    if re.fullmatch(r"\d{1,3}(?:,\d{3}){2,}", s):
        return float(s.replace(",", ""))
    raise ValueParseError(f"unrecognized number format {s!r}")


@dataclass(frozen=True)
class Money:
    amount: float
    currency: str | None
    raw: str


def parse_money(text: str) -> Money | None:
    """Parse the single amount stated in ``text``.

    Returns ``None`` when no number is present; raises :class:`ValueParseError`
    for ambiguous numbers or several competing amounts.
    """
    matches = [m for m in _MONEY_RE.finditer(text) if m.group("num")]
    if not matches:
        return None
    with_currency = [m for m in matches if m.group("pre") or m.group("post")]
    chosen = with_currency if with_currency else matches
    if len(chosen) != 1:
        raise ValueParseError(f"several amounts in {text!r}")
    match = chosen[0]
    symbol = (match.group("pre") or match.group("post") or "").strip().lower()
    return Money(
        amount=parse_number(match.group("num")),
        currency=_CURRENCIES.get(symbol) if symbol else None,
        raw=match.group(0).strip(),
    )


# --- dates ----------------------------------------------------------------------------------

_MONTHS = {
    "janvier": 1,
    "fevrier": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "decembre": 12,
}


@dataclass(frozen=True)
class ParsedDate:
    value: date
    rule: str
    raw: str


def parse_date_text(text: str) -> ParsedDate | None:
    norm = normalize_text(text)
    found: list[ParsedDate] = []
    for m in re.finditer(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", text):
        found.append(_make_date(int(m[1]), int(m[2]), int(m[3]), "iso_8601", m[0]))
    for m in re.finditer(r"(?<![\d-])(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})(?![\d/.])", text):
        if len(m[3]) != 4:
            raise ValueParseError(f"two-digit year in {m[0]!r} is ambiguous")
        found.append(_make_date(int(m[3]), int(m[2]), int(m[1]), "dd/mm/yyyy_french", m[0]))
    for m in re.finditer(r"(?<!\d)(\d{1,2})(?:er)? (" + "|".join(_MONTHS) + r") (\d{4})", norm):
        found.append(_make_date(int(m[3]), _MONTHS[m[2]], int(m[1]), "french_month_name", m[0]))
    if not found:
        return None
    if len({d.value for d in found}) > 1:
        raise ValueParseError(f"several dates in {text!r}")
    return found[0]


def _make_date(year: int, month: int, day: int, rule: str, raw: str) -> ParsedDate:
    try:
        return ParsedDate(value=date(year, month, day), rule=rule, raw=raw)
    except ValueError as exc:
        raise ValueParseError(f"impossible date {raw!r}") from exc


# --- labels -------------------------------------------------------------------------------------


def _label_key(label: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", normalize_text(label))).strip()


_REFERENCE_LABELS = {
    "reference",
    "ref",
    "reference devis",
    "reference du devis",
    "n devis",
    "no devis",
    "numero de devis",
    "numero devis",
    "devis n",
    "devis no",
    "estimate number",
    "estimate reference",
    "quote reference",
    "quote number",
    "invoice number",
    "numero de facture",
    "facture n",
}
_DATE_LABELS = {
    "date",
    "date du devis",
    "date devis",
    "date d emission",
    "emis le",
    "date de l estimation",
    "date de la facture",
    "date facture",
    "estimate date",
    "quote date",
    "invoice date",
}
_PART_LABELS = {
    "zone",
    "zones",
    "piece",
    "pieces",
    "pieces endommagees",
    "piece endommagee",
    "elements",
    "elements endommages",
    "zone endommagee",
    "zones endommagees",
    "parts",
    "damaged parts",
    "damaged areas",
}
_OPERATION_LABELS = {
    "operation",
    "operations",
    "travaux",
    "prestation",
    "prestations",
    "intervention",
    "interventions",
    "repairs",
    "work",
    "operations prevues",
    "travaux prevus",
}
_DOC_TYPES = (
    ("repair_estimate", ("devis", "estimate", "quote", "estimation")),
    ("repair_invoice", ("facture", "invoice")),
    ("expert_report", ("rapport d expertise", "expertise", "expert report")),
    ("accident_report", ("constat", "accident report")),
)


def _amount_label(key: str) -> tuple[int, str | None] | None:
    """Priority (lower is better) and tax basis for a total-amount label."""
    words = set(key.split())
    if "tva" in words or "vat" in words:
        return None
    totalish = words & {"total", "montant", "net", "amount", "somme"}
    if not totalish:
        return None
    if "ttc" in words or "incl" in words or "including" in words:
        return 1, "TTC"
    if "ht" in words or "excl" in words or "excluding" in words:
        return 3, "HT"
    return 2, None


_SPLIT_RE = re.compile(r"\s*(?:,|;|/|\+|\bet\b|\band\b)\s*", re.IGNORECASE)


@dataclass(frozen=True)
class Candidate:
    field: SemanticField
    value: Any
    line: TextLine
    label: str
    raw_value: str
    rule: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParseOutcome:
    candidates: list[Candidate] = field(default_factory=list)
    problems: list[tuple[TextLine, str]] = field(default_factory=list)

    def for_field(self, wanted: SemanticField) -> list[Candidate]:
        return [c for c in self.candidates if c.field is wanted]


def _split_items(value: str) -> list[str]:
    return [item.strip(" .-*•") for item in _SPLIT_RE.split(value) if item.strip(" .-*•")]


def parse_document_lines(lines: Sequence[TextLine]) -> ParseOutcome:
    out = ParseOutcome()
    in_operations = False
    for index, line in enumerate(lines):
        text = line.text
        if index < 5 and ":" not in text:
            key = _label_key(text)
            for doc_type, words in _DOC_TYPES:
                if any(re.search(rf"(?<![a-z]){w}(?![a-z])", key) for w in words):
                    out.candidates.append(
                        Candidate(
                            SemanticField.DOCUMENT_TYPE,
                            doc_type,
                            line,
                            "(heading)",
                            text,
                            "heading_keyword",
                        )
                    )
                    break
        bullet = re.match(r"^\s*[-*•]\s*(.+)$", text)
        if in_operations and bullet:
            _operation(out, line, bullet.group(1), "(list item)")
            continue
        if ":" not in text:
            in_operations = False
            continue
        label, value = (part.strip() for part in text.split(":", 1))
        key = _label_key(label)
        in_operations = key in _OPERATION_LABELS and not value
        if key in _REFERENCE_LABELS and value:
            token = value.split()[0].strip(".,;")
            out.candidates.append(
                Candidate(
                    SemanticField.ESTIMATE_REFERENCE, token, line, label, value, "labeled_line"
                )
            )
        elif key in _DATE_LABELS and value:
            try:
                parsed = parse_date_text(value)
            except ValueParseError as exc:
                out.problems.append((line, str(exc)))
                continue
            if parsed is None:
                out.problems.append((line, f"no recognizable date in {value!r}"))
            else:
                out.candidates.append(
                    Candidate(
                        SemanticField.ESTIMATE_DATE,
                        parsed.value.isoformat(),
                        line,
                        label,
                        value,
                        f"labeled_line:{parsed.rule}",
                    )
                )
        elif (amount_label := _amount_label(key)) is not None and value:
            try:
                money = parse_money(value)
            except ValueParseError as exc:
                out.problems.append((line, str(exc)))
                continue
            if money is None:
                out.problems.append((line, f"no amount in {value!r}"))
                continue
            priority, basis = amount_label
            out.candidates.append(
                Candidate(
                    SemanticField.REPAIR_AMOUNT,
                    money.amount,
                    line,
                    label,
                    value,
                    "labeled_line",
                    {"currency": money.currency, "amount_basis": basis, "label_priority": priority},
                )
            )
        elif key in _PART_LABELS and value:
            for item in _split_items(value):
                out.candidates.append(
                    Candidate(
                        SemanticField.REPAIR_PARTS,
                        canonical_part(item),
                        line,
                        label,
                        item,
                        "labeled_line_item",
                    )
                )
        elif key in _OPERATION_LABELS and value:
            for item in _split_items(value) if "," in value or ";" in value else [value]:
                _operation(out, line, item, label)
        elif canonical_operation(label) is not None:
            _operation(out, line, text, label)
    return out


def _operation(out: ParseOutcome, line: TextLine, item: str, label: str) -> None:
    description = item.split(":", 1)[0].strip() if ":" in item else item
    operation = canonical_operation(description)
    part = canonical_part(description)
    extra: dict[str, Any] = {"part": part}
    if ":" in item:
        try:
            money = parse_money(item.split(":", 1)[1])
        except ValueParseError:
            money = None
        if money is not None:
            extra["line_amount"] = money.amount
            extra["line_currency"] = money.currency
    out.candidates.append(
        Candidate(
            SemanticField.REPAIR_OPERATIONS,
            operation,
            line,
            label,
            item.strip(),
            "operation_line",
            extra,
        )
    )

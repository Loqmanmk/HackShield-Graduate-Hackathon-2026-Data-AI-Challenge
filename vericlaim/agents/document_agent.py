"""TXT/PDF repair estimate -> amount, currency, estimate date, damaged zone, reference.

Design: Strategy. Field extraction sits behind `EstimateExtractor`; the default
`RegexEstimateExtractor` is deterministic and offline, and an LLM extractor can plug in
later without touching the agent. Reading goes through the `DocumentReader` adapter.

Rules are label-based and line-anchored ("Montant total TTC: 1850 EUR"): a value is only
trusted when an explicit label introduces it, which keeps false positives (e.g. the incident
date mistaken for the estimate date) out of the evidence store.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from typing import Any, Generic, Literal, Protocol, TypeVar

from pydantic import BaseModel, ConfigDict

from vericlaim.agents.base import BaseAgent, Extraction
from vericlaim.config import Settings
from vericlaim.documents import (
    DocumentReader,
    DocumentReadError,
    DocumentText,
    SuffixDocumentReader,
)
from vericlaim.errors import ErrorState
from vericlaim.intake import ClaimContext, ResolvedAttachment
from vericlaim.money import format_eur
from vericlaim.schemas import Evidence, PipelineError
from vericlaim.zones import normalize_text, zone_tags

ValueT = TypeVar("ValueT")

# Labels are matched on accent-free, case-folded text. Each tuple is in priority order:
# a TTC total beats a generic total, an explicit estimate date beats a bare "date".
_AMOUNT_LABELS = (
    r"montant total ttc|montant ttc|total ttc|grand total|total amount|amount due",
    r"montant total|total",
    r"montant|amount",
)
_DATE_LABELS = (
    r"date du devis|date de devis|date d'emission|estimate date|quote date|issue date",
    r"date(?!.*(?:sinistre|accident|incident|loss))",
)
_ZONE_LABELS = (
    r"zones?(?: endommagees?| de dommages?| des dommages| sinistrees?)?"
    r"|damaged (?:area|zone|parts?)|damage (?:area|location|zone)",
)
_REFERENCE_LABELS = (
    r"reference|ref\.?|n[o°]? de devis|devis n[o°]?|(?:quote|estimate) (?:no|number|#)",
)

_CURRENCY = r"(?:euros?|eur|usd|mad|dhs?)\b|€|\$"
_CURRENCY_CODES = {
    "eur": "EUR", "euro": "EUR", "euros": "EUR", "€": "EUR",
    "usd": "USD", "$": "USD", "mad": "MAD", "dh": "MAD", "dhs": "MAD",
}  # fmt: skip
_AMOUNT_RE = re.compile(
    rf"(?P<before>{_CURRENCY})?\s*(?P<number>\d[\d\s.,']*\d|\d)\s*(?P<after>{_CURRENCY})?"
)
_ISO_DATE_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_FR_DATE_RE = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})")
_REFERENCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-/.]*")


def _line_patterns(labels: tuple[str, ...]) -> list[re.Pattern[str]]:
    return [
        re.compile(rf"^\s*(?P<label>{label})(?![a-z])\s*[:=#\-]?\s*(?P<value>.*\S)\s*$")
        for label in labels
    ]


_PATTERNS = {
    "amount": _line_patterns(_AMOUNT_LABELS),
    "date": _line_patterns(_DATE_LABELS),
    "zone": _line_patterns(_ZONE_LABELS),
    "reference": _line_patterns(_REFERENCE_LABELS),
}


# ------------------------------------------------------------------ extractor


class FieldMatch(BaseModel, Generic[ValueT]):
    """One extracted value and the label that introduced it (kept for the source_ref)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    value: ValueT
    label: str
    source: Literal["rule", "llm"] = "rule"
    """'llm': the line was located by the LLM extractor (the value is still parsed by rules)."""


class EstimateFields(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    amount: FieldMatch[float] | None = None
    currency: str | None = None
    estimate_date: FieldMatch[date] | None = None
    zone: FieldMatch[str] | None = None
    reference: FieldMatch[str] | None = None

    def missing(self) -> list[str]:
        present = {
            "amount": self.amount,
            "date": self.estimate_date,
            "zone": self.zone,
            "reference": self.reference,
        }
        return [name for name, match in present.items() if match is None]


class EstimateExtractor(Protocol):
    """Strategy interface: text in, typed fields out. Must not raise on odd text."""

    def extract(self, text: str) -> EstimateFields: ...


class RegexEstimateExtractor:
    """Deterministic, offline, FR/EN label rules."""

    def extract(self, text: str) -> EstimateFields:
        lines = [(line, normalize_text(line)) for line in text.splitlines()]
        amount = _find(lines, "amount", _parse_amount)
        return EstimateFields(
            amount=FieldMatch(value=amount[0][0], label=amount[1]) if amount else None,
            currency=amount[0][1] if amount else None,
            estimate_date=_match(_find(lines, "date", _parse_date)),
            zone=_match(_find(lines, "zone", _parse_text)),
            reference=_match(_find(lines, "reference", _parse_reference)),
        )


def _match(found: tuple[Any, str] | None) -> Any:
    return FieldMatch(value=found[0], label=found[1]) if found else None


def _find(
    lines: list[tuple[str, str]], field: str, parse: Callable[[str], Any]
) -> tuple[Any, str] | None:
    """First (value, label) whose labelled line parses, trying labels by priority."""
    for pattern in _PATTERNS[field]:
        for original, normalized in lines:
            hit = pattern.match(normalized)
            if hit is None:
                continue
            # Same length => same offsets: keep the original wording (accents, case).
            source = original if len(original) == len(normalized) else normalized
            parsed = parse(source[hit.start("value") : hit.end("value")])
            if parsed is not None:
                return parsed, source[hit.start("label") : hit.end("label")]
    return None


def _parse_amount(value: str) -> tuple[float, str | None] | None:
    hit = _AMOUNT_RE.search(value.casefold())
    if hit is None:
        return None
    number = _parse_number(hit.group("number"))
    if number is None:
        return None
    symbol = hit.group("before") or hit.group("after")
    return number, _CURRENCY_CODES.get(symbol) if symbol else None


def _parse_number(raw: str) -> float | None:
    """'1850', '1 850,00', '2.340,50', '1,850.00' -> float. The last separator wins as
    decimal mark when both appear; a lone ',' is decimal only with 1-2 trailing digits."""
    digits = re.sub(r"[\s']", "", raw)
    if "," in digits and "." in digits:
        decimal, thousands = (",", ".") if digits.rfind(",") > digits.rfind(".") else (".", ",")
        digits = digits.replace(thousands, "").replace(decimal, ".")
    elif "," in digits:
        is_decimal = re.fullmatch(r"\d+,\d{1,2}", digits) is not None
        digits = digits.replace(",", ".") if is_decimal else digits.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", digits):
        digits = digits.replace(".", "")
    try:
        return float(digits)
    except ValueError:
        return None


def _parse_date(value: str) -> date | None:
    iso = _ISO_DATE_RE.search(value)
    if iso:
        year, month, day = (int(g) for g in iso.groups())
    else:
        french = _FR_DATE_RE.search(value)
        if french is None:
            return None
        day, month, year = (int(g) for g in french.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None  # e.g. 31/02: an impossible date is not evidence


def _parse_text(value: str) -> str | None:
    return value.strip() or None


def _parse_reference(value: str) -> str | None:
    hit = _REFERENCE_RE.search(value)
    return hit.group(0) if hit else None


FIELD_PARSERS: dict[str, Callable[[str], Any]] = {
    "amount": _parse_amount,
    "date": _parse_date,
    "zone": _parse_text,
    "reference": _parse_reference,
}
"""The rule parsers, shared with the LLM extractor: an LLM only locates text, never parses it."""


# ---------------------------------------------------------------------- agent


class DocumentAgent(BaseAgent[ClaimContext]):
    name = "document_agent"

    def __init__(
        self,
        settings: Settings | None = None,
        reader: DocumentReader | None = None,
        extractor: EstimateExtractor | None = None,
    ) -> None:
        self._settings = settings or Settings()
        self._reader = reader or SuffixDocumentReader()
        self._extractor = extractor or RegexEstimateExtractor()

    def _extract(self, ctx: ClaimContext) -> Extraction:
        """No document is not an error here: missing evidence is the arbiter's C-03 call."""
        evidences: list[Evidence] = []
        errors: list[PipelineError] = []
        for index, attachment in enumerate(ctx.attachments_of("document")):
            prefix = "ev-pdf-estimate" if index == 0 else f"ev-pdf-estimate-{index + 1}"
            result = self._extract_document(attachment, prefix)
            evidences += result.evidences
            errors += result.errors
        return Extraction(evidences=evidences, errors=errors)

    def _extract_document(self, attachment: ResolvedAttachment, prefix: str) -> Extraction:
        try:
            document = self._reader.read(attachment.path)
        except DocumentReadError as exc:
            return self._unreadable(attachment, prefix, ErrorState.EXTRACTION_FAILED, str(exc))
        usable_chars = len("".join(document.text.split()))
        if usable_chars < self._settings.doc_min_text_chars:
            reason = f"no usable text layer ({usable_chars} non-blank characters)"
            return self._unreadable(attachment, prefix, ErrorState.LOW_QUALITY, reason)
        fields = self._extractor.extract(document.text)
        evidences = [
            self._document_evidence(attachment, prefix, document, usable_chars),
            *self._field_evidences(attachment.path.name, prefix, fields),
        ]
        return Extraction(evidences=evidences, errors=self._missing_errors(attachment, fields))

    def _missing_errors(
        self, attachment: ResolvedAttachment, fields: EstimateFields
    ) -> list[PipelineError]:
        missing = fields.missing()
        if not missing:
            return []
        name = attachment.path.name
        return [
            PipelineError(
                step=self.name,
                state=ErrorState.EXTRACTION_FAILED,
                message=f"{name}: field(s) not found: {', '.join(missing)}",
                details={"file": name, "missing_fields": missing},
            )
        ]

    def _unreadable(
        self, attachment: ResolvedAttachment, prefix: str, state: ErrorState, reason: str
    ) -> Extraction:
        """Keep a low-confidence trace of the document, so 'present but unusable' differs
        from 'never provided' downstream."""
        name = attachment.path.name
        evidence = Evidence(
            evidence_id=f"{prefix}-unreadable",
            source_type="pdf",
            source_ref=name,
            claim=f"Document {name} could not be used: {reason}.",
            confidence=self._settings.doc_confidence_unreadable,
            attributes={"file": name, "readable": False, "reason": reason},
        )
        error = PipelineError(
            step=self.name, state=state, message=f"{name}: {reason}", details={"file": name}
        )
        return Extraction(evidences=[evidence], errors=[error])

    def _document_evidence(
        self, attachment: ResolvedAttachment, prefix: str, document: DocumentText, chars: int
    ) -> Evidence:
        name = attachment.path.name
        return Evidence(
            evidence_id=f"{prefix}-document",
            source_type="pdf",
            source_ref=name,
            claim=f"Repair estimate {name} was read ({document.pages} page(s), {chars} chars).",
            confidence=self._settings.doc_confidence_read,
            attributes={
                "file": name,
                "sha256": attachment.sha256,
                "pages": document.pages,
                "chars": chars,
                "method": document.method,
            },
        )

    def _field_evidences(self, name: str, prefix: str, fields: EstimateFields) -> list[Evidence]:
        evidences = []
        if fields.amount is not None:
            evidences.append(self._amount_evidence(name, prefix, fields.amount, fields.currency))
        if fields.estimate_date is not None:
            iso = fields.estimate_date.value.isoformat()
            evidences.append(
                self._field_evidence(
                    f"{prefix}-date",
                    f"{name}#{fields.estimate_date.label}",
                    f"Repair estimate is dated {iso}.",
                    {"estimate_date": iso},
                    source=fields.estimate_date.source,
                )
            )
        if fields.zone is not None:
            zone = fields.zone.value
            evidences.append(
                self._field_evidence(
                    f"{prefix}-zone",
                    f"{name}#{fields.zone.label}",
                    f"Repair estimate lists the damaged zone: {zone}.",
                    {"zone": zone, "zone_tags": zone_tags(zone)},
                    source=fields.zone.source,
                )
            )
        if fields.reference is not None:
            reference = fields.reference.value
            evidences.append(
                self._field_evidence(
                    f"{prefix}-reference",
                    f"{name}#{fields.reference.label}",
                    f"Repair estimate reference is {reference}.",
                    {"reference": reference},
                    source=fields.reference.source,
                )
            )
        return evidences

    def _amount_evidence(
        self, name: str, prefix: str, amount: FieldMatch[float], currency: str | None
    ) -> Evidence:
        """Only an EUR amount gets `amount_eur`: no silent currency conversion."""
        attributes: dict[str, Any] = {"amount": amount.value}
        if currency is not None:
            attributes["currency"] = currency
        if currency == "EUR":
            attributes["amount_eur"] = amount.value
        settings = self._settings
        return self._field_evidence(
            f"{prefix}-amount",
            f"{name}#{amount.label}",
            f"Repair estimate total is {format_eur(amount.value)} {currency or '(no currency)'}.",
            attributes,
            settings.doc_confidence_labelled if currency else settings.doc_confidence_no_currency,
            source=amount.source,
        )

    def _field_evidence(
        self,
        evidence_id: str,
        source_ref: str,
        claim: str,
        attributes: dict[str, Any],
        confidence: float | None = None,
        source: str = "rule",
    ) -> Evidence:
        """A value read next to an explicit label, or on a line the LLM located (lower
        confidence, its own extractor name, so the decision shows where it came from)."""
        default = self._settings.doc_confidence_labelled if confidence is None else confidence
        if source == "llm":
            return Evidence(
                evidence_id=evidence_id,
                source_type="pdf",
                source_ref=source_ref,
                claim=claim,
                confidence=min(default, self._settings.doc_confidence_llm),
                attributes={**attributes, "located_by": "llm"},
                extractor=f"{self.name}/llm",
            )
        return Evidence(
            evidence_id=evidence_id,
            source_type="pdf",
            source_ref=source_ref,
            claim=claim,
            confidence=default,
            attributes=attributes,
        )

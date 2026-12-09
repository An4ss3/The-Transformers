"""Closed vocabularies shared by every VeriClaim component.

Values that mirror an official artifact cite their source. Everything else is a
team-defined internal vocabulary documented in ``docs/SHARED_CONTRACTS.md``.
"""

from __future__ import annotations

from enum import StrEnum


class Domain(StrEnum):
    """Official: ``evidence-store.schema.json`` ``domain`` enum."""

    AUTO = "auto"


class SourceType(StrEnum):
    """Official: ``evidence-store.schema.json`` ``evidences[].source_type`` enum."""

    FORM = "form"
    IMAGE = "image"
    PDF = "pdf"
    AUDIO = "audio"
    CONTRACT = "contract"


class ConsistencyStatus(StrEnum):
    """Official: ``evidence-store.schema.json`` ``consistency.status`` enum."""

    CONSISTENT = "consistent"
    AMBIGUOUS = "ambiguous"
    INCONSISTENT = "inconsistent"


class AttachmentType(StrEnum):
    """Supported attachment categories.

    ``image`` and ``pdf`` appear as typed attachments in ``data/sample-claim/claim.json``.
    The sample's ``"pdf"`` attachment is a ``.txt`` file; the declared type is kept
    as-is and the media type is recorded separately.
    """

    IMAGE = "image"
    PDF = "pdf"
    AUDIO = "audio"


class AttachmentTypeOrigin(StrEnum):
    DECLARED = "declared"
    """The input file stated the type (sample-claim format)."""
    INFERRED_FROM_EXTENSION = "inferred_from_extension"
    """The input only gave a path (synthetic-dataset format); the ingestion layer inferred it."""


class IncidentType(StrEnum):
    """Incident categories. ``collision`` and ``mechanical_failure`` come from
    ``data/synthetic-dataset/claims.json``; the policy coverages in ``policies.json``
    motivate ``theft`` and ``glass``. ``other`` exists so an unknown type is
    explicit instead of guessed."""

    COLLISION = "collision"
    MECHANICAL_FAILURE = "mechanical_failure"
    THEFT = "theft"
    GLASS = "glass"
    OTHER = "other"


class CoverageDecision(StrEnum):
    """Official labels: ``expected-results.json`` ``coverage_decision``."""

    COVERED = "covered"
    NOT_COVERED = "not_covered"
    UNDETERMINED = "undetermined"


class Route(StrEnum):
    """Official labels: ``expected-results.json`` ``route``."""

    AUTOMATIC = "automatic"
    HUMAN_REVIEW = "human_review"
    FRAUD_REVIEW = "fraud_review"


class FraudRisk(StrEnum):
    """Official labels: ``expected-results.json`` ``fraud_risk``.

    ``unknown`` means "not established". It is never equivalent to ``low``.
    """

    LOW = "low"
    HIGH = "high"
    UNKNOWN = "unknown"


class AssessmentStatus(StrEnum):
    """Whether a fraud risk assessment was actually performed."""

    EVALUATED = "evaluated"
    """All required inputs were available and every FraudDNA rule ran."""
    INCOMPLETE = "incomplete"
    """Some rules ran but required inputs were missing; absence of signals proves nothing."""
    NOT_ASSESSED = "not_assessed"
    """No assessment was performed."""


class FraudCategory(StrEnum):
    FINANCIAL = "financial"
    TEMPORAL = "temporal"
    VISUAL = "visual"
    DOCUMENTARY = "documentary"
    DUPLICATION = "duplication"
    CONTRACTUAL = "contractual"


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RelationType(StrEnum):
    """EvidenceGraph edge types. Direction is always ``source -> target``."""

    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"
    DERIVED_FROM = "DERIVED_FROM"
    GOVERNED_BY = "GOVERNED_BY"


class AgentStatus(StrEnum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    SKIPPED = "skipped"


class AnalysisStatus(StrEnum):
    """Lifecycle state of an internal EvidenceStore."""

    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class TraceStatus(StrEnum):
    STARTED = "started"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    SKIPPED = "skipped"


class ExtractionMethod(StrEnum):
    """How a piece of evidence was produced (provenance)."""

    FORM_FIELD = "form_field"
    """Copied from a structured claim form field."""
    DETERMINISTIC_PARSER = "deterministic_parser"
    """Rule/regex/parser extraction from a document or file."""
    CONTRACT_PARSER = "contract_parser"
    """Clause text parsed from the policy contract."""
    AI_STRUCTURED_EXTRACTION = "ai_structured_extraction"
    """Produced by an AI provider (real or simulated) through structured extraction."""
    DERIVED_RULE = "derived_rule"
    """Computed by a deterministic rule from other evidence."""


class ValidationLevel(StrEnum):
    """TrustGate validation layers."""

    L1_STRUCTURAL = "L1_structural"
    L2_REFERENTIAL = "L2_referential"
    L3_SEMANTIC = "L3_semantic"


class ErrorCode(StrEnum):
    """Standard error codes.

    The five official states from the root ``ARCHITECTURE.md`` are preserved:
    ``invalid_input``, ``low_quality``, ``extraction_failed``, ``citation_invalid``
    and ``needs_human_review``.
    """

    INVALID_INPUT = "invalid_input"
    MISSING_ATTACHMENT = "missing_attachment"
    LOW_QUALITY = "low_quality"
    EXTRACTION_FAILED = "extraction_failed"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    RATE_LIMIT_EXCEEDED = "rate_limit_exceeded"
    SCHEMA_INVALID = "schema_invalid"
    CITATION_INVALID = "citation_invalid"
    SEMANTIC_VALIDATION_FAILED = "semantic_validation_failed"
    NEEDS_HUMAN_REVIEW = "needs_human_review"
    # Team additions for TrustGate L2 machine-readable results.
    REFERENCE_INVALID = "reference_invalid"
    DUPLICATE_IDENTIFIER = "duplicate_identifier"
    CLAIM_ID_MISMATCH = "claim_id_mismatch"

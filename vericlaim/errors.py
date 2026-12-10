"""ErrorState enum (invalid_input, low_quality, extraction_failed, citation_invalid,
needs_human_review), so failures stay observable instead of crashing the pipeline.
"""

from enum import StrEnum


class ErrorState(StrEnum):
    """Minimal error states required by ARCHITECTURE.md.

    A StrEnum so states serialize as their plain value in JSON outputs and traces.
    """

    INVALID_INPUT = "invalid_input"
    """Incomplete claim file or unsupported attachment type."""
    LOW_QUALITY = "low_quality"
    """Image, audio or document present but unusable."""
    EXTRACTION_FAILED = "extraction_failed"
    """Partial or failed extraction by a specialist agent."""
    CITATION_INVALID = "citation_invalid"
    """A decision cites an id absent from the EvidenceStore or contract."""
    NEEDS_HUMAN_REVIEW = "needs_human_review"
    """Ambiguity, high risk or insufficient confidence."""

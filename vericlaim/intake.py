"""Load and validate a claim file, resolve attachment paths and classify them by type.

This is the only layer allowed to touch raw files besides the specialist agents. It never
raises on bad input: every problem becomes an `invalid_input` PipelineError on the returned
ClaimContext, so the pipeline can still route the claim to human review (clause C-03).
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from vericlaim.config import Settings
from vericlaim.errors import ErrorState
from vericlaim.schemas import Attachment, AttachmentType, Claim, PipelineError, Policy

logger = logging.getLogger(__name__)

_STEP = "intake"
AttachmentKind = Literal["image", "document", "unsupported"]


class IntakeError(Exception):
    """A whole input file (claims or policies) cannot be used."""


class ResolvedAttachment(BaseModel):
    """An attachment located on disk and classified. Raw paths stay out of schemas.py so the
    blind arbiter can never reach them."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    declared_path: str
    path: Path
    declared_type: AttachmentType | None = None
    kind: AttachmentKind
    exists: bool
    sha256: str | None = None
    """Content hash, so a document reused across claims can later be detected."""


class ClaimContext(BaseModel):
    """Everything the agents may read for one claim, plus what intake found wrong with it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_ref: str
    """JSON pointer prefix of the claim, e.g. `claims.json#/0` or `claim.json#`."""
    claim_id: str | None = None
    claim: Claim | None = None
    policy: Policy | None = None
    policy_source_ref: str | None = None
    attachments: list[ResolvedAttachment] = []
    errors: list[PipelineError] = []

    def attachments_of(self, kind: AttachmentKind) -> list[ResolvedAttachment]:
        """Usable attachments of one kind (missing files excluded)."""
        return [a for a in self.attachments if a.kind == kind and a.exists]


# ------------------------------------------------------------------ public API


def load_policies(path: Path) -> dict[str, Policy]:
    """Policies indexed by id. Raises IntakeError if the file is unusable as a whole."""
    raw = _read_json(path)
    if not isinstance(raw, list):
        raise IntakeError(f"{path.name}: expected a JSON list of policies")
    try:
        policies = [Policy.model_validate(item) for item in raw]
    except ValidationError as exc:
        raise IntakeError(f"{path.name}: invalid policy: {_summarize(exc)}") from exc
    return {policy.policy_id: policy for policy in policies}


def load_claims(
    claims_path: Path, policies_path: Path | None = None, settings: Settings | None = None
) -> list[ClaimContext]:
    """Every claim of a file: a JSON list (synthetic dataset) or one object (sample claim)."""
    try:
        records = _records_with_refs(claims_path)
    except IntakeError as exc:
        return [_failed_context(f"{claims_path.name}#", str(exc))]
    policies, policy_errors, policy_ref = _policy_index(policies_path)
    return [
        build_context(
            raw,
            claims_path.parent,
            policies,
            ref,
            policy_source_ref=policy_ref,
            settings=settings,
            inherited_errors=policy_errors,
        )
        for raw, ref in records
    ]


def load_claim(
    claims_path: Path,
    policies_path: Path | None = None,
    index: int = 0,
    settings: Settings | None = None,
) -> ClaimContext:
    """One claim of a file, by position. Never raises."""
    try:
        records = _records_with_refs(claims_path)
    except IntakeError as exc:
        return _failed_context(f"{claims_path.name}#", str(exc))
    if not 0 <= index < len(records):
        message = f"{claims_path.name}: no claim at index {index} ({len(records)} claim(s))"
        return _failed_context(f"{claims_path.name}#", message)
    policies, policy_errors, policy_ref = _policy_index(policies_path)
    raw, ref = records[index]
    return build_context(
        raw,
        claims_path.parent,
        policies,
        ref,
        policy_source_ref=policy_ref,
        settings=settings,
        inherited_errors=policy_errors,
    )


def build_context(
    raw: Any,
    base_dir: Path,
    policies: Mapping[str, Policy],
    source_ref: str,
    *,
    policy_source_ref: str | None = None,
    settings: Settings | None = None,
    inherited_errors: Iterable[PipelineError] = (),
) -> ClaimContext:
    """Validate one raw claim, join its policy and resolve its attachments."""
    errors = list(inherited_errors)
    claim_id = _raw_claim_id(raw)
    try:
        claim = Claim.model_validate(raw)
    except ValidationError as exc:
        errors.append(_invalid(f"claim form failed validation: {_summarize(exc)}"))
        return ClaimContext(source_ref=source_ref, claim_id=claim_id, errors=errors)
    policy = policies.get(claim.policy_id)
    if policy is None:
        where = policy_source_ref or "no policy file provided"
        errors.append(_invalid(f"policy {claim.policy_id} not found ({where})"))
    resolved = [resolve_attachment(a, base_dir, settings or Settings()) for a in claim.attachments]
    errors.extend(_attachment_errors(resolved))
    return ClaimContext(
        source_ref=source_ref,
        claim_id=claim.claim_id,
        claim=claim,
        policy=policy,
        policy_source_ref=policy_source_ref,
        attachments=resolved,
        errors=errors,
    )


def resolve_attachment(
    attachment: Attachment, base_dir: Path, settings: Settings
) -> ResolvedAttachment:
    """Locate an attachment relative to its claim file and classify it by extension.

    The extension wins over the declared type: the sample claim declares a `.txt` estimate
    as `pdf`, and what matters for extraction is how the file must actually be read.
    """
    path = base_dir / attachment.path
    sha256 = _sha256(path) if path.is_file() else None
    return ResolvedAttachment(
        declared_path=attachment.path,
        path=path,
        declared_type=attachment.type,
        kind=classify_extension(path.suffix, settings),
        exists=sha256 is not None,
        sha256=sha256,
    )


def classify_extension(suffix: str, settings: Settings) -> AttachmentKind:
    lowered = suffix.lower()
    if lowered in settings.image_extensions:
        return "image"
    if lowered in settings.document_extensions:
        return "document"
    return "unsupported"


# ------------------------------------------------------------------- helpers


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IntakeError(f"cannot read {path.name}: {exc}") from exc


def _records_with_refs(claims_path: Path) -> list[tuple[Any, str]]:
    raw = _read_json(claims_path)
    if isinstance(raw, list):
        return [(item, f"{claims_path.name}#/{i}") for i, item in enumerate(raw)]
    if isinstance(raw, dict):
        return [(raw, f"{claims_path.name}#")]
    raise IntakeError(f"{claims_path.name}: expected a claim object or a list of claims")


def _policy_index(
    policies_path: Path | None,
) -> tuple[dict[str, Policy], list[PipelineError], str | None]:
    """Policies plus any file-level error; a broken policy file must not hide the claim."""
    if policies_path is None:
        return {}, [], None
    try:
        return load_policies(policies_path), [], policies_path.name
    except IntakeError as exc:
        return {}, [_invalid(str(exc))], policies_path.name


def _attachment_errors(attachments: list[ResolvedAttachment]) -> list[PipelineError]:
    errors = []
    for attachment in attachments:
        if not attachment.exists:
            message = f"attachment not found or unreadable: {attachment.declared_path}"
            errors.append(_invalid(message, path=attachment.declared_path))
        elif attachment.kind == "unsupported":
            message = (
                f"unsupported attachment type '{attachment.path.suffix}': "
                f"{attachment.declared_path}"
            )
            errors.append(_invalid(message, path=attachment.declared_path))
    return errors


def _sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        logger.warning("cannot read attachment %s: %s", path, exc)
        return None


def _raw_claim_id(raw: Any) -> str | None:
    """Keep the claim id even when validation fails, so the error stays attributable."""
    if isinstance(raw, dict) and isinstance(raw.get("claim_id"), str):
        return str(raw["claim_id"])
    return None


def _failed_context(source_ref: str, message: str) -> ClaimContext:
    return ClaimContext(source_ref=source_ref, errors=[_invalid(message)])


def _invalid(message: str, **details: Any) -> PipelineError:
    return PipelineError(
        step=_STEP, state=ErrorState.INVALID_INPUT, message=message, details=details
    )


def _summarize(exc: ValidationError) -> str:
    """Short, single-line digest of a pydantic error for the PipelineError message."""
    parts = [
        f"{'.'.join(str(loc) for loc in err['loc']) or '<root>'}: {err['msg']}"
        for err in exc.errors()[:5]
    ]
    return "; ".join(parts)

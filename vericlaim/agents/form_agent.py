"""Claim form -> ev-form-* evidences, plus the joined policy -> ev-policy-* evidences.

Fully deterministic: values are copied from validated structured data, never inferred.
Absent optional fields produce no evidence (missing is reported, never invented).
Dates in attributes are ISO strings so the store dumps cleanly to the JSON contract.
"""

from __future__ import annotations

from vericlaim.agents.base import BaseAgent, Extraction
from vericlaim.config import Settings
from vericlaim.intake import ClaimContext
from vericlaim.schemas import Claim, Evidence, Policy


def format_eur(amount: float) -> str:
    """'1850' rather than '1850.0' in human-readable claims."""
    return str(int(amount)) if float(amount).is_integer() else f"{amount:.2f}"


class FormAgent(BaseAgent):
    name = "form_agent"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or Settings()

    def _extract(self, ctx: ClaimContext) -> Extraction:
        if ctx.claim is None:
            return Extraction()  # intake already reported why
        evidences = self._claim_evidences(ctx.claim, ctx.source_ref)
        if ctx.policy is not None:
            evidences += self._policy_evidences(ctx.policy, ctx.policy_source_ref or "policy")
        return Extraction(evidences=evidences)

    def _evidence(self, evidence_id: str, ref: str, claim: str, **attributes: object) -> Evidence:
        return Evidence(
            evidence_id=evidence_id,
            source_type="contract" if evidence_id.startswith("ev-policy-") else "form",
            source_ref=ref,
            claim=claim,
            confidence=self._settings.form_confidence,
            attributes=attributes,
        )

    def _claim_evidences(self, claim: Claim, ref: str) -> list[Evidence]:
        incident = claim.incident
        evidences = [
            self._evidence(
                "ev-form-incident-date",
                f"{ref}/incident/date",
                f"Declared incident date is {incident.date.isoformat()}.",
                incident_date=incident.date.isoformat(),
            ),
            self._evidence(
                "ev-form-incident-description",
                f"{ref}/incident/description",
                f'Declared incident description: "{incident.description}".',
                description=incident.description,
                word_count=len(incident.description.split()),
            ),
        ]
        if incident.type is not None:
            evidences.append(
                self._evidence(
                    "ev-form-incident-type",
                    f"{ref}/incident/type",
                    f"Declared incident type is {incident.type}.",
                    incident_type=incident.type,
                )
            )
        if claim.estimated_amount_eur is not None:
            evidences.append(
                self._evidence(
                    "ev-form-declared-amount",
                    f"{ref}/estimated_amount_eur",
                    f"Declared claimed amount is {format_eur(claim.estimated_amount_eur)} EUR.",
                    amount_eur=claim.estimated_amount_eur,
                )
            )
        evidences.extend(self._delay_evidence(claim, ref))
        return evidences

    def _delay_evidence(self, claim: Claim, ref: str) -> list[Evidence]:
        """Days between incident and declaration; a late declaration is a review signal."""
        if claim.declared_at is None:
            return []
        delay_days = (claim.declared_at.date() - claim.incident.date).days
        return [
            self._evidence(
                "ev-form-declaration-delay",
                f"{ref}/declared_at",
                f"Claim declared on {claim.declared_at.date().isoformat()}, "
                f"{delay_days} day(s) after the incident.",
                declared_at=claim.declared_at.isoformat(),
                delay_days=delay_days,
            )
        ]

    def _policy_evidences(self, policy: Policy, file_ref: str) -> list[Evidence]:
        ref = f"{file_ref}#{policy.policy_id}"
        return [
            self._evidence(
                "ev-policy-dates",
                f"{ref}/effective_from",
                f"Policy {policy.policy_id} is effective from "
                f"{policy.effective_from.isoformat()} to {policy.effective_to.isoformat()}.",
                policy_id=policy.policy_id,
                effective_from=policy.effective_from.isoformat(),
                effective_to=policy.effective_to.isoformat(),
            ),
            self._evidence(
                "ev-policy-coverage",
                f"{ref}/coverage",
                f"Policy {policy.policy_id} covers: {', '.join(policy.coverage) or 'nothing'}.",
                policy_id=policy.policy_id,
                coverage=list(policy.coverage),
            ),
            self._evidence(
                "ev-policy-deductible",
                f"{ref}/deductible_eur",
                f"Policy {policy.policy_id} deductible is {format_eur(policy.deductible_eur)} EUR.",
                policy_id=policy.policy_id,
                deductible_eur=policy.deductible_eur,
            ),
        ]

"""Citation validator: every cited evidence_id / clause id must exist in the EvidenceStore.

An invalid citation rejects the decision (citation_invalid) and routes it to human review;
it is never silently fixed.
"""

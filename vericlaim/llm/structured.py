"""Schema-validated LLM calls: parse with Pydantic, retry at most twice, then fall back
to the local path; regenerations are counted and logged.
"""

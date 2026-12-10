"""Pixel-level image analysis used by the image agent: rasterization, quality gate, backends.

Kept out of `agents/` so the agent stays a thin Template-Method shell and every piece here
is testable on a numpy array, without a claim file.
"""

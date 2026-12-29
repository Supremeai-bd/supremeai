"""Backward-compatible imports for the relocated failure fingerprint policy.

New code should import from :mod:`core.errors.fingerprint`. The existing module
remains for integrations using the historic path.
"""
from core.errors.fingerprint import make_fingerprint

__all__ = ["make_fingerprint"]

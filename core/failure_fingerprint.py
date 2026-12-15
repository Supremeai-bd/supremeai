"""Backward-compatible imports for the relocated failure fingerprint policy.

New code should import from :mod:`core.errors.fingerprint`. The existing module
remains for integrations using the historic path.
"""
from core.errors.fingerprint import _normalize_message, make_fingerprint

__all__ = ["make_fingerprint"]

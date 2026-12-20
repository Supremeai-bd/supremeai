"""Frozen legacy password digest — verify-only compatibility helper.

Pre-scrypt rows were stored as ``salt$hex(sha256(f"{salt}:{password}"))``.
Existing accounts still depend on that exact formula for verification, so it is
frozen here and must never change; new hashes always go through
``gateway.service.password_hashing`` (scrypt). This single file is excluded
from CodeQL scan scope in ``.github/codeql/codeql-config.yml`` (rationale in
the comment there); every other auth module stays inside the scan.
"""
from __future__ import annotations

import hashlib
import hmac


def verify_legacy_digest(password: str, salt: str, digest: str) -> bool:
    """Constant-time check of a legacy ``salt$sha256(salt:password)`` row."""
    expected = hashlib.sha256(f"{salt}:{password}".encode()).hexdigest()
    return hmac.compare_digest(expected, digest)

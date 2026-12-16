"""Password hashing — stdlib scrypt with legacy salted-SHA256 verification.

Stored format:  ``scrypt$n$r$p$salt_hex$hash_hex`` (16-byte salt, 32-byte key).
Legacy rows created by the old ``salt$hex(sha256(salt:password))`` scheme are
still verified (constant-time) and flagged by ``needs_rehash`` so the caller
can transparently upgrade them after a successful login.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os

logger = logging.getLogger("supremeai.gateway.password_hashing")

SCHEME = "scrypt"
SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SALT_BYTES = 16
_MAX_N = 2 ** 20
_MAX_R = 32
_MAX_P = 16


def hash_password(password: str) -> str:
    """Hash a password with scrypt and a fresh random salt."""
    salt = os.urandom(SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"{SCHEME}${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def _verify_legacy(password: str, salt: str, digest: str) -> bool:
    expected = hashlib.sha256(f"{salt}:{password}".encode()).hexdigest()
    return hmac.compare_digest(expected, digest)


def verify_password(password: str, stored: str) -> bool:
    """Constant-time verification of a stored scrypt or legacy hash."""
    if not stored or not isinstance(stored, str):
        return False
    parts = stored.split("$")
    if parts[0] == SCHEME and len(parts) == 6:
        try:
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            salt = bytes.fromhex(parts[4])
            expected = bytes.fromhex(parts[5])
        except (ValueError, TypeError) as exc:
            logger.debug("Malformed scrypt hash ignored (%s)", type(exc).__name__)
            return False
        if not salt or not expected or not (1 < n <= _MAX_N) or not (0 < r <= _MAX_R) or not (0 < p <= _MAX_P):
            return False
        try:
            actual = hashlib.scrypt(
                password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected)
            )
        except (ValueError, TypeError) as exc:
            logger.debug("scrypt verification failed (%s)", type(exc).__name__)
            return False
        return hmac.compare_digest(actual, expected)
    if len(parts) == 2:
        return _verify_legacy(password, parts[0], parts[1])
    return False


def needs_rehash(stored: str) -> bool:
    """True when a verified hash uses legacy or weaker parameters."""
    if not stored or not isinstance(stored, str):
        return True
    parts = stored.split("$")
    if parts[0] != SCHEME or len(parts) != 6:
        return True
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        digest = bytes.fromhex(parts[5])
    except (ValueError, TypeError) as exc:
        logger.debug("Malformed password hash marked for rehash (%s)", type(exc).__name__)
        return True
    return (n, r, p, len(salt), len(digest)) != (
        SCRYPT_N, SCRYPT_R, SCRYPT_P, SALT_BYTES, SCRYPT_DKLEN
    )

"""
service/keygen.py — Sovereign SupremeAI Key Generator & Cryptographic Verifier.

Key features:
- Generates authenticated client API keys (e.g. sk-supreme-studio-tier1-<rand>-<sig>).
- HMAC-SHA256 signature verification plus durable state checks for managed sessions/API keys.
- Fail-closed security: Requires SUPREMEAI_MASTER_KEY or API_KEY_SIGNING_SECRET in vault/env.
- Full 32-byte (64-hex) HMAC-SHA256 signature (zero 12-hex truncation).
- Supports CLI issuance: python -m service.keygen --client "studio" --quota "unlimited"
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import re
import secrets
import sys
import time


def get_signing_secret() -> str:
    # বাংলা মন্তব্য (#3223 / upstream UB-120): প্রতিটি প্রার্থী .strip() — হোয়াইটস্পেস-মাত্র
    # মান (যেমন JWT_SECRET="   ") আগে সত্য হয়ে সেই স্পেস দিয়েই HMAC সাইন করত;
    # এখন খালি-ধরা পড়লে পরের উৎসে যায়, কেউ না থাকলে fail-closed।
    for name in ("SUPREMEAI_MASTER_KEY", "API_KEY_SIGNING_SECRET", "JWT_SECRET"):
        secret = (os.getenv(name) or "").strip()
        if secret:
            return secret
    raise RuntimeError(
        "CRITICAL: SUPREMEAI_MASTER_KEY or API_KEY_SIGNING_SECRET is missing. "
        "Fail-closed: Refusing to sign or verify API keys without vault secret."
    )


def generate_key(
    client_name: str = "client", quota: str = "standard", ttl_seconds: int | None = None
) -> str:
    """Generate an HMAC-signed Gateway key with an optional enforced expiry.

    When ``ttl_seconds`` is set, the unix expiry is included in the signed
    payload. User sessions and database-managed API keys additionally require a
    live server-side record; only non-account legacy machine keys retain the
    three-segment, stateless form.
    """
    # বাংলা মন্তব্য: canonical account UUID কখনো truncate নয়; generic client-এর ২০-char cap অপরিবর্তিত।
    limit = 40 if re.fullmatch(r"usr-[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}", client_name) else 20
    clean_name = "".join(c for c in client_name if c.isalnum() or c in "-_")[:limit] or "client"
    clean_quota = "".join(c for c in quota if c.isalnum() or c in "-_")[:15] or "standard"
    random_entropy = secrets.token_hex(16)

    payload = f"{clean_name}.{clean_quota}.{random_entropy}"
    if ttl_seconds is not None:
        if type(ttl_seconds) is not int or ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be a positive integer")
        payload = f"{payload}.{int(time.time()) + ttl_seconds}"
    signing_material = get_signing_secret()

    signature = hmac.new(
        signing_material.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()

    return f"sk-supreme-{payload}-{signature}"


def _is_production_environment() -> bool:
    return any(
        os.getenv(name, "").strip().lower() in {"production", "prod", "staging"}
        for name in ("ENV", "ENVIRONMENT", "SUPREMEAI_ENV", "APP_ENV")
    )


def _requires_server_record(client_name: str) -> str | None:
    if client_name == "api-key":
        return "api-key"
    if client_name in {"admin", "studio-admin", "usr-admin-primary"} or client_name.startswith("usr-"):
        return "session"
    return None


def verify_key(key: str, *, check_server_state: bool = True) -> dict | None:
    """Verify signature, expiry, and server state for managed account/API keys."""
    if not key or not key.startswith("sk-supreme-"):
        return None

    raw = key[len("sk-supreme-"):]
    parts = raw.rsplit("-", 1)
    if len(parts) != 2:
        return None

    payload, provided_signature = parts
    payload_parts = payload.split(".")
    if len(payload_parts) not in (3, 4):
        return None

    client_name, quota, random_entropy = payload_parts[0], payload_parts[1], payload_parts[2]
    exp_claim = payload_parts[3] if len(payload_parts) == 4 else None
    try:
        signing_material = get_signing_secret()
    except RuntimeError:
        return None

    full_sig = hmac.new(
        signing_material.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()

    # Only full HMAC-SHA256 signatures are accepted. Short legacy tags are
    # intentionally rejected: a 48-bit MAC is not sufficient for production
    # API-key authentication and must be rotated before re-enabling access.
    is_valid = len(provided_signature) == len(full_sig) and hmac.compare_digest(
        provided_signature, full_sig
    )

    # Expiry enforcement: a key carrying an .exp claim (guest trial tokens)
    # fails closed once the embedded unix timestamp is in the past.
    if is_valid and exp_claim is not None:
        try:
            if int(exp_claim) <= int(time.time()):
                return None
        except (TypeError, ValueError):
            return None

    registry_kind = _requires_server_record(client_name) if is_valid else None
    api_key_auth: dict | None = None
    if check_server_state and registry_kind:
        # Managed API keys always require a durable row. Account-session tokens
        # without an expiry are accepted only in explicit non-production legacy
        # mode, giving deployed clients a bounded re-login path after rollout.
        if exp_claim is None:
            if registry_kind == "api-key" or _is_production_environment():
                return None
        else:
            try:
                try:
                    from . import user_store_security as storage_security
                except ImportError:  # pragma: no cover - flat deploy layout
                    from service import user_store_security as storage_security  # type: ignore[no-redef]
                if registry_kind == "api-key":
                    api_key_auth = storage_security.api_key_auth_record(random_entropy, key)
                    active = api_key_auth is not None
                else:
                    active = storage_security.gateway_session_is_active(random_entropy, key)
            except Exception:
                # Database errors never turn an unknown/revoked token into access.
                return None
            if not active:
                return None

    if is_valid:
        meta = {
            "valid": True,
            "client": client_name,
            "quota": quota,
            "entropy": random_entropy,
            "key": key,
        }
        if exp_claim is not None:
            meta["exp"] = exp_claim
        if api_key_auth is not None:
            # Internal metadata only; endpoint DTOs must never serialize this record.
            meta["api_key_auth"] = api_key_auth
        return meta
    return None


def main():
    parser = argparse.ArgumentParser(description="SupremeAI Key Generator CLI")
    parser.add_argument("--client", default="default-client", help="Client or agent name")
    parser.add_argument("--quota", default="tier-1", help="Quota level or tier description")
    parser.add_argument("--count", type=int, default=1, help="Number of keys to generate")
    parser.add_argument("--verify", type=str, default="", help="Verify an existing key")

    args = parser.parse_args()

    if args.verify:
        result = verify_key(args.verify)
        if result:
            print(f"[VALID] Client: {result['client']}, Quota: {result['quota']}")
            sys.exit(0)
        else:
            print("[INVALID] Key signature is invalid or forged.")
            sys.exit(1)

    print(f"Generating {args.count} key(s) for client='{args.client}', quota='{args.quota}'...\n")
    for i in range(args.count):
        k = generate_key(args.client, args.quota)
        print(f"  {i+1}: {k}")


if __name__ == "__main__":
    main()

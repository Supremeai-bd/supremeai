"""
browser/persistent_profile.py — per-user persistent login for the Live
Remote Browser (#1998, plan item 1).

Mechanism choice: **encrypted ``storage_state``** rather than a per-user
``user_data_dir``. The recipe sandbox in ``browser_agent.execute_recipe``
launches a FRESH context on every call, so a persistent profile directory
would need a persistent-context launch (bigger lifecycle change);
``storage_state`` hydrates cookies/localStorage into any new context in one
call — and after an HITL pause closes the browser, the resumed run restores
the human's login exactly this way (the two #1998 features compose).

Privacy contract (issue, mandatory):
  * at-rest encryption — state is written ONLY through the existing
    ``ghost_tower.credential_vault.CredentialVault`` (Fernet AES-256, key
    from ``CREDENTIAL_MASTER_KEY`` or the local vault keyfile); plaintext
    never touches disk;
  * per-user separation — one file per sanitized user id under
    ``BROWSER_PROFILE_ROOT`` (default ``~/.supremeai/profiles``); ids are
    slug-validated so ``../`` traversal can never read another user's file;
  * fail-closed — missing/corrupt key or file returns None (caller runs
    logged-out, never crashes, never falls back to plaintext).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger("supremeai.browser.persistent_profile")

__all__ = [
    "profile_root",
    "safe_user_id",
    "profile_dir",
    "state_path",
    "save_storage_state",
    "load_storage_state",
    "persist_context",
    "hydrate_context",
]

_USER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def profile_root() -> Path:
    """Root directory for per-user profile artifacts (env-overridable)."""
    raw = os.getenv("BROWSER_PROFILE_ROOT", "").strip()
    base = raw or os.path.join(os.path.expanduser("~"), ".supremeai", "profiles")
    return Path(base)


def safe_user_id(user_id: str) -> str:
    """Slug a user id for filesystem use — traversal-proof.

    Ids already matching ``[A-Za-z0-9_-]{1,64}`` pass through; anything else
    (emails, uuids with dots, path tricks) becomes a stable ``u-<sha256>``
    slug, so two different users can never collide onto one file via
    sanitization and ``../`` can never escape the root.
    """
    uid = str(user_id or "").strip()
    if _USER_ID_RE.fullmatch(uid):
        return uid
    digest = hashlib.sha256(uid.encode("utf-8")).hexdigest()[:32]
    return f"u-{digest}"


def profile_dir(user_id: str) -> Path:
    """Per-user directory (created on demand by save)."""
    return profile_root() / safe_user_id(user_id)


def state_path(user_id: str) -> Path:
    """Encrypted storage-state file for one user."""
    return profile_dir(user_id) / "storage_state.enc.json"


def _vault(vault: Any | None) -> Any:
    if vault is not None:
        return vault
    try:
        from ghost_tower.credential_vault import CredentialVault  # flat layout
    except ImportError:
        from browser.ghost_tower.credential_vault import CredentialVault  # monorepo
    return CredentialVault()


def save_storage_state(user_id: str, state: dict[str, Any], *, vault: Any | None = None) -> Path:
    """Encrypt + write one user's storage state; returns the file path.

    Always encrypts (CredentialVault/Fernet) — there is deliberately no
    plaintext write path.
    """
    path = state_path(user_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(state, ensure_ascii=False, sort_keys=True)
    path.write_text(_vault(vault).encrypt(blob), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError as exc:  # pragma: no cover — platform-dependent
        logger.debug("persistent_profile: storage state save failed")
        pass
    logger.info("[persistent-profile] saved encrypted state for %s", safe_user_id(user_id))
    return path


def load_storage_state(user_id: str, *, vault: Any | None = None) -> dict[str, Any] | None:
    """Decrypt one user's storage state; None on anything unexpected.

    Fail-closed: missing file, wrong key, tampered ciphertext → None (the
    caller simply starts logged-out; it never sees partial plaintext).
    """
    path = state_path(user_id)
    if not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8")
        state = json.loads(_vault(vault).decrypt(raw))
        if not isinstance(state, dict):
            raise ValueError("storage state is not a JSON object")
        return state
    except Exception as exc:  # noqa: BLE001 — fail-closed by contract
        logger.warning(
            "[persistent-profile] state for %s unreadable (%s) — starting logged-out",
            safe_user_id(user_id),
            type(exc).__name__,
        )
        return None


async def persist_context(context: Any, user_id: str, *, vault: Any | None = None) -> Path | None:
    """Capture a live context's storage state and save it encrypted.

    Returns None when the context exposes no storage_state (honest no-op —
    never fabricates an empty state over a real one).
    """
    getter = getattr(context, "storage_state", None)
    if not callable(getter):
        return None
    state = getter()
    if hasattr(state, "__await__"):
        state = await state
    if not isinstance(state, dict):
        return None
    return save_storage_state(user_id, state, vault=vault)


def _local_storage_init_script(state: dict[str, Any]) -> str | None:
    """Create a one-time, origin-scoped Playwright init script from storage_state."""
    entries: list[list[Any]] = []
    raw_origins = state.get("origins")
    if not isinstance(raw_origins, list):
        return None
    for item in raw_origins:
        if not isinstance(item, dict):
            continue
        origin = item.get("origin")
        if not isinstance(origin, str) or len(origin) > 512:
            continue
        try:
            parsed = urlsplit(origin)
            parsed.port  # force validation of a malformed explicit port
            # Playwright storage_state origins are origin-only; reject path, credentials,
            # opaque schemes and malformed hostnames before putting anything into JS.
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path
                or parsed.query
                or parsed.fragment
            ):
                continue
        except ValueError as exc:
            logger.debug("persistent_profile: local-storage init line skipped")
            continue
        raw_values = item.get("localStorage")
        if not isinstance(raw_values, list):
            continue
        pairs: list[list[str]] = []
        for pair in raw_values:
            if not isinstance(pair, dict):
                continue
            name, value = pair.get("name"), pair.get("value")
            if isinstance(name, str) and isinstance(value, str):
                pairs.append([name, value])
        if pairs:
            entries.append([origin, pairs])
    if not entries:
        return None
    stores_json = json.dumps(entries, ensure_ascii=True, separators=(",", ":"))
    return (
        "(() => {"
        f"const stores = new Map({stores_json});"
        "try {"
        "const marker = '__supremeai_profile_hydrated_v1';"
        "if (sessionStorage.getItem(marker) !== '1') {"
        "for (const [key, value] of (stores.get(window.location.origin) || [])) {"
        "window.localStorage.setItem(key, value);"
        "}"
        "sessionStorage.setItem(marker, '1');"
        "}"
        "} catch (_) {}"
        "})();"
    )


async def hydrate_context(context: Any, user_id: str, *, vault: Any | None = None) -> bool:
    """Load + apply encrypted cookies and origin-scoped localStorage to a fresh context."""
    state = load_storage_state(user_id, vault=vault)
    if not state:
        return False
    hydrated = False
    cookies = state.get("cookies")
    if isinstance(cookies, list) and cookies:
        result = context.add_cookies(cookies)
        if hasattr(result, "__await__"):
            await result
        hydrated = True
    script = _local_storage_init_script(state)
    add_init_script = getattr(context, "add_init_script", None)
    if script and callable(add_init_script):
        try:
            result = add_init_script(script)
            if hasattr(result, "__await__"):
                await result
            hydrated = True
        except Exception as exc:  # noqa: BLE001 — cookie restore remains useful
            logger.warning(
                "[persistent-profile] localStorage hydrate unavailable (%s)",
                type(exc).__name__,
            )
    return hydrated

"""Storage-path security guards shared by Gateway SQLite stores.

বাংলা মন্তব্য: এটি একটি leaf module — ``storage.py`` ও
``user_store_security.py`` উভয়ই এখান থেকে import করে, কিন্তু এই মডিউল
কোনো গেটওয়ে স্টোরে ইমপোর্ট করে না। ফলে storage ↔ user_store_security
import cycle টিকে যায় (architecture_gap_baseline-এর ২-module SCC)।
"""

from __future__ import annotations

import os
import tempfile


def _is_production_storage_env() -> bool:
    """Share one production-mode check across every Gateway SQLite store."""
    return any(
        os.getenv(name, "").strip().lower() in {"production", "prod", "staging"}
        for name in ("ENV", "ENVIRONMENT", "SUPREMEAI_ENV", "APP_ENV")
    )


def _assert_production_storage_path(
    path: str, *, explicitly_configured: bool | None = None
) -> None:
    """Fail closed unless production SQLite uses an explicitly provisioned path."""
    if not _is_production_storage_env():
        return
    if explicitly_configured is None:
        explicitly_configured = bool(
            os.getenv("SUPREMEAI_DB_PATH", "").strip()
            or os.getenv("SUPREMEAI_DATA_DIR", "").strip()
        )
    if not explicitly_configured:
        raise RuntimeError(
            "Production Gateway SQLite requires an operator-provisioned durable path; "
            "configure SUPREMEAI_DB_PATH or SUPREMEAI_DATA_DIR."
        )

    resolved = os.path.realpath(path)
    temporary_roots = {
        os.path.realpath(tempfile.gettempdir()),
        os.path.realpath("/tmp"),
        os.path.realpath("/var/tmp"),
        os.path.realpath("/dev/shm"),
    }
    for temp_root in temporary_roots:
        try:
            is_temporary = os.path.commonpath((temp_root, resolved)) == temp_root
        except ValueError:
            is_temporary = False
        if is_temporary:
            raise RuntimeError(
                "Production Gateway SQLite cannot use ephemeral temporary storage; "
                "provision durable storage and configure its path explicitly."
            )

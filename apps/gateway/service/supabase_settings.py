"""Single runtime reader of the gateway's Supabase REST settings.

বাংলা মন্তব্য (scattered-env ratchet): gateway আলাদা ইমেজ (core import করে না), তাই
core/utils/environment.py-এর সমতুল্য এখানে। আগে context_compiler, passkey_store,
studio_data, sync_hub, user_memory_engine প্রত্যেকে আলাদা করে os.getenv("SUPABASE_URL")
পড়ত। কল-টাইমে পড়া হয় (cache নয়)। গার্ড: scripts/ci/check_config_control_plane.py।
"""

from __future__ import annotations

import os


def supabase_url() -> str:
    """Canonical ``SUPABASE_URL``: whitespace-stripped, no trailing ``/``, ``""`` when unset."""
    return (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")


def supabase_service_key() -> str:
    """Service-role key (``SUPABASE_SERVICE_ROLE_KEY``, legacy ``SUPABASE_SERVICE_KEY``) or ``""``."""
    return (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_SERVICE_KEY") or "").strip()

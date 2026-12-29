"""
পরিবেশ সনাক্তকরণ ইউটিলিটি — টেস্ট এনভায়রনমেন্ট চেক এবং অ্যাডমিন অথেন্টিকেশন
যাচাইয়ের জন্য একক উৎস (single source of truth)।

আগে প্রতিটি মডিউলে `"pytest" in sys.modules or os.getenv("ENV") == "test"` এবং
`os.getenv("ADMIN_AUTHORIZED", "false").lower() == "true"` বারবার লেখা হতো।
এখন এই শেয়ার্ড ফাংশনগুলো ব্যবহার করলে কোড DRY এবং রক্ষণাবেক্ষণযোগ্য হবে।
"""

import os
import sys

from core.config import settings

# Dual-namespace self-alias: `core.<mod>` and `<mod>` must be one module object.
sys.modules.setdefault("utils.environment", sys.modules[__name__])
sys.modules.setdefault("core.utils.environment", sys.modules[__name__])
_parent_pkg = sys.modules.get("utils") or sys.modules.get("core.utils")
if _parent_pkg is not None:
    sys.modules.setdefault("utils", _parent_pkg)
    sys.modules.setdefault("core.utils", _parent_pkg)



def is_test_environment() -> bool:
    """বর্তমান প্রসেসটি টেস্ট এনভায়রনমেন্টে চলছে কিনা তা যাচাই করে।

    প্রোডাকশন বা স্টেজিং এনভায়রনমেন্ট হলে সরাসরি False রিটার্ন করবে।
    অন্যথায় pytest লোডেড থাকলে True রিটার্ন করে।
    """
    if os.getenv("ENV", "").lower() in {"production", "staging"}:
        return False
    return "pytest" in sys.modules or os.getenv("TESTING", "").lower() in {
        "1",
        "true",
        "yes",
    }


def is_admin_authorized() -> bool:
    """অ্যাডমিন অপারেশনের অনুমোদন আছে কিনা তা যাচাই করে।

    ADMIN_AUTHORIZED এনভায়রনমেন্ট ভ্যারিয়েবলের ভিত্তিতে সিদ্ধান্ত নেয়।
    """
    if "ADMIN_AUTHORIZED" in os.environ:
        return os.environ.get("ADMIN_AUTHORIZED", "").strip().lower() in ("true", "1", "yes")
    return bool(getattr(settings, "admin_authorized", False))


def is_autofix_authorized() -> bool:
    """স্বয়ংক্রিয় ফিক্স অপারেশনের অনুমোদন আছে কিনা তা যাচাই করে।

    AUTOFIX_AUTHORIZED এনভায়রনমেন্ট ভ্যারিয়েবলের ভিত্তিতে সিদ্ধান্ত নেয়।
    """
    if "AUTOFIX_AUTHORIZED" in os.environ:
        return os.environ.get("AUTOFIX_AUTHORIZED", "").strip().lower() in ("true", "1", "yes")
    return bool(getattr(settings, "autofix_authorized", False))


# বাংলা মন্তব্য (scattered-env ratchet): SUPABASE_URL-এর একমাত্র রানটাইম পাঠক। আগে ৯টা মডিউল
# আলাদা করে os.getenv("SUPABASE_URL") পড়ত, কেউ strip করত কেউ করত না। এখন এক নিয়ম; কল-টাইমে
# পড়া হয় (cache নয়), তাই টেস্টের monkeypatch.setenv আগের মতোই কাজ করে।
# গার্ড: ops/ci/check_config_control_plane.py (core/ ও gateway/-এ সরাসরি পাঠ = 0)।
def supabase_url() -> str:
    """Canonical ``SUPABASE_URL``: whitespace-stripped, no trailing ``/``, ``""`` when unset."""
    return (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")


def supabase_service_key() -> str:
    """Service-role key (``SUPABASE_SERVICE_ROLE_KEY``, legacy ``SUPABASE_SERVICE_KEY``) or ``""``."""
    return (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_SERVICE_KEY") or "").strip()


# বাংলা (scattered-env ratchet, 2026-12-29): DATABASE_URL-এর canonical fallback পাঠক।
# caps শুধুমাত্র shrink হয়; নতুন সরাসরি os.environ["DATABASE_URL"] পাঠ গার্ড ধরবে —
# নতুন কল-সাইট এই accessor ব্যবহার করবে।
def database_url() -> str:
    """Direct ``DATABASE_URL`` fallback (Render provisions it outside the pooler), ``""`` when unset."""
    return os.environ.get("DATABASE_URL", "")

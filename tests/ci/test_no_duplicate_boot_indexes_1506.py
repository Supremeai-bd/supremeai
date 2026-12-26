"""#1506 regression: boot-time DDL must not re-create indexes dropped as duplicates.

বাংলা মন্তব্য: 20261203_drop_duplicate_indexes_1506.sql প্রোড থেকে হুবহু-ডুপ্লিকেট index
মুছেছে। Boot DDL (প্রতিটা deploy-এ চলে) যদি পুরনো নাম আবার বানায়, তাহলে ডুপ্লিকেট ফিরে আসবে।
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MIGRATION = REPO / "apps/core/database/migrations/20261203_drop_duplicate_indexes_1506.sql"

# Runtime (non-migration) files that run CREATE INDEX at boot against Postgres.
BOOT_DDL_FILES = [
    REPO / "apps/core/startup/api_key_tables.py",
    REPO / "apps/core/database/supabase_client.py",
    # বাংলা: SupabaseDB-এর boot DDL এই তিন ডেটা-মডিউলে সরানো হয়েছে — বাদ দিলে চেকটা নীরবে অকেজো হতো।
    REPO / "apps/core/database/supabase_ddl_platform.py",
    REPO / "apps/core/database/supabase_ddl_agents.py",
    REPO / "apps/core/database/supabase_ddl_learning.py",
]


def _dropped_names() -> set[str]:
    text = MIGRATION.read_text(encoding="utf-8")
    return set(re.findall(r"\('([a-z0-9_]+)',\s+'[a-z0-9_]+',\s+(?:true|false)\)", text))


def test_migration_lists_expected_pairs():
    names = _dropped_names()
    assert len(names) == 22
    # Canonical keepers are never in the drop list.
    for keeper in (
        "ix_ai_memory_embedding_hnsw",
        "ix_ai_memory_created_at_desc",
        "ix_ai_memory_user_task",
        "api_keys_key_hash_key",
        "ix_automation_executions_event_id",
    ):
        assert keeper not in names


def test_migration_is_guarded():
    text = MIGRATION.read_text(encoding="utf-8")
    assert "keeper % missing" in text
    assert "definition differs" in text
    assert "DROP INDEX public.%I" in text
    assert "DROP INDEX IF" not in text.upper().replace("DROP INDEX PUBLIC", "")


def test_boot_ddl_does_not_recreate_dropped_indexes():
    dropped = _dropped_names()
    offenders = []
    for path in BOOT_DDL_FILES:
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            m = re.search(r"CREATE\s+(?:UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\s+([a-z0-9_]+)", line, re.I)
            if m and m.group(1) in dropped:
                offenders.append(f"{path.relative_to(REPO)}:{lineno} {m.group(1)}")
    assert not offenders, offenders


def test_every_supabase_ddl_module_is_scanned():
    # বাংলা: নতুন DDL ডেটা-মডিউল যোগ হলে তালিকায় না তুললে উপরের চেক নীরবে অকেজো হতো।
    ddl_modules = set((REPO / "apps/core/database").glob("supabase_ddl_*.py"))
    assert ddl_modules, "SupabaseDB boot DDL modules not found — update BOOT_DDL_FILES"
    assert ddl_modules <= set(BOOT_DDL_FILES), sorted(str(p) for p in ddl_modules - set(BOOT_DDL_FILES))

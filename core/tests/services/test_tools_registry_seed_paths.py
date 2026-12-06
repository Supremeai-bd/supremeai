"""tools_registry seed-এর প্রতিটা file_path আসল ফাইল কিনা — #1748।

বাংলা: live tools_registry-র 39টা row-এর 32টা "tools/<x>.py" দেখাত, অথচ ফাইলগুলো
core/tools/<group>/-এ সরে গিয়েছিল। seed script import না করে (সেটা DB client টানে)
AST দিয়ে TOOLS পড়া হয়, যাতে test সবসময় offline চলে।
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SEED = REPO_ROOT / "core" / "scripts" / "seed_tools_registry.py"
MIGRATION = (
    REPO_ROOT / "core" / "database" / "migrations" / "20261209_tools_registry_file_paths.sql"
)


def _seed_tools() -> dict[str, str]:
    tree = ast.parse(SEED.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "TOOLS":
            return {elt.elts[0].value: elt.elts[2].value for elt in node.value.elts}
    raise AssertionError("TOOLS not found in seed_tools_registry.py")


def test_every_seed_file_path_exists():
    tools = _seed_tools()
    assert tools, "seed has no tools"
    missing = {tid: path for tid, path in tools.items() if not (REPO_ROOT / path).is_file()}
    assert not missing, f"seed file_path points at missing files: {missing}"


def test_seed_paths_are_repo_relative():
    for tid, path in _seed_tools().items():
        assert path.startswith(("core/", "browser/", "gateway/")), (tid, path)


def test_migration_matches_seed():
    rows = re.findall(
        r"\('([\w-]+)', '([^']+)', '([^']+)'\)", MIGRATION.read_text(encoding="utf-8")
    )
    assert rows, "no VALUES rows parsed from migration"
    migrated = {tid: new for tid, _old, new in rows}
    assert migrated == _seed_tools()


def test_migration_is_admin_safe_and_idempotent():
    sql = MIGRATION.read_text(encoding="utf-8")
    # শুধু পুরনো seed মান থাকলেই বদলায় — admin-এর হাতে-বদলানো path অক্ষত থাকে।
    assert "AND t.file_path = m.old_path" in sql
    assert "DELETE" not in sql.upper()
    assert "BEGIN" not in sql.upper().split()

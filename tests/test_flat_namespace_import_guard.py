"""Flat-deploy namespace guard (#3244) — `apps/core` রানটাইম কখনো `apps.`-নেমস্পেসে import করবে না।

বাংলা মন্তব্য: গেটওয়ে ও core ডকার-ইমেজ flat — `apps/core/ → /app/core/`, `apps/gateway/ → /app/gateway/`；
ইমেজে কোনো `apps` প্যাকেজ নেই। রেপো চেকআউটে (`pytest.ini`: pythonpath = . apps apps/core) `apps.core.…`
import চলে, কিন্তু প্রোডাকশনে একই লাইন `ModuleNotFoundError: No module named 'apps'` — ২০২৬-১২-৩১-এ
`core/configuration/config_classification.py` এভাবে পুরো import-chain ভেঙে চ্যাট ৫০০ করেছিল।

দুই স্তরের গার্ড (Rule 17 — ভুল থেকে সিস্টেমিক প্রতিরোধ):
  ১) AST-স্ক্যান: `apps/core` রানটাইম (non-test) কোডে `from apps.…` / `import apps` সম্পূর্ণ নিষিদ্ধ।
  ২) Flat-layout বুট-স্মোক: repo-root ও `apps/` sys.path-এ **না রেখে** শুধু `apps/core` দিয়ে আসল
     ইন্টারপ্রেটারে আগে-ভাঙা মডিউলগুলো import করা হয় — প্রোডাকশন-ইমেজের অবস্থা যথাযথ অনুকরণ।
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "apps" / "core"

# বাংলা: এগুলোই #3244-এ প্রোডাকশনে ভেঙেছিল / ভাঙার পথে ছিল — flat ইমেজে অবশ্যই importable হতে হবে。
FLAT_IMPORT_SMOKE_MODULES = (
    "core.configuration.config_classification",
    "core.utils.lazy_loader",
    "core.observability.attr_policy",
)


def _runtime_modules() -> list[Path]:
    return [
        path
        for path in CORE.rglob("*.py")
        if path.is_file() and "tests" not in path.relative_to(CORE).parts
    ]


def _apps_namespace_imports(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module == "apps" or node.module.startswith("apps."):
                hits.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "apps" or alias.name.startswith("apps."):
                    hits.append((node.lineno, alias.name))
    return hits


def test_core_runtime_never_imports_through_apps_namespace() -> None:
    offenders = {
        str(path.relative_to(ROOT)): hits
        for path in _runtime_modules()
        if (hits := _apps_namespace_imports(path))
    }
    assert not offenders, (
        "apps/core রানটাইম `apps.`-নেমস্পেসে import করছে — ডকার-ইমেজ flat (`/app/core`), "
        "তাই এটি প্রোডাকশনে ModuleNotFoundError হয় (#3244)। flat `core.…` ব্যবহার করুন: "
        f"{offenders}"
    )


def test_previously_broken_modules_import_in_flat_layout(tmp_path: Path) -> None:
    # বাংলা: Docker-ইমেজের `/app` ≙ রেপোর `apps/` (সেখানেই core/, gateway/ থাকে)। তাই PYTHONPATH = শুধু apps/,
    # cwd = খালি tmp ডিরেক্টরি — repo-root কোথাও sys.path-এ নেই, ফলে `apps` প্যাকেজ importable নয় (যাচাই করা হয়)।
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "PYTHONSAFEPATH"}
    }
    env["PYTHONPATH"] = str(ROOT / "apps")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    code = (
        "import importlib, sys\n"
        "try:\n"
        "    import apps  # noqa: F401 — থাকলে সিমুলেশন ভুল (repo-root লিক)\n"
        "    raise SystemExit('SIMULATION_INVALID: apps package is importable')\n"
        "except ModuleNotFoundError:\n"
        "    pass\n"
        "for m in " + repr(list(FLAT_IMPORT_SMOKE_MODULES)) + ":\n"
        "    importlib.import_module(m)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, (
        f"flat লেআউটে import ব্যর্থ (প্রোডাকশন-ইমেজের অবস্থা):\n{proc.stderr[-1500:]}"
    )

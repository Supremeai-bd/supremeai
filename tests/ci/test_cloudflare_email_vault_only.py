"""CF account emails come from vault/env only — never a hardcoded personal address.

ops/security/repair_and_federate_cloudflare.py used to fall back to five personal
mailbox addresses (os.getenv(NAME, "<address>")) and printed them in its run log.
"""

from __future__ import annotations

import ast
import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops" / "security" / "repair_and_federate_cloudflare.py"
EMAIL_VARS = [f"CLOUDFLARE_{p}EMAIL" for p in ("", "SECONDARY_", "TERTIARY_", "QUATERNARY_", "QUINARY_")]


@pytest.mark.tier1
def test_no_email_literal_or_getenv_default_in_the_federation_script():
    src = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", src), "email literal in script"
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "getenv":
            name = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else ""
            if name in EMAIL_VARS:
                assert len(node.args) == 1 and not node.keywords, f"{name} must not have a default"


@pytest.mark.tier1
def test_missing_email_skips_live_calls_and_never_logs_an_address(monkeypatch, capsys):
    for var in EMAIL_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CLOUDFLARE_GLOBAL_API_KEY", "synthetic-not-a-key")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "0" * 32)
    spec = importlib.util.spec_from_file_location("repair_cf_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]

    def no_network(*_a, **_k):
        raise AssertionError("no Cloudflare call may happen without an account email")

    monkeypatch.setattr(mod, "cf_api_request", no_network)
    mod.main()
    out = capsys.readouterr().out
    assert "@" not in out
    assert "account email for primary not present" in out


@pytest.mark.tier1
def test_email_vars_are_classified_as_vault_secrets():
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location(
        "cfg_cls_under_test", ROOT / "apps" / "core" / "configuration" / "config_classification.py"
    )  # #2199: config family moved
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    for var in EMAIL_VARS:
        entry = mod.BY_NAME[var]
        assert mod.ConfigClass.SECRET in entry.classes
        assert mod.ConfigSource.VAULT in entry.sources

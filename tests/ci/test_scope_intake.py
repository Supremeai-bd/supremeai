"""scope_intake (B3): scope তৈরি, validate, file/branch enforcement."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/scope_intake.py"


def _load():
    spec = importlib.util.spec_from_file_location("scope_intake_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


scope_mod = _load()


def _scope(**kw):
    base = dict(task="fix webhook", targets=["ops/ci/webhook*", "tests/**"],
                branches=["feature/**"], credentials=["SUPABASE_URL"],
                agent_id="arena-2")
    base.update(kw)
    return scope_mod.new_scope(**base)


def test_new_scope_defaults():
    s = _scope()
    assert s["schema"] == 1 and s["agent_id"] == "arena-2"
    assert s["targets"][0] == {"glob": "ops/ci/webhook*", "reason": ""}
    assert scope_mod.validate_scope(s) == []


def test_validate_catches_bad_credential_and_empty_targets():
    s = _scope(credentials=["supabase-url-with-dashes", "KEY=secretvalue"])
    errors = scope_mod.validate_scope(s)
    assert any("credential" in e for e in errors)
    s2 = _scope(targets=[])
    assert any("targets" in e for e in scope_mod.validate_scope(s2))


def test_validate_expired_scope():
    s = _scope()
    s["expires_at"] = "2000-01-01T00:00:00Z"
    assert any("expired" in e for e in scope_mod.validate_scope(s))


def test_check_files_and_branch():
    s = _scope()
    ok = scope_mod.check_scope(s, ["ops/ci/webhook_retry.py", "tests/ci/test_webhook.py"],
                               "feature/webhook-retry")
    assert ok["ok"] is True and ok["violations"] == []
    bad = scope_mod.check_scope(s, ["apps/core/main.py"], "main")
    assert bad["ok"] is False
    assert any("outside declared targets" in v for v in bad["violations"])
    assert any("outside declared branches" in v for v in bad["violations"])


def test_cli_init_check_roundtrip(tmp_path, capsys):
    out = tmp_path / "scope.json"
    assert scope_mod.main(["init", "--task", "fix webhook",
                           "--target", "ops/ci/webhook*",
                           "--out", str(out), "--write"]) == 0
    assert out.exists()
    capsys.readouterr()
    args = ["check", "--scope", str(out), "--branch", "feature/x",
            "--files", "ops/ci/webhook_a.py", "--json"]
    assert scope_mod.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    args[args.index("feature/x")] = "main"
    assert scope_mod.main(args) == 1
    capsys.readouterr()
    assert scope_mod.main(["validate", "--scope", str(out)]) == 0
    assert scope_mod.main(["validate", "--scope", str(tmp_path / "nope.json")]) == 2

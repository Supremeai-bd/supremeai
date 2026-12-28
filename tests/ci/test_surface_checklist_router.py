"""surface_checklist_router (B6): deterministic path → checklist routing."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops/ci/surface_checklist_router.py"


def _load():
    spec = importlib.util.spec_from_file_location("surface_router_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


router = _load()

CHECKLIST = """# Defensive Audit Checklist (own-code review)

## Universal evidence rules (সব class-এর আগে)
- Universal gate one
- Universal gate two

## Per-class gates

### Authentication / OAuth / JWT
- Check token expiry handling here
- Check refresh rotation here
- Extra auth bullet three
- Extra auth bullet four
- Extra auth bullet five

### SSRF (Server-Side Request Forgery)
- Validate outbound URL allowlist

### Secrets Handling
- No secret in logs
"""

POLICY = {
    "max_classes": 4,
    "excerpt_bullets": 2,
    "rules": [
        {"class": "secrets", "heading": "Secrets Handling",
         "match_substrings": ["secret"], "match_globs": []},
        {"class": "oauth", "heading": "Authentication / OAuth / JWT",
         "match_substrings": ["oauth", "/auth/"], "match_globs": ["**/auth/**"]},
        {"class": "ssrf", "heading": "SSRF (Server-Side Request Forgery)",
         "match_substrings": ["webhook"], "match_globs": []},
    ],
}


def _fake_root(tmp_path: Path) -> Path:
    (tmp_path / "ops/ci").mkdir(parents=True)
    (tmp_path / "ops/ci/surface_routing_policy.json").write_text(
        json.dumps(POLICY), encoding="utf-8")
    (tmp_path / "docs/security").mkdir(parents=True)
    (tmp_path / "docs/security/defensive-audit-checklist.md").write_text(
        CHECKLIST, encoding="utf-8")
    return tmp_path


def test_route_oauth_and_excerpt_cap(tmp_path):
    root = _fake_root(tmp_path)
    routed = router.route_files(["apps/core/auth/session.py", "docs/x.md"], root)
    classes = [m["class"] for m in routed["matches"]]
    assert classes == ["oauth"]
    match = routed["matches"][0]
    assert match["files"] == ["apps/core/auth/session.py"]
    # excerpt_bullets=2 → শুধু প্রথম ২টি gate লাইন
    assert match["excerpt"] == ["- Check token expiry handling here",
                                "- Check refresh rotation here"]
    assert routed["universal"] == ["- Universal gate one", "- Universal gate two"]


def test_route_priority_and_no_match(tmp_path):
    root = _fake_root(tmp_path)
    routed = router.route_files(
        ["ops/webhook_handler.py", "ops/secret_loader.py", "README.md"], root)
    assert [m["class"] for m in routed["matches"]] == ["secrets", "ssrf"]
    none = router.route_files(["docs/only.md", "CHANGELOG.md"], root)
    assert none["matches"] == []


def test_missing_policy_and_doc_graceful(tmp_path):
    routed = router.route_files(["apps/core/auth/x.py"], tmp_path)
    assert routed["matches"] == []
    assert router.render_prompt_block(routed) == ""


def test_render_prompt_block_and_md(tmp_path):
    root = _fake_root(tmp_path)
    routed = router.route_files(["apps/core/oauth/callback.py"], root)
    block = router.render_prompt_block(routed)
    assert "Authentication / OAuth / JWT" in block
    assert "Check token expiry" in block
    assert "Deterministic surface checklists" in block
    md = router.render_markdown(routed)
    assert "### Authentication / OAuth / JWT" in md
    assert "No surface checklist matched" in router.render_markdown(
        {"matches": []})


def test_main_json_pure(tmp_path, capsys):
    root = _fake_root(tmp_path)
    assert router.main(["--root", str(root), "--json",
                       "apps/core/auth/session.py"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["matches"][0]["class"] == "oauth"
    assert router.main(["--root", str(root), "--format", "md",
                        "apps/core/auth/session.py"]) == 0
    assert "Routed defensive checklists" in capsys.readouterr().out


def test_real_policy_routes_real_paths():
    routed = router.route_files([
        "infra/mcp-control-plane/src/tools/integrations.tools.ts",
        "apps/core/auth/session.py",
        "docs/runbooks/sop-checklist.md",
    ])
    classes = [m["class"] for m in routed["matches"]]
    assert "oauth" in classes
    assert "api-misconfig" in classes
    # আসল checklist doc থেকে excerpt এসেছে
    oauth = next(m for m in routed["matches"] if m["class"] == "oauth")
    assert oauth["excerpt"], "expected real checklist excerpt lines"

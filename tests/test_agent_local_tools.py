"""Local agent data tools + /reboot-all — fail-closed safety + happy paths.

Network and filesystem are mocked so this is hermetic: ``httpx.AsyncClient`` is
replaced by a fake that delegates to a per-test ``HANDLER``; the JSONL store and
workspace root are redirected to a tmp dir.
"""

import asyncio
import json

import httpx as _httpx
import pytest

from core.tools import agent_tools as at

# ── httpx fakes ──────────────────────────────────────────────────────────────


class _Resp:
    def __init__(self, status=200, text="", json_data=None, headers=None):
        self.status_code = status
        self._text = text
        self._json = json_data
        self.headers = headers or {}

    @property
    def text(self):
        return self._text

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise _httpx.HTTPStatusError("bad", request=None, response=self)


class _Client:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, headers=None, params=None):
        return HANDLER(url, headers, params)

    async def post(self, url, headers=None, params=None, **kwargs):
        return HANDLER(url, headers, params)


HANDLER = None


# ── supabase_query ───────────────────────────────────────────────────────────


def test_supabase_query_rejects_bad_table():
    assert "Refused" in asyncio.run(at.supabase_query("../evil"))
    assert "Refused" in asyncio.run(at.supabase_query(""))


def test_supabase_query_unconfigured(monkeypatch):
    monkeypatch.setattr(at.settings, "supabase_url", "")
    assert "not configured" in asyncio.run(at.supabase_query("tasks"))


def test_supabase_query_happy(monkeypatch):
    monkeypatch.setattr(at.settings, "supabase_url", "https://db.example.com")
    monkeypatch.setenv("SUPABASE_KEY", "k")
    captured = {}

    def handler(url, headers, params):
        captured["url"] = url
        captured["params"] = params
        return _Resp(200, json_data=[{"id": 1, "title": "t"}])

    monkeypatch.setattr(at.httpx, "AsyncClient", _Client)
    import sys

    sys.modules[__name__].HANDLER = handler

    out = asyncio.run(
        at.supabase_query("tasks", columns="id,title", filters={"status": "eq.open"}, limit=5)
    )
    assert captured["url"].endswith("/rest/v1/tasks")
    assert json.loads(out)[0]["id"] == 1


# ── web_fetch ────────────────────────────────────────────────────────────────


def test_web_fetch_rejects_non_http():
    assert "Refused" in asyncio.run(at.web_fetch("ftp://example.com"))


def test_web_fetch_happy(monkeypatch):
    def handler(url, headers, params):
        return _Resp(200, text="hello world")

    import sys

    sys.modules[__name__].HANDLER = handler
    monkeypatch.setattr(at.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(at, "_is_safe_fetch_url", lambda u: u.startswith("https://example.com"))
    assert "hello" in asyncio.run(at.web_fetch("https://example.com"))


def test_web_fetch_blocks_internal_and_redirect_ssrf(monkeypatch):
    dialed = []

    def handler(url, headers, params):
        dialed.append(url)
        if url == "https://example.com/redirect":
            return _Resp(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        return _Resp(200, text="should never reach")

    import sys

    sys.modules[__name__].HANDLER = handler
    monkeypatch.setattr(at.httpx, "AsyncClient", _Client)
    assert "Refused" in asyncio.run(at.web_fetch("http://127.0.0.1:8000/internal"))
    assert "Refused" in asyncio.run(at.web_fetch("http://169.254.169.254/latest/meta-data/"))
    assert dialed == []

    monkeypatch.setattr(
        at,
        "_is_safe_fetch_url",
        lambda u: u.startswith("https://example.com"),
    )
    out = asyncio.run(at.web_fetch("https://example.com/redirect"))
    assert "Refused" in out and "redirect" in out.lower()
    assert dialed == ["https://example.com/redirect"]


# ── file_read / file_write ──────────────────────────────────────────────────


def test_file_write_read(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    assert "Wrote" in asyncio.run(at.file_write("a.txt", "hi"))
    assert asyncio.run(at.file_read("a.txt")) == "hi"


def test_file_refuses_secret_and_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    assert "Refused" in asyncio.run(at.file_write(".env", "x=1"))
    assert "Refused" in asyncio.run(at.file_write("../escape.txt", "x"))


# ── memory ──────────────────────────────────────────────────────────────────


def test_memory_store_recall(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_agent_data_dir", lambda: tmp_path)
    tok = at.CURRENT_TOOL_OWNER.set("tenant-one")
    try:
        asyncio.run(at.memory_store("user likes bangla", tags="lang"))
        out = asyncio.run(at.memory_recall("bangla"))
        assert "user likes bangla" in out
    finally:
        at.CURRENT_TOOL_OWNER.reset(tok)


# ── tasks ───────────────────────────────────────────────────────────────────


def test_task_create_update(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_agent_data_dir", lambda: tmp_path)
    tok = at.CURRENT_TOOL_OWNER.set("tenant-one")
    try:
        created = json.loads(asyncio.run(at.task_create("do x")))
        tid = created["id"]
        upd = asyncio.run(at.task_update(tid, status="done", note="finished"))
        assert "done" in upd
        assert "not found" in asyncio.run(at.task_update("task_nope", status="done"))
    finally:
        at.CURRENT_TOOL_OWNER.reset(tok)


def test_memory_and_tasks_tenant_isolation_and_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_agent_data_dir", lambda: tmp_path)
    for bad_owner in ("", "*"):
        tok = at.CURRENT_TOOL_OWNER.set(bad_owner)
        try:
            assert "Refused" in asyncio.run(at.memory_store("x"))
            assert "Refused" in asyncio.run(at.memory_recall())
            assert "Refused" in asyncio.run(at.task_create("t"))
            assert "Refused" in asyncio.run(at.task_update("task_1", status="done"))
        finally:
            at.CURRENT_TOOL_OWNER.reset(tok)

    tok_a = at.CURRENT_TOOL_OWNER.set("tenant-alpha")
    try:
        asyncio.run(at.memory_store("alpha-secret-token"))
        tid_a = json.loads(asyncio.run(at.task_create("alpha task")))["id"]
    finally:
        at.CURRENT_TOOL_OWNER.reset(tok_a)

    tok_b = at.CURRENT_TOOL_OWNER.set("tenant-bravo")
    try:
        assert asyncio.run(at.memory_recall()) == "No memories found."
        assert "alpha-secret-token" not in asyncio.run(at.memory_recall("alpha"))
        assert "not found" in asyncio.run(at.task_update(tid_a, status="hijacked")).lower()
    finally:
        at.CURRENT_TOOL_OWNER.reset(tok_b)

    tok_a2 = at.CURRENT_TOOL_OWNER.set("tenant-alpha")
    try:
        assert "alpha-secret-token" in asyncio.run(at.memory_recall("alpha"))
        assert "done" in asyncio.run(at.task_update(tid_a, status="done"))
    finally:
        at.CURRENT_TOOL_OWNER.reset(tok_a2)


# ── approval_request ────────────────────────────────────────────────────────


def test_approval_request_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_agent_data_dir", lambda: tmp_path)
    tok = at.CURRENT_TOOL_OWNER.set("tenant-one")
    try:
        out = json.loads(asyncio.run(at.approval_request("delete prod", risk="R5")))
        assert out["status"] == "pending"
        assert "no action" in out["note"].lower()
    finally:
        at.CURRENT_TOOL_OWNER.reset(tok)


# ── /reboot-all (proxy) ─────────────────────────────────────────────────────


def test_reboot_all_restarts_known(monkeypatch):
    from core.api.routes import mcp_tower as mt

    async def _fake_fetch():
        return [{"id": "render-core", "status": "healthy"}]

    monkeypatch.setattr(mt, "_fetch_services", _fake_fetch)

    class _RenderClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **k):
            return _Resp(200, json_data={})

    monkeypatch.setattr(mt.httpx, "AsyncClient", _RenderClient)
    monkeypatch.setenv("RENDER_CORE_SERVICE_ID", "svc_123")
    monkeypatch.setenv("RENDER_API_KEY_1", "key")

    res = asyncio.run(mt.reboot_all({}))
    assert res["total"] >= 1
    assert any(r["serviceId"] == "render-core" for r in res["results"])
    assert any(r["restart_status"] == "accepted" for r in res["results"])


def test_reboot_all_deduplicates_shared_render_id_and_sanitizes_errors(monkeypatch):
    from core.api.routes import mcp_tower as mt

    posted_urls = []

    async def _fake_fetch():
        return [{"id": "render-core", "status": "healthy"}]

    class _RenderClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **k):
            posted_urls.append(url)
            return _Resp(200, json_data={})

    monkeypatch.setattr(mt, "_fetch_services", _fake_fetch)
    monkeypatch.setattr(mt.httpx, "AsyncClient", _RenderClient)
    monkeypatch.setenv("RENDER_CORE_SERVICE_ID", "svc_shared_1")
    monkeypatch.setenv("RENDER_API_KEY_1", "key")

    res = asyncio.run(mt.reboot_all({}))
    assert posted_urls == ["https://api.render.com/v1/services/svc_shared_1/restart"]
    sids = [r["serviceId"] for r in res["results"]]
    assert "render-core" in sids and "render-primary" not in sids

    async def _boom(sid):
        raise RuntimeError("sensitive internal traceback detail")

    monkeypatch.setattr(mt, "_restart_render_service", _boom)
    res_err = asyncio.run(mt.reboot_all({}))
    assert all("sensitive internal" not in json.dumps(r) for r in res_err["results"])


# ── sandbox lane (R1) + allowlist hardening + PR/rollback policy ────────────
# বাংলা (২০২৬-১২-৩০): confined execution lane, key-material deny, oversize cap,
# chat-bridge merge/rollback block, আর নতুন policy mapping-এর level যাচাই।


def test_sandbox_execute_runs_and_scrubs_env(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    monkeypatch.setenv("SUPREMEAI_TEST_CANARY", "must-not-leak")
    monkeypatch.delenv("SUPREMEAI_SANDBOX_LANE_DISABLED", raising=False)
    out = asyncio.run(
        at.sandbox_execute(
            "import os\n"
            "print('sum', 2 + 3)\n"
            "print('LEAK' if os.getenv('SUPREMEAI_TEST_CANARY') else 'env-clean')\n"
        )
    )
    assert "exit_code=0" in out
    assert "sum 5" in out
    assert "env-clean" in out
    assert "must-not-leak" not in out


def test_sandbox_execute_timeout_and_killswitch(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    monkeypatch.delenv("SUPREMEAI_SANDBOX_LANE_DISABLED", raising=False)
    out = asyncio.run(at.sandbox_execute("import time; time.sleep(10)", timeout_s=1))
    assert "timed out" in out
    monkeypatch.setenv("SUPREMEAI_SANDBOX_LANE_DISABLED", "1")
    out2 = asyncio.run(at.sandbox_execute("print(1)"))
    assert "Refused" in out2


def test_sandbox_execute_workspace_write_confined(tmp_path, monkeypatch):
    # workspace-write tier: sandbox root-এর ভেতরে লেখা যায়, guest script root-এ থাকে।
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    monkeypatch.delenv("SUPREMEAI_SANDBOX_LANE_DISABLED", raising=False)
    out = asyncio.run(at.sandbox_execute("open('made.txt', 'w').write('made')"))
    assert "exit_code=0" in out
    assert (tmp_path / ".sandbox-lane" / "made.txt").exists()


def test_sandbox_lane_isolation_label_and_routing(tmp_path, monkeypatch):
    # বাংলা (২০২৬-১২-৩০, plan P1-8): local পথে সৎ isolation= লেবেল; production-এ
    # Docker/cloud অনুপলব্ধ হলে local fallback নয় (operator opt-in ছাড়া);
    # স্পষ্ট provider অনুরোধ অনুপলব্ধ হলে নীরব fallback নয়।
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    monkeypatch.delenv("SUPREMEAI_SANDBOX_LANE_DISABLED", raising=False)
    monkeypatch.delenv("SUPREMEAI_SANDBOX_PROVIDER", raising=False)
    monkeypatch.delenv("SUPREMEAI_SANDBOX_ALLOW_LOCAL_FALLBACK", raising=False)
    monkeypatch.setattr(at, "_sandbox_lane_mode", lambda: "local")
    out = asyncio.run(at.sandbox_execute("print('hi')"))
    assert "isolation=process-local" in out and "exit_code=0" in out

    async def _none(code, timeout_s, mode):
        return None

    monkeypatch.setattr(at, "_sandbox_execute_routed", _none)
    monkeypatch.setattr(at, "_sandbox_lane_mode", lambda: "production")
    refused = asyncio.run(at.sandbox_execute("print('hi')"))
    assert "production sandbox lanes unavailable" in refused
    assert "isolation=" not in refused.splitlines()[0] if refused else True

    # operator opt-in fallback → local runs, honestly labelled
    monkeypatch.setenv("SUPREMEAI_SANDBOX_ALLOW_LOCAL_FALLBACK", "1")
    fallback = asyncio.run(at.sandbox_execute("print('hi2')"))
    assert "isolation=process-local" in fallback and "hi2" in fallback
    monkeypatch.delenv("SUPREMEAI_SANDBOX_ALLOW_LOCAL_FALLBACK", raising=False)

    # explicit provider unavailable → refused (no silent local fallback)
    monkeypatch.setattr(at, "_sandbox_lane_mode", lambda: "docker")
    explicit = asyncio.run(at.sandbox_execute("print('hi')"))
    assert "requested sandbox provider 'docker' is unavailable" in explicit


def test_sandbox_remote_gate_blocks_os_and_firewall():
    # remote/docker dispatch-এর host gate: AST (os import) + shell firewall —
    # local lane-এর চেয়ে কঠোর, cloud পথের সমান।
    assert "blocked by sandbox policy" in (at._sandbox_gate_code("import os\nprint(1)") or "")
    assert "blocked" in (at._sandbox_gate_code("import subprocess; subprocess.run(['rm','-rf','/'])") or "")
    assert at._sandbox_gate_code("print('sum', 2 + 3)") is None


def test_file_write_refuses_key_material_and_oversize(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    for bad in ("certs/server.pem", ".ssh/authorized_keys", "keys/api.key",
                "tls/site.p12", ".aws/credentials", "private_key.txt"):
        assert "Refused" in asyncio.run(at.file_write(bad, "x")), bad
    assert "Refused" in asyncio.run(at.file_write("big.md", "x" * (at._MAX_WRITE_CHARS + 1)))
    assert "Wrote" in asyncio.run(at.file_write("notes/readme.md", "# fine"))


def test_tower_bridge_blocks_merge_and_rollback(tmp_path, monkeypatch):
    # chat-এ approval পথ নেই — merge/rollback bridge-স্তরেই fail-closed refused
    # (DB authz-এর আগেই fragment gate; hermetic)।
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    for tool in ("github.merge_pr", "render.rollback"):
        out = asyncio.run(at.mcp_tower_invoke(tool, {"serviceId": "srv-x"}))
        assert "Refused" in out and "destructive" in out, tool
    # create_pr fragment-এ পড়ে না — DB authz পর্যন্ত যায় (এখানে unavailable DB = refused, কিন্তু অন্য কারণে)।
    out = asyncio.run(at.mcp_tower_invoke("github.create_pr", {"owner": "o", "repo": "r"}))
    assert "destructive" not in out


def test_tower_bridge_delete_file_agent_namespace_exception(tmp_path, monkeypatch):
    # বাংলা (২০২৬-১২-৩০): bridge-এর একমাত্র argument-aware ব্যতিক্রম —
    # agent-namespace branch-এ delete_file fragment gate পেরোয় (Tower টুলের
    # governance-ই আসল গার্ড); foreign/missing branch আগের মতোই fail-closed block।
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    ok = asyncio.run(at.mcp_tower_invoke(
        "github.delete_file", {"branch": "agent/cleanup-1", "path": "old.py"}))
    assert "destructive" not in ok, ok  # authz-এ আটকাবে (DB নেই), fragment-এ নয়
    for args in ({"branch": "release/2026-12"}, {"branch": "main"}, {}, {"branch": "refs/heads/main"}):
        out = asyncio.run(at.mcp_tower_invoke("github.delete_file", args))
        assert "destructive" in out and "blocked by the agent bridge" in out, (args, out)
    # merge এখনো কোনো branch argument-এও ছাড় পায় না
    out = asyncio.run(at.mcp_tower_invoke("github.merge_pr", {"branch": "agent/x"}))
    assert "destructive" in out


def test_tower_bridge_deploy_preview_exception(tmp_path, monkeypatch):
    # বাংলা (২০২৬-১২-৩০, plan P1-6): action.render_deploy dry_run=true preview
    # fragment gate পেরোয় (Tower কিছুই execute করে না); execute-আকৃতির কল
    # (confirm/overrideRequestId/সাধারণ কল) আগের মতোই fail-closed block।
    monkeypatch.setattr(at, "_WORKSPACE_ROOT", tmp_path)
    ok = asyncio.run(at.mcp_tower_invoke(
        "action.render_deploy", {"serviceId": "srv-x", "dry_run": True}))
    assert "destructive" not in ok, ok  # authz-এ আটকাবে (DB নেই), fragment-এ নয়
    ok_alias = asyncio.run(at.mcp_tower_invoke(
        "action_render_deploy", {"serviceId": "srv-x", "dry_run": True}))
    assert "destructive" not in ok_alias, ok_alias
    for args in (
        {"serviceId": "srv-x"},
        {"serviceId": "srv-x", "confirm": True},
        {"serviceId": "srv-x", "dry_run": True, "overrideRequestId": "REQ-x"},
        {"serviceId": "srv-x", "dry_run": "true"},
    ):
        out = asyncio.run(at.mcp_tower_invoke("action.render_deploy", args))
        assert "destructive" in out and "blocked by the agent bridge" in out, (args, out)


def test_policy_levels_for_new_lanes():
    from core.mcp_runtime.mcp_policy import evaluate_tool

    assert evaluate_tool("sandbox_execute") == ("ALLOW", "R1")
    assert evaluate_tool("execute_python_code") == ("REQUIRE_APPROVAL", "R5")
    assert evaluate_tool("github.create_pr") == ("ALLOW", "R1")
    assert evaluate_tool("github.update_pr") == ("ALLOW", "R1")
    # file writes: schema R1 (tool-internal governance/HITL আসল গার্ড) —
    # আগের default R3-তে agent branch push-ও approval-আটকে যেত।
    assert evaluate_tool("github.push_file") == ("ALLOW", "R1")
    assert evaluate_tool("github.delete_file") == ("ALLOW", "R1")
    # merge কখনোই স্বয়ংক্রিয় নয় — explicit approval tier।
    assert evaluate_tool("github.merge_pr") == ("REQUIRE_APPROVAL", "R2")
    assert evaluate_tool("render.rollback") == ("REQUIRE_APPROVAL", "R2")
    assert evaluate_tool("render.list_deploys") == ("ALLOW", "R0")
    # weapon round 2 (২০২৬-১২-৩০): env-set executor R2 / branch-claims read R0 /
    # rotation-request metadata-only R1 — TS RiskEngine-এর সাথে parity-সমান।
    assert evaluate_tool("render.set_env_var") == ("REQUIRE_APPROVAL", "R2")
    assert evaluate_tool("github.branch_claims") == ("ALLOW", "R0")
    assert evaluate_tool("infisical.request_rotation") == ("ALLOW", "R1")


def test_dynamic_policy_overlay_allow_and_deny():
    # বাংলা (২০২৬-১২-৩০): admin DB grant — allow override (≤R4), deny সবসময়,
    # R5/R6 হার্ড ফ্লোর, client > role precedence, priority একই scope-এ আগে।
    from core.mcp_runtime.mcp_policy import evaluate_tool_with_dynamic_policy as ev

    G = lambda st, sv, tool, eff, pri=100: (st, sv, tool, eff, pri)

    # single rule (2026-12-30): explicit grant list operative, no row → DENY
    assert ev("sandbox_execute", role="agent", grants=[]) == ("DENY", "R1")
    assert ev("github.merge_pr", role="agent", grants=[]) == ("DENY", "R2")

    # role allow overrides static REQUIRE_APPROVAL (R2)
    g = [G("role", "agent", "github.merge_pr", "allow")]
    assert ev("github.merge_pr", role="agent", grants=g) == ("ALLOW", "R2")

    # R5 floor: DB allow execute_python_code-কে auto-allow করতে পারে না
    g = [G("role", "agent", "execute_python_code", "allow")]
    assert ev("execute_python_code", role="agent", grants=g) == ("REQUIRE_APPROVAL", "R5")

    # deny beats static ALLOW
    g = [G("role", "agent", "sandbox_execute", "deny")]
    assert ev("sandbox_execute", role="agent", grants=g) == ("DENY", "R1")

    # client scope beats role scope (priority নির্বিশেষে scope আগে)
    g = [G("role", "agent", "github.merge_pr", "deny", 999),
         G("client", "tenant-a", "github.merge_pr", "allow", 1)]
    assert ev("github.merge_pr", role="agent", client_id="tenant-a", grants=g)[0] == "ALLOW"
    g = [G("role", "agent", "github.merge_pr", "allow", 999),
         G("client", "tenant-a", "github.merge_pr", "deny", 1)]
    assert ev("github.merge_pr", role="agent", client_id="tenant-a", grants=g)[0] == "DENY"

    # same scope: higher priority wins
    g = [G("role", "agent", "github.merge_pr", "allow", 100),
         G("role", "agent", "github.merge_pr", "deny", 200)]
    assert ev("github.merge_pr", role="agent", grants=g)[0] == "DENY"

    # other role/client grant প্রযোজ্য নয় → no row for agent = DENY
    g = [G("role", "admin", "github.merge_pr", "allow")]
    assert ev("github.merge_pr", role="agent", grants=g) == ("DENY", "R2")

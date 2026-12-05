"""Tests for scripts/deploy/cf_worker_deploy.py + scripts/lib/cloudflare_accounts.py (#1506 B5).

বাংলা মন্তব্য: নেটওয়ার্ক/wrangler ছাড়াই (fake transport + fake runner) যাচাই:
home deploy, fallback, replica, যাচাই-পরে-retire, secret কখনো print নয়।
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import cloudflare_accounts as cfa  # noqa: E402

SPEC = importlib.util.spec_from_file_location("cf_worker_deploy", ROOT / "scripts/deploy/cf_worker_deploy.py")
cwd_mod = importlib.util.module_from_spec(SPEC)
sys.modules["cf_worker_deploy"] = cwd_mod
SPEC.loader.exec_module(cwd_mod)

ENV = {
    "CI_CLOUDFLARE_API_TOKEN": "tok-primary",
    "CLOUDFLARE_ACCOUNT_ID": "acct1",
    "CLOUDFLARE_SECONDARY_ACCOUNT_ID": "acct2",
    "CLOUDFLARE_SECONDARY_EMAIL": "two@example.com",
    "CLOUDFLARE_SECONDARY_GLOBAL_API_KEY": "gk2",
    "CLOUDFLARE_TERTIARY_ACCOUNT_ID": "acct3",
    "CLOUDFLARE_TERTIARY_EMAIL": "three@example.com",
    "CLOUDFLARE_TERTIARY_GLOBAL_API_KEY": "gk3",
    "SUPREMEAI_API_TOKEN": "super-secret-value",
}


class FakeCloudflare:
    """Minimal in-memory Cloudflare REST API keyed by account id."""

    def __init__(self, scripts=None, schedules=None, subdomains=None):
        self.scripts = {k: set(v) for k, v in (scripts or {}).items()}
        self.schedules = schedules or {}
        self.subdomains = subdomains if subdomains is not None else {"acct1": "one", "acct2": "two", "acct3": "three"}
        self.kv = {}
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, dict(headers)))
        acct = url.split("/accounts/")[1].split("/")[0]
        path = url.split(f"/accounts/{acct}")[1]
        ok = lambda result: {"success": True, "result": result}  # noqa: E731
        if path == "/workers/subdomain":
            if method == "PUT":
                self.subdomains[acct] = json.loads(body)["subdomain"]
                return ok({"subdomain": self.subdomains[acct]})
            sub = self.subdomains.get(acct)
            return ok({"subdomain": sub}) if sub else {"success": False, "errors": ["none"], "_http_status": 404}
        if path == "/workers/scripts" and method == "GET":
            return ok([{"id": n} for n in sorted(self.scripts.get(acct, set()))])
        if path.endswith("/schedules"):
            name = path.split("/")[3]
            crons = self.schedules.get((acct, name))
            if crons is None:
                return {"success": False, "errors": ["not found"], "_http_status": 404}
            return ok({"schedules": [{"cron": c} for c in crons]})
        if method == "DELETE" and path.startswith("/workers/scripts/"):
            self.scripts.get(acct, set()).discard(path.split("/")[3])
            return ok(None)
        if path.startswith("/storage/kv/namespaces"):
            if method == "POST":
                title = json.loads(body)["title"]
                self.kv[(acct, title)] = f"kv-{acct}-{title}"
                return ok({"id": self.kv[(acct, title)]})
            return ok([{"id": v, "title": t} for (a, t), v in self.kv.items() if a == acct])
        raise AssertionError(f"unexpected {method} {url}")


class FakeRunner:
    def __init__(self, fail_accounts=(), cf=None, worker="supremeai-render-keepwarm", crons=("*/10 * * * *",)):
        self.fail_accounts = set(fail_accounts)
        self.cf = cf
        self.worker = worker
        self.crons = list(crons)
        self.calls = []

    def __call__(self, cmd, cwd, env, stdin):
        acct = env.get("CLOUDFLARE_ACCOUNT_ID")
        self.calls.append({"cmd": cmd, "cwd": cwd, "acct": acct, "stdin": stdin,
                           "token": env.get("CLOUDFLARE_API_TOKEN"), "key": env.get("CLOUDFLARE_API_KEY")})
        if cmd[:3] == ["npx", "wrangler", "deploy"]:
            if acct in self.fail_accounts:
                return 1
            if self.cf is not None:
                self.cf.scripts.setdefault(acct, set()).add(self.worker)
                self.cf.schedules[(acct, self.worker)] = self.crons
        return 0


def deployer(cf, runner, env=ENV):
    return cwd_mod.Deployer(cfa.load_config(), env, transport=cf, runner=runner)


def test_config_is_consistent():
    config = cfa.load_config()
    labels = {a["label"] for a in config["accounts"]}
    assert labels == {"primary", "secondary", "tertiary", "quaternary", "quinary"}
    for name, spec in config["workers"].items():
        assert (ROOT / spec["dir"] / "wrangler.toml").exists(), name
        assert f'name = "{name}"' in (ROOT / spec["dir"] / "wrangler.toml").read_text()
        for label in [spec["account"], *spec.get("replicas", []), *spec.get("retire_from", [])]:
            assert label in labels
    assert config["workers"]["supremeai-render-keepwarm"]["account"] == "secondary"
    assert config["workers"]["supremeai-core-edge"]["replicas"] == ["tertiary"]


def test_resolve_account_prefers_token_then_global_key():
    config = cfa.load_config()
    primary = cfa.resolve_account(config, "primary", ENV)
    assert primary.headers["Authorization"] == "Bearer tok-primary"
    assert primary.wrangler_env == {"CLOUDFLARE_ACCOUNT_ID": "acct1", "CLOUDFLARE_API_TOKEN": "tok-primary"}
    second = cfa.resolve_account(config, "secondary", ENV)
    assert second.headers["X-Auth-Key"] == "gk2"
    assert second.wrangler_env["CLOUDFLARE_API_KEY"] == "gk2"
    assert "CLOUDFLARE_API_TOKEN" not in second.wrangler_env
    assert not cfa.resolve_account(config, "quinary", ENV).usable
    assert "CLOUDFLARE_QUINARY_ACCOUNT_ID" in cfa.missing_reason(config, "quinary", ENV)


def test_with_kv_ids_only_touches_matching_binding():
    toml = ('name = "x"\n[[kv_namespaces]]\nbinding = "A"\nid = "old-a"\n'
            '[[kv_namespaces]]\nbinding = "B"\nid = "old-b"\n')
    out = cwd_mod.with_kv_ids(toml, {"A": "new-a"})
    assert 'id = "new-a"' in out and 'id = "old-b"' in out and "old-a" not in out


def test_keepwarm_moves_to_secondary_then_retires_primary(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "leaked-primary-token")
    cf = FakeCloudflare(scripts={"acct1": {"supremeai-render-keepwarm"}},
                        schedules={("acct1", "supremeai-render-keepwarm"): ["*/10 * * * *"]})
    runner = FakeRunner(cf=cf)
    assert deployer(cf, runner).deploy("supremeai-render-keepwarm", ["CF_COMMIT_SHA:abc"]) == 0
    deploy = next(c for c in runner.calls if c["cmd"][:3] == ["npx", "wrangler", "deploy"])
    assert deploy["acct"] == "acct2" and deploy["key"] == "gk2"
    # প্রাইমারি token কখনো অন্য account-এর deploy-তে ঢোকে না।
    assert deploy["token"] is None
    assert "CF_COMMIT_SHA:abc" in deploy["cmd"]
    secret = next(c for c in runner.calls if c["cmd"][:4] == ["npx", "wrangler", "secret", "put"])
    assert secret["cmd"][4] == "ALERT_INGEST_TOKEN" and secret["stdin"] == "super-secret-value"
    assert "supremeai-render-keepwarm" not in cf.scripts["acct1"]  # cron slot freed


def test_no_retire_when_new_crons_do_not_match():
    cf = FakeCloudflare(scripts={"acct1": {"supremeai-render-keepwarm"}})
    runner = FakeRunner(cf=cf, crons=[])  # deployed but no cron attached
    assert deployer(cf, runner).deploy("supremeai-render-keepwarm", []) == 0
    assert "supremeai-render-keepwarm" in cf.scripts["acct1"]


def test_keepwarm_falls_back_to_primary_and_keeps_it():
    cf = FakeCloudflare(scripts={"acct1": {"supremeai-render-keepwarm"}})
    runner = FakeRunner(fail_accounts={"acct2"}, cf=cf)
    assert deployer(cf, runner).deploy("supremeai-render-keepwarm", []) == 0
    accounts = [c["acct"] for c in runner.calls if c["cmd"][:3] == ["npx", "wrangler", "deploy"]]
    assert accounts == ["acct2", "acct1"]
    assert not any(m == "DELETE" for m, _, _ in cf.calls)


def test_missing_secondary_credentials_fall_back():
    env = {k: v for k, v in ENV.items() if "SECONDARY" not in k}
    cf = FakeCloudflare()
    runner = FakeRunner(cf=cf)
    assert deployer(cf, runner, env).deploy("supremeai-render-keepwarm", []) == 0
    assert [c["acct"] for c in runner.calls if c["cmd"][:3] == ["npx", "wrangler", "deploy"]] == ["acct1"]


def test_total_failure_exits_1(capsys):
    cf = FakeCloudflare()
    runner = FakeRunner(fail_accounts={"acct1", "acct2"}, cf=cf)
    assert deployer(cf, runner).deploy("supremeai-render-keepwarm", []) == 1
    assert "super-secret-value" not in capsys.readouterr().out


def test_core_edge_deploys_failover_replica():
    cf = FakeCloudflare()
    runner = FakeRunner(cf=cf, worker="supremeai-core-edge", crons=[])
    env = dict(ENV, SUPABASE_URL="https://db", AUTH_SECRET="a")
    assert deployer(cf, runner, env).deploy("supremeai-core-edge", []) == 0
    deploys = [c["acct"] for c in runner.calls if c["cmd"][:3] == ["npx", "wrangler", "deploy"]]
    assert deploys == ["acct1", "acct3"]
    installs = [c for c in runner.calls if c["cmd"][:2] == ["npm", "install"]]
    assert len(installs) == 2
    secrets = {(c["acct"], c["cmd"][4]) for c in runner.calls if c["cmd"][:4] == ["npx", "wrangler", "secret", "put"]}
    assert ("acct3", "SUPABASE_URL") in secrets and ("acct3", "AUTH_SECRET") in secrets


def test_replica_failure_is_not_fatal():
    cf = FakeCloudflare()
    runner = FakeRunner(fail_accounts={"acct3"}, cf=cf, worker="supremeai-core-edge", crons=[])
    assert deployer(cf, runner).deploy("supremeai-core-edge", []) == 0


def test_studio_proxy_gets_failover_url_var():
    cf = FakeCloudflare()
    runner = FakeRunner(cf=cf, worker="supremeai-studio", crons=["0 * * * *"])
    assert deployer(cf, runner).deploy("supremeai-studio", []) == 0
    deploy = next(c for c in runner.calls if c["cmd"][:3] == ["npx", "wrangler", "deploy"])
    assert "EDGE_GATEWAY_FAILOVER_URL:https://supremeai-core-edge.three.workers.dev" in deploy["cmd"]


def test_kaggle_skipped_without_its_secrets():
    cf = FakeCloudflare()
    runner = FakeRunner(cf=cf)
    assert deployer(cf, runner).deploy("supremeai-kaggle-mcp", []) == 0
    assert runner.calls == [] and cf.calls == []


def test_kaggle_creates_kv_and_self_url_on_secondary():
    cf = FakeCloudflare(subdomains={"acct1": "one"})  # secondary has no workers.dev subdomain yet
    runner = FakeRunner(cf=cf, worker="supremeai-kaggle-mcp", crons=["0 */10 * * *"])
    env = dict(ENV, KAGGLE_ACCOUNTS_JSON="[]", SHADOW_REGISTER_SECRET="s")
    assert deployer(cf, runner, env).deploy("supremeai-kaggle-mcp", []) == 0
    assert cf.subdomains["acct2"] == "supremeai-secondary"
    assert ("acct2", "supremeai-kaggle-shadow-state") in cf.kv
    deploy = next(c for c in runner.calls if c["cmd"][:3] == ["npx", "wrangler", "deploy"])
    assert deploy["cmd"][3:5] == ["--config", ".wrangler-deploy-secondary.toml"]
    assert "WORKER_PUBLIC_URL:https://supremeai-kaggle-mcp.supremeai-secondary.workers.dev" in deploy["cmd"]
    assert not (ROOT / "infrastructure/cloudflare-kaggle-shadow/.wrangler-deploy-secondary.toml").exists()


def test_unknown_worker_is_usage_error():
    assert deployer(FakeCloudflare(), FakeRunner()).deploy("nope", []) == 2


def test_plan_lists_every_worker():
    lines = deployer(FakeCloudflare(), FakeRunner()).plan()
    assert len(lines) == len(cfa.load_config()["workers"])


@pytest.mark.parametrize("path", ["infrastructure/cloudflare-studio-proxy/wrangler.toml"])
def test_studio_proxy_has_single_hourly_cron(path):
    assert cwd_mod.parse_crons((ROOT / path).read_text()) == ["0 * * * *"]


def test_proxy_failover_code_present():
    src = (ROOT / "infrastructure/cloudflare-studio-proxy/src/index.js").read_text()
    assert "EDGE_GATEWAY_FAILOVER_URL" in src
    # POST কখনো replay নয়: 5xx-এ failover শুধু bodyless (GET/HEAD) অনুরোধে।
    assert "edgeResp.status >= 500 && isBodyless" in src

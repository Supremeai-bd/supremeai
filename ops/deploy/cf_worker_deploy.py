#!/usr/bin/env python3
"""cf_worker_deploy.py — deploy a Cloudflare Worker to the account chosen in
``config/cloudflare_accounts.json`` (#1506 B5: use free accounts 2–5).

বাংলা মন্তব্য: কোন Worker কোন account-এ থাকবে তা config ঠিক করে; এই script
শুধু সেটা কার্যকর করে:
  * home account-এ `wrangler deploy` (+ secret sync, declared home KV namespaces);
  * home ব্যর্থ হলে `fallback_account`-এ deploy (keep-warm কখনো বন্ধ হবে না);
  * `replicas` account-এ failover কপি (core-edge → tertiary);
  * নতুন জায়গায় cron সত্যিই যুক্ত হওয়ার পরেই `retire_from` account থেকে পুরনো
    কপি মুছে cron slot খালি করা — যাচাই ছাড়া কখনো মুছবে না।
Secret-এর মান কখনো print হয় না; শুধু নাম/সংখ্যা।

Usage (CI wraps it with scripts/runtime/infisical_bootstrap.py so accounts 2–5
credentials come from Infisical):
    python scripts/deploy/cf_worker_deploy.py deploy supremeai-render-keepwarm --var CF_COMMIT_SHA:abc
    python scripts/deploy/cf_worker_deploy.py plan

Exit codes: 0 deployed (possibly on the fallback) or skipped by design ·
1 the worker could not be deployed anywhere · 2 usage/config error.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path
from typing import Callable, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from cloudflare_accounts import (  # noqa: E402
    ROOT,
    CloudflareApi,
    Transport,
    default_transport,
    load_config,
    missing_reason,
    resolve_account,
)

# (cmd, cwd, env, stdin) -> returncode
Runner = Callable[[list[str], Path, dict, "str | None"], int]
CF_ENV_PREFIX = "CLOUDFLARE_"


class SkipAccount(RuntimeError):
    """The target account cannot be used (missing credentials)."""


def default_runner(cmd: list[str], cwd: Path, env: dict, stdin: str | None) -> int:
    return subprocess.run(cmd, cwd=cwd, env=env, input=stdin, text=True,  # nosec B603 - subprocess.run/list-argv, shell=False, static tool invocation
                          stdout=None if stdin is None else subprocess.DEVNULL,
                          stderr=None if stdin is None else subprocess.DEVNULL).returncode


def annotate(level: str, message: str) -> None:
    print(f"::{level} title=cf-worker-deploy::{message}")


def parse_crons(toml_text: str) -> list[str]:
    block = re.search(r"^crons\s*=\s*\[([^\]]*)\]", toml_text, re.M)
    return re.findall(r'"([^"]+)"', block.group(1)) if block else []


def with_kv_ids(toml_text: str, ids: Mapping[str, str]) -> str:
    """Replace the `id` of each [[kv_namespaces]] block whose binding is in ids."""
    parts = re.split(r"(?m)^(?=\[\[kv_namespaces\]\])", toml_text)
    out = []
    for part in parts:
        binding = re.search(r'^binding\s*=\s*"([^"]+)"', part, re.M)
        if part.startswith("[[kv_namespaces]]") and binding and binding.group(1) in ids:
            part = re.sub(r'(?m)^id\s*=\s*"[^"]*"', f'id = "{ids[binding.group(1)]}"', part, count=1)
        out.append(part)
    return "".join(out)


class Deployer:
    def __init__(self, config: dict, env: Mapping[str, str], transport: Transport = default_transport,
                 runner: Runner = default_runner, root: Path = ROOT):
        self.config = config
        self.env = dict(env)
        self.transport = transport
        self.runner = runner
        self.root = root

    def api(self, label: str) -> CloudflareApi:
        account = resolve_account(self.config, label, self.env)
        if not account.usable:
            raise SkipAccount(f"account '{label}': {missing_reason(self.config, label, self.env)}")
        return CloudflareApi(account, self.transport)

    def wrangler_env(self, api: CloudflareApi) -> dict:
        # Strip every inherited CLOUDFLARE_* so a primary token can never leak
        # into (and redirect) a deploy that targets another account.
        env = {k: v for k, v in os.environ.items() if not k.startswith(CF_ENV_PREFIX)}
        env.update(api.account.wrangler_env)
        return env

    def replica_url(self, ref: str) -> str | None:
        name, _, label = ref.partition("@")
        try:
            return self.api(label).worker_url(name)
        except Exception as exc:  # noqa: BLE001 - reported, deploy continues without the var
            annotate("warning", f"cannot resolve {ref} URL ({type(exc).__name__}); var left unset")
            return None

    def deploy_to(self, name: str, spec: dict, label: str, extra_vars: list[str]) -> CloudflareApi:
        api = self.api(label)
        workdir = self.root / spec["dir"]
        toml_text = (workdir / "wrangler.toml").read_text(encoding="utf-8")
        subdomain = api.ensure_subdomain(f"supremeai-{label}")
        variables = list(extra_vars)
        if spec.get("self_url_var"):
            variables.append(f"{spec['self_url_var']}:https://{name}.{subdomain}.workers.dev")
        for var, ref in spec.get("replica_url_vars", {}).items():
            url = self.replica_url(ref)
            if url:
                variables.append(f"{var}:{url}")
        config_args: list[str] = []
        tmp_config = None
        kv_titles = {}
        if label == spec["account"]:
            kv_titles.update(spec.get("kv_namespaces", {}))
        if label in spec.get("replicas", []):
            kv_titles.update(spec.get("replica_kv_namespaces", {}))
        if kv_titles:
            ids = {binding: api.ensure_kv_namespace(title) for binding, title in kv_titles.items()}
            tmp_config = workdir / f".wrangler-deploy-{label}.toml"
            tmp_config.write_text(with_kv_ids(toml_text, ids), encoding="utf-8")
            config_args = ["--config", tmp_config.name]
        env = self.wrangler_env(api)
        try:
            if spec.get("npm_install"):
                rc = self.runner(["npm", "install", "--legacy-peer-deps", "--no-audit", "--no-fund",
                                  "--no-package-lock"], workdir, env, None)
                if rc != 0:
                    raise RuntimeError(f"npm install failed (exit {rc})")
            cmd = ["npx", "wrangler", "deploy", *config_args]
            for var in variables:
                cmd += ["--var", var]
            rc = self.runner(cmd, workdir, env, None)
            if rc != 0:
                raise RuntimeError(f"wrangler deploy failed (exit {rc})")
            synced, failed_count = 0, 0
            for secret, source in spec.get("secrets", {}).items():
                value = self.env.get(source)
                if not value:
                    continue
                if self.runner(["npx", "wrangler", "secret", "put", secret, *config_args], workdir, env, value) == 0:
                    synced += 1
                else:
                    failed_count += 1
            print(f"[{name}@{label}] deployed; secrets synced: {synced}"
                  + (f"; failed: {failed_count}" if failed_count else ""))
            if failed_count:
                annotate("warning", f"{name}@{label}: {failed_count} secret sync(s) failed")
        finally:
            if tmp_config is not None and tmp_config.exists():
                tmp_config.unlink()
        return api

    def retire(self, name: str, spec: dict, home_api: CloudflareApi, home_label: str) -> None:
        expected = parse_crons((self.root / spec["dir"] / "wrangler.toml").read_text(encoding="utf-8"))
        if expected:
            live = home_api.schedules(name) or []
            if sorted(live) != sorted(expected):
                annotate("warning", f"{name}@{home_label}: crons {live} != {expected}; old copy NOT retired")
                return
        for old in spec.get("retire_from", []):
            if old == home_label:
                continue
            try:
                api = self.api(old)
                if name in api.worker_names():
                    api.delete_worker(name)
                    print(f"[{name}] retired from '{old}' (cron slot freed)")
                else:
                    print(f"[{name}] not present on '{old}'; nothing to retire")
            except Exception as exc:  # noqa: BLE001
                annotate("warning", f"{name}: could not retire from '{old}' ({type(exc).__name__}: {exc})")

    def deploy(self, name: str, extra_vars: list[str]) -> int:
        spec = self.config["workers"].get(name)
        if spec is None:
            print(f"unknown worker {name}; known: {', '.join(self.config['workers'])}")
            return 2
        missing = [e for e in spec.get("require_env", []) if not self.env.get(e)]
        if missing:
            annotate("notice", f"{name} skipped by design: {', '.join(missing)} not configured")
            return 0
        home = spec["account"]
        deployed_on, home_api = None, None
        try:
            home_api = self.deploy_to(name, spec, home, extra_vars)
            deployed_on = home
        except Exception as exc:  # noqa: BLE001
            fallback = spec.get("fallback_account")
            annotate("warning", f"{name}@{home} failed ({type(exc).__name__}: {exc})"
                     + (f"; falling back to '{fallback}'" if fallback else ""))
            if fallback:
                try:
                    self.deploy_to(name, spec, fallback, extra_vars)
                    deployed_on = fallback
                except Exception as exc2:  # noqa: BLE001
                    annotate("error", f"{name}@{fallback} fallback failed ({type(exc2).__name__}: {exc2})")
        if deployed_on is None:
            return 1
        for replica in spec.get("replicas", []):
            try:
                api = self.deploy_to(name, spec, replica, extra_vars)
                url = api.worker_url(name)
                print(f"[{name}] failover replica on '{replica}': {url}")
            except Exception as exc:  # noqa: BLE001
                annotate("warning", f"{name} replica '{replica}' not deployed ({type(exc).__name__}: {exc})")
        if deployed_on == home and home_api is not None:
            self.retire(name, spec, home_api, home)
        return 0

    def plan(self) -> list[str]:
        lines = []
        for name, spec in self.config["workers"].items():
            reason = missing_reason(self.config, spec["account"], self.env)
            lines.append(f"{name}: home={spec['account']}{' (' + reason + ')' if reason else ''}"
                         f" replicas={spec.get('replicas', [])} retire_from={spec.get('retire_from', [])}"
                         f" fallback={spec.get('fallback_account')}")
        return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    dep = sub.add_parser("deploy")
    dep.add_argument("worker")
    dep.add_argument("--var", action="append", default=[], help="KEY:VALUE passed to wrangler --var")
    sub.add_parser("plan")
    args = parser.parse_args(argv)
    deployer = Deployer(load_config(), os.environ)
    if args.cmd == "plan":
        print("\n".join(deployer.plan()))
        return 0
    return deployer.deploy(args.worker, args.var)


if __name__ == "__main__":
    sys.exit(main())

"""Shared Cloudflare multi-account helpers (#1506 B5).

বাংলা মন্তব্য: ৫টি Cloudflare free account-এর credential resolution ও REST কল
এক জায়গায় — deploy helper, free-tier watch ও deep-audit সবাই এটাই ব্যবহার করে।
`config/cloudflare_accounts.json` হলো SSOT; এখানে কোনো account ID বা key নেই,
শুধু env-এর নাম। stdlib-only (urllib)।

    from cloudflare_accounts import load_config, resolve_account, CloudflareApi
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "cloudflare_accounts.json"
CF_API = "https://api.cloudflare.com/client/v4"

# (method, url, headers, body) -> parsed JSON; injectable for offline tests.
Transport = Callable[[str, str, dict, "bytes | None"], Any]


class CloudflareApiError(RuntimeError):
    """A Cloudflare API call failed or answered success=false."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def default_transport(method: str, url: str, headers: dict, body: bytes | None) -> Any:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # nosec B310 - fixed https host
            payload = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            return json.loads(detail) | {"_http_status": exc.code}
        except ValueError:
            raise CloudflareApiError(f"HTTP {exc.code} for {method} {url.split('?')[0]}", exc.code) from exc
    return json.loads(payload) if payload else None


def load_config(path: Path = CONFIG_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Account:
    label: str
    account_id: str
    headers: dict
    wrangler_env: dict

    @property
    def usable(self) -> bool:
        return bool(self.account_id and self.headers)


def account_spec(config: dict, label: str) -> dict:
    for spec in config["accounts"]:
        if spec["label"] == label:
            return spec
    raise KeyError(f"unknown Cloudflare account label: {label}")


def resolve_account(config: dict, label: str, env: Mapping[str, str]) -> Account:
    """Credentials for one account; never logs values. Token beats global key."""
    spec = account_spec(config, label)
    account_id = (env.get(spec["account_id_env"]) or "").strip()
    for name in spec.get("token_envs", []):
        token = (env.get(name) or "").strip()
        if token:
            return Account(label, account_id,
                           {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                           {"CLOUDFLARE_ACCOUNT_ID": account_id, "CLOUDFLARE_API_TOKEN": token})
    email = (env.get(spec.get("email_env", "")) or "").strip()
    key = (env.get(spec.get("global_key_env", "")) or "").strip()
    if email and key:
        # wrangler accepts a Global API Key via CLOUDFLARE_API_KEY + CLOUDFLARE_EMAIL.
        return Account(label, account_id,
                       {"X-Auth-Email": email, "X-Auth-Key": key, "Content-Type": "application/json"},
                       {"CLOUDFLARE_ACCOUNT_ID": account_id, "CLOUDFLARE_API_KEY": key, "CLOUDFLARE_EMAIL": email})
    return Account(label, account_id, {}, {})


def missing_reason(config: dict, label: str, env: Mapping[str, str]) -> str:
    spec = account_spec(config, label)
    need = [spec["account_id_env"]] if not (env.get(spec["account_id_env"]) or "").strip() else []
    if not resolve_account(config, label, env).headers:
        need.append(" or ".join(spec.get("token_envs", []) + [f"{spec['email_env']}+{spec['global_key_env']}"]))
    return "missing " + ", ".join(need) if need else ""


class CloudflareApi:
    """Thin REST wrapper bound to one account."""

    def __init__(self, account: Account, transport: Transport = default_transport):
        self.account = account
        self.transport = transport

    def call(self, method: str, path: str, payload: Any = None, allow_404: bool = False) -> Any:
        body = json.dumps(payload).encode() if payload is not None else None
        url = f"{CF_API}/accounts/{self.account.account_id}{path}" if path.startswith("/") else path
        data = self.transport(method, url, self.account.headers, body) or {}
        status = int(data.get("_http_status", 200)) if isinstance(data, dict) else 200
        if allow_404 and status == 404:
            return None
        if not isinstance(data, dict) or not data.get("success", False):
            errors = data.get("errors") if isinstance(data, dict) else None
            raise CloudflareApiError(f"{method} {path.split('?')[0]} failed: {str(errors)[:200]}", status)
        return data.get("result")

    def worker_names(self) -> list[str]:
        return [s.get("id") for s in (self.call("GET", "/workers/scripts") or []) if s.get("id")]

    def schedules(self, name: str) -> list[str] | None:
        result = self.call("GET", f"/workers/scripts/{name}/schedules", allow_404=True)
        if result is None:
            return None
        return [s.get("cron") for s in result.get("schedules", []) if s.get("cron")]

    def delete_worker(self, name: str) -> None:
        self.call("DELETE", f"/workers/scripts/{name}")

    def subdomain(self) -> str | None:
        result = self.call("GET", "/workers/subdomain", allow_404=True) or {}
        return result.get("subdomain") or None

    def ensure_subdomain(self, wanted: str) -> str:
        current = self.subdomain()
        if current:
            return current
        result = self.call("PUT", "/workers/subdomain", {"subdomain": wanted}) or {}
        return result.get("subdomain") or wanted

    def worker_url(self, name: str) -> str | None:
        sub = self.subdomain()
        return f"https://{name}.{sub}.workers.dev" if sub else None

    def _list_kv_namespaces(self) -> list[dict[str, Any]]:
        namespaces: list[dict[str, Any]] = []
        for page in range(1, 11):
            items = self.call("GET", f"/storage/kv/namespaces?per_page=100&page={page}")
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                raise CloudflareApiError("KV namespace listing was malformed")
            namespaces.extend(items)
            if len(items) < 100:
                return namespaces

        # Probe once beyond the 1,000-item safety cap so exactly 1,000 namespaces
        # remains valid, but never create a duplicate from a truncated listing.
        items = self.call("GET", "/storage/kv/namespaces?per_page=100&page=11")
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise CloudflareApiError("KV namespace listing was malformed")
        if items:
            raise CloudflareApiError("KV namespace listing exceeded the 1,000-item safety limit")
        return namespaces

    def find_kv_namespace(self, title: str) -> str | None:
        """Find one account-scoped KV namespace by title; reject ambiguous matches."""
        matches = [item.get("id") for item in self._list_kv_namespaces() if item.get("title") == title]
        if any(not isinstance(namespace_id, str) or not namespace_id for namespace_id in matches):
            raise CloudflareApiError("KV namespace record is missing its ID")
        if len(matches) > 1:
            raise CloudflareApiError(f"multiple KV namespaces match title {title!r}")
        return matches[0] if matches else None

    def has_kv_namespace(self, namespace_id: str) -> bool:
        """Confirm a namespace ID belongs to this account (not another account)."""
        if not isinstance(namespace_id, str) or not namespace_id:
            return False
        return any(item.get("id") == namespace_id for item in self._list_kv_namespaces())

    def ensure_kv_namespace(self, title: str) -> str:
        existing = self.find_kv_namespace(title)
        if existing:
            return existing
        created = self.call("POST", "/storage/kv/namespaces", {"title": title}) or {}
        namespace_id = created.get("id") if isinstance(created, dict) else None
        if not isinstance(namespace_id, str) or not namespace_id:
            raise CloudflareApiError("KV namespace creation did not return an ID")
        return namespace_id


def placement_by_account(config: dict) -> dict[str, list[str]]:
    """label -> worker names hosted there (home account + replicas)."""
    out: dict[str, list[str]] = {}
    for name, spec in config["workers"].items():
        for label in [spec["account"], *spec.get("replicas", [])]:
            out.setdefault(label, []).append(name)
    return out

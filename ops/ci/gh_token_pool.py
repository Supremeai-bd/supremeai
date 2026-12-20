"""GitHub API token pool with 95% rate-limit auto-rotation.

Supports 3 GitHub Apps + PAT + GITHUB_TOKEN fallback, probing GET /rate_limit
(which consumes zero core quota) and selecting the healthiest token below 95%
usage. Designed for CI workflows and local scripts alike.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess  # nosec B404 - static list-argv openssl invocation only
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

API_BASE = "https://api.github.com"
ROTATE_THRESHOLD = 0.95  # Rotate away once >= 95% of core quota is used


@dataclass(frozen=True)
class TokenStatus:
    """Measured rate-limit health for a candidate GitHub token."""

    source: str
    token: str
    remaining: int
    limit: int

    @property
    def used_ratio(self) -> float:
        return 0.0 if self.limit <= 0 else (self.limit - self.remaining) / self.limit


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_rs256_jwt(app_id: str, private_key_pem: str, now: int | None = None) -> str:
    """Create a short-lived RS256 JWT for GitHub App installation auth."""
    ts = int(time.time()) if now is None else now
    payload = {"iat": ts - 60, "exp": ts + 300, "iss": str(app_id).strip()}
    try:
        import jwt  # type: ignore

        tok = jwt.encode(payload, private_key_pem, algorithm="RS256")
        return tok.decode("ascii") if isinstance(tok, bytes) else tok
    except ImportError:
        pass

    header_b64 = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False, encoding="utf-8") as tmp:
        tmp.write(private_key_pem)
        key_path = tmp.name
    try:
        proc = subprocess.run(  # nosec B603 B607 - static argv, openssl from runner PATH, no shell
            ["openssl", "dgst", "-sha256", "-sign", key_path],
            input=signing_input,
            capture_output=True,
            check=True,
        )
    finally:
        Path(key_path).unlink(missing_ok=True)
    return f"{header_b64}.{payload_b64}.{_b64url(proc.stdout)}"


def _mint_installation_token(app_id: str, installation_id: str, private_key_pem: str) -> str:
    """Exchange a GitHub App JWT for an installation access token."""
    encoded_jwt = _sign_rs256_jwt(app_id, private_key_pem)
    req = urllib.request.Request(
        f"{API_BASE}/app/installations/{installation_id.strip()}/access_tokens",
        method="POST",
        headers={
            "Authorization": f"Bearer {encoded_jwt}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "supremeai-token-pool",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as resp:  # nosec B310 - fixed https API_BASE (GitHub API)
        return str(json.loads(resp.read().decode("utf-8"))["token"])


def _probe_rate_limit(token: str) -> tuple[int, int] | None:
    """Return (remaining, limit) via GET /rate_limit, or None on 401/403/network error."""
    req = urllib.request.Request(
        f"{API_BASE}/rate_limit",
        headers={
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "supremeai-token-pool",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # nosec B310 - fixed https API_BASE (GitHub API)
            core = json.loads(resp.read().decode("utf-8"))["resources"]["core"]
            return int(core["remaining"]), int(core["limit"])
    except (urllib.error.HTTPError, urllib.error.URLError, KeyError, ValueError, TimeoutError):
        return None


def _read_pem(env: dict[str, str], key_var: str, path_var: str | None = None) -> str:
    raw = env.get(key_var, "").strip()
    if raw:
        return raw.replace("\\n", "\n")
    if path_var and env.get(path_var):
        p = Path(env[path_var].strip())
        if p.exists():
            return p.read_text(encoding="utf-8")
    return ""


def collect_candidates(env: dict[str, str] | None = None) -> list[tuple[str, str]]:
    """Gather available (source, token) candidates from environment variables."""
    src = dict(os.environ) if env is None else env
    candidates: list[tuple[str, str]] = []

    app_specs = [
        ("app-1", "GITHUB_APP_ID", ("GITHUB_APP_INSTALLATION_ID_SUPREMEAIBD", "GITHUB_APP_INSTALLATION_ID"), "GITHUB_APP_PRIVATE_KEY", "GITHUB_APP_PRIVATE_KEY_PATH"),
        ("app-2", "GITHUB_APP_2_ID", ("GITHUB_APP_2_INSTALLATION_ID",), "GITHUB_APP_2_PRIVATE_KEY", None),
        ("app-3", "GITHUB_APP_3_ID", ("GITHUB_APP_3_INSTALLATION_ID",), "GITHUB_APP_3_PRIVATE_KEY", None),
    ]
    for name, id_var, inst_vars, pk_var, pk_path_var in app_specs:
        app_id = src.get(id_var, "").strip()
        inst_id = next((src[v].strip() for v in inst_vars if src.get(v, "").strip()), "")
        pem = _read_pem(src, pk_var, pk_path_var)
        if app_id and inst_id and pem:
            try:
                candidates.append((name, _mint_installation_token(app_id, inst_id, pem)))
            except (OSError, RuntimeError, subprocess.CalledProcessError, KeyError, ValueError) as exc:
                # বাংলা মন্তব্য: নীরবে গিলে না ফেলে লগে দৃশ্যমান (টোকেন/কী কখনো প্রিন্ট নয়, শুধু টাইপ)।
                print(f"::warning::[gh_token_pool] {name} token mint failed ({type(exc).__name__}); skipping.")
                print(f"[gh_token_pool] {name} token unavailable; trying next candidate", file=sys.stderr)
                continue

    for pat_var in ("SELF_HEAL_PAT", "OPEN_SYNC_PAT", "SYNC_PAT"):
        tok = src.get(pat_var, "").strip()
        if tok:
            candidates.append((f"pat:{pat_var.lower()}", tok))
            break

    gh_tok = src.get("GITHUB_TOKEN", "").strip()
    if gh_tok:
        candidates.append(("github-token", gh_tok))
    return candidates


def select_best_token(
    candidates: list[tuple[str, str]],
    probe_fn=None,
    threshold: float = ROTATE_THRESHOLD,
) -> TokenStatus | None:
    """Pick the healthiest token below the 95% threshold (highest remaining wins)."""
    probe = _probe_rate_limit if probe_fn is None else probe_fn
    probed: list[TokenStatus] = []
    for source, token in candidates:
        res = probe(token)
        if res is None:
            continue
        remaining, limit = res
        probed.append(TokenStatus(source=source, token=token, remaining=remaining, limit=limit))

    if not probed:
        return None
    healthy = [c for c in probed if c.used_ratio < threshold]
    pool = healthy if healthy else probed
    return max(pool, key=lambda c: c.remaining)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-env", action="store_true", help="Write GH_TOKEN to GITHUB_ENV and mask it.")
    args = parser.parse_args(argv)

    best = select_best_token(collect_candidates())
    if best is None:
        print("::warning::[gh_token_pool] No valid GitHub token found in pool; keeping existing GH_TOKEN.")
        return 0

    if args.github_env:
        print(f"::add-mask::{best.token}")
        gh_env = os.environ.get("GITHUB_ENV", "").strip()
        if gh_env:
            with open(gh_env, "a", encoding="utf-8") as fh:
                fh.write(f"GH_TOKEN={best.token}\n")
        gh_out = os.environ.get("GITHUB_OUTPUT", "").strip()
        if gh_out:
            with open(gh_out, "a", encoding="utf-8") as fh:
                fh.write(f"token={best.token}\n")
    pct = round(best.used_ratio * 100, 1)
    print(f"[gh_token_pool] selected={best.source} remaining={best.remaining}/{best.limit} used={pct}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

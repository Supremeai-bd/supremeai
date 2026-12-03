#!/usr/bin/env python3
"""SupremeAI AI Semantic PR Verifier Gate (Single SSOT: docs/PR_TO_PRODUCTION_LIFECYCLE.md).

Purpose:
  1. Inspects pull request changed files to classify risk level (HIGH vs LOW).
  2. For LOW risk PRs (e.g. docs, UI tweaks, non-critical tests), approves immediately
     in <0.5s with zero LLM API consumption.
  3. For HIGH risk PRs (e.g. core/security, database migrations, authentication, auth tokens),
     enforces an automated semantic audit via SupremeAI's API pool: every Infisical-exported
     key (LLM_PROVIDER_KEYS JSON + numbered/alias env keys) is checked in rotation until one
     returns a valid verdict.
  4. Evaluates three constitutional pillars:
     - Security Boundaries (zero credential leaks, no auth bypass, no IDOR)
     - Anti-Bloat / Occam's Razor (minimal surgical patch, no dead abstractions)
     - Zero-Recurrence Test Coverage (regression guards present for changes)
  5. Fails closed (exit 1) if security is violated or unapproved; exits 0 on approval.

Usage:
  python scripts/ci/ai_semantic_pr_verifier.py --pr 548
  python scripts/ci/ai_semantic_pr_verifier.py --files core/security/auth.py
  python scripts/ci/ai_semantic_pr_verifier.py --dry-run
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
from pathlib import Path
from typing import Any

# Add REPO_ROOT to sys.path so core is directly importable in CI
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.utils.api_key_resolver import iter_numbered_keys, UNIFIED_TOKEN_ENV, unified_llm_route

HIGH_RISK_PATTERNS = [
    r"^core/security/.*",
    r"^core/api/routes/(auth|keys|tokens|admin|session).*",
    r"^infrastructure/supabase/migrations/.*",
    r"^migrations/.*",
    r"^core/db\.py$",
    r"^core/config\.py$",
    r"^gateway/.*security.*",
    r"^\.github/workflows/.*",
    r"^infrastructure/.*keepwarm.*",
]

SECRET_PATTERNS = [
    (r"(?i)(api[_-]?key|secret|password|bearer|token)\s*[:=]\s*['\"][A-Za-z0-9_\-\.]{20,}['\"]", "Hardcoded Secret/Token"),
    (r"(?i)service_role_key\s*[:=]\s*['\"][^'\"]{10,}['\"]", "Exposed Service Role Key"),
    (r"sk-[a-zA-Z0-9]{20,}", "Raw OpenAI/API Key"),
]

# বাংলা মন্তব্য: বড় PR-ও যেন LLM সেমান্টিক সিকিউরিটি ও রিগ্রেশন যাচাইয়ের আওতায় আসে
DIFF_CHAR_LIMIT = 100000
LLM_TIMEOUT_SECONDS = 30


_REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def _subprocess_env() -> dict[str, str] | None:
    """`gh`-এর জন্য GH_REPO-কে রানারের GITHUB_REPOSITORY-তে পিন করে (#1454)।

    বাংলা মন্তব্য: guardian job-এ Infisical পুরো prod vault env-এ export করে; vault-এ পুরনো
    GH_REPO (যেমন SaifulHaqueNiloy/supremeai) থাকলে gh সেটাকেই git remote-এর আগে নেয় →
    ভুল repo → PR file evidence নীরবে খালি। GITHUB_REPOSITORY রানার নিজে সেট করে।
    """
    repo = os.getenv("GITHUB_REPOSITORY", "")
    if not _REPO_RE.fullmatch(repo):
        return None  # লোকাল রান: ব্যবহারকারীর নিজের env অক্ষত
    env = dict(os.environ)
    env["GH_REPO"] = repo
    return env


def run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Execute subprocess safely with utf-8 encoding and replace error handling on all platforms."""
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=_subprocess_env(),
    )


def _evidence_warning(stage: str, detail: str = "") -> None:
    # বাংলা: আগে প্রতিটি ব্যর্থ-পথ নীরবে [] ফেরত দিত — এখন কোন ধাপে ভাঙল তা annotation-এ দেখা যায়।
    detail = " ".join(detail.split())[:200]
    print(f"::warning::PR file evidence: {stage}" + (f" — {detail}" if detail else ""))


def is_high_risk_file(path: str) -> bool:
    """Return True if path matches any recognized high-risk boundary pattern."""
    normalized = path.replace("\\", "/").strip().lstrip("/")
    return any(re.match(pat, normalized, re.IGNORECASE) for pat in HIGH_RISK_PATTERNS)


def classify_pr_risk(files: list[str]) -> tuple[str, list[str]]:
    """Classify risk level based on changed files list."""
    risky = [f for f in files if is_high_risk_file(f)]
    risk_level = "HIGH" if risky else "LOW"
    return risk_level, risky


def get_changed_files_from_git() -> list[str]:
    """Get list of changed files compared to origin/main or HEAD~1."""
    for base in ("origin/main", "main", "HEAD~1"):
        try:
            res = run_cmd(["git", "diff", "--name-only", f"{base}...HEAD"])
            if res.returncode == 0 and res.stdout.strip():
                return [f.strip() for f in res.stdout.splitlines() if f.strip()]
        except Exception:
            continue
    # Fallback to local unstaged/staged git diff
    try:
        res = run_cmd(["git", "diff", "--name-only", "HEAD"])
        if res.returncode == 0 and res.stdout.strip():
            return [f.strip() for f in res.stdout.splitlines() if f.strip()]
    except Exception as exc:
        import logging
        logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
    return []


def get_pr_files(pr_number: str) -> list[str]:
    """Fetch all PR files and previous rename paths, verifying against PR metadata."""
    repo = os.getenv("GITHUB_REPOSITORY") or os.getenv("GH_REPO", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or not re.fullmatch(r"[1-9][0-9]*", pr_number):
        _evidence_warning("invalid repository or PR number")
        return []
    metadata = run_cmd(["gh", "pr", "view", pr_number, "--json", "changedFiles", "--jq", ".changedFiles"])
    if metadata.returncode != 0 or not metadata.stdout.strip().isdigit():
        _evidence_warning(f"changedFiles lookup failed (rc={metadata.returncode})", metadata.stderr or "")
        return []
    expected = int(metadata.stdout.strip())
    # REST list-pull-files has a hard 3,000-file cap.
    if expected <= 0 or expected > 3000:
        _evidence_warning(f"changedFiles={expected} outside 1..3000")
        return []
    result = run_cmd(["gh", "api", f"repos/{repo}/pulls/{pr_number}/files?per_page=100",
                      "--paginate", "--jq", ".[] | {filename,previous_filename}"])
    if result.returncode != 0:
        _evidence_warning(f"files listing failed (rc={result.returncode})", result.stderr or "")
        return []
    try:
        entries = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        if len(entries) != expected:
            _evidence_warning(f"files listing count {len(entries)} != changedFiles {expected}")
            return []
        paths = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("filename"), str) or not entry["filename"]:
                return []
            paths.append(entry["filename"])
            previous = entry.get("previous_filename")
            if previous is not None:
                if not isinstance(previous, str) or not previous:
                    return []
                paths.append(previous)
        return paths
    except (ValueError, TypeError):
        return []


def get_diff_text(files: list[str], pr_number: str | None = None) -> str:
    """Extract diff text; caller rejects oversized evidence rather than truncating."""
    # With --pr, never substitute unrelated base-checkout diffs for PR evidence.
    if pr_number:
        try:
            res = run_cmd(["gh", "pr", "diff", str(pr_number)])
            if res.returncode == 0 and res.stdout.strip():
                if files and "diff --git " in res.stdout:
                    wanted = {f.replace("\\", "/").strip().lstrip("/") for f in files}
                    scoped = [
                        "diff --git " + chunk
                        for chunk in res.stdout.split("diff --git ")[1:]
                        if chunk.splitlines()[0].split(" b/")[-1].strip() in wanted
                    ]
                    if scoped:
                        return "".join(scoped)
                return res.stdout
        except Exception as exc:
            print(f"::warning::PR diff retrieval failed ({type(exc).__name__})", file=sys.stderr)
        return ""
    diff_text = ""
    # 1. Prefer targeted git diff for the specific high-risk files from GITHUB_WORKSPACE or repo root
    search_dirs: list[str] = []
    gh_ws = os.environ.get("GITHUB_WORKSPACE", "").strip()
    if gh_ws and Path(gh_ws).is_dir():
        search_dirs.append(gh_ws)
    parent_ws = Path.cwd().parent
    if Path.cwd().name == "_verifier-base" and (parent_ws / ".git").exists():
        search_dirs.append(str(parent_ws))
    search_dirs.append(str(Path.cwd()))

    for work_dir in search_dirs:
        for base in ("origin/main", "main", "HEAD~1"):
            try:
                cmd = ["git", "-C", work_dir, "diff", f"{base}...HEAD", "--"] + files
                res = run_cmd(cmd)
                if res.returncode == 0 and res.stdout.strip():
                    diff_text = res.stdout
                    break
            except Exception:
                continue
        if diff_text:
            break

    # 2. Fallback to gh pr diff or GitHub pulls/files API (handles >300 file PRs where gh pr diff returns HTTP 406)
    if not diff_text and pr_number and shutil.which("gh"):
        try:
            res = run_cmd(["gh", "pr", "diff", str(pr_number)])
            if res.returncode == 0 and res.stdout.strip():
                diff_text = res.stdout
        except Exception as exc:
            import logging
            logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)

        if not diff_text:
            try:
                repo_slug = os.environ.get("GITHUB_REPOSITORY", "Supremeai-bd/supremeai").strip()
                res = run_cmd([
                    "gh",
                    "api",
                    "--paginate",
                    f"repos/{repo_slug}/pulls/{pr_number}/files?per_page=100",
                ])
                if res.returncode == 0 and res.stdout.strip():
                    risky_set = {f.replace("\\", "/").strip().lstrip("/") for f in files}
                    patches: list[str] = []
                    for page_line in res.stdout.splitlines():
                        page_line = page_line.strip()
                        if not page_line:
                            continue
                        items = json.loads(page_line)
                        if isinstance(items, list):
                            for item in items:
                                fname = str(item.get("filename") or "")
                                patch = str(item.get("patch") or "")
                                if fname in risky_set and patch:
                                    patches.append(f"--- a/{fname}\n+++ b/{fname}\n{patch}")
                    if patches:
                        diff_text = "\n".join(patches)
            except Exception as exc:
                import logging
                logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)

    if not diff_text:
        for work_dir in search_dirs:
            try:
                res = run_cmd(["git", "-C", work_dir, "diff", "HEAD", "--"] + files)
                if res.returncode == 0 and res.stdout.strip():
                    diff_text = res.stdout
                    break
            except Exception as exc:
                import logging
                logging.getLogger(__name__).debug("Suppressed exception (%s)", type(exc).__name__)
    return diff_text


def scan_regex_secrets(diff: str) -> list[str]:
    """Scan diff text for dangerous concrete secret patterns."""
    hits = []
    for line in diff.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            for pat, label in SECRET_PATTERNS:
                if re.search(pat, line):
                    # Do not copy any part of a potential credential into CI logs.
                    hits.append(label)
    return hits


def _model_chain(family: str) -> list[str]:
    """Ordered model fallback chain for a provider family (env override first).

    Free-tier quotas differ per model; when the primary model of a key is
    exhausted (HTTP 429), the same key is retried on the next model in the
    chain instead of being written off.
    """
    env_names = {
        "gemini": ("EVALUATOR_GEMINI_MODEL", "GEMINI_MODEL"),
        "groq": ("EVALUATOR_GROQ_MODEL", "GROQ_MODEL"),
        "openai": ("EVALUATOR_OPENAI_MODEL",),
        "openrouter": ("EVALUATOR_OPENROUTER_MODEL",),
        "deepseek": ("EVALUATOR_DEEPSEEK_MODEL",),
        "mistral": ("EVALUATOR_MISTRAL_MODEL",),
    }
    defaults = {
        "gemini": ("gemini-flash-lite-latest", "gemini-2.5-flash"),
        "groq": ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"),
        "openai": ("gpt-4o-mini",),
        "openrouter": ("meta-llama/llama-3.3-70b-instruct:free",),
        "deepseek": ("deepseek-chat",),
        "mistral": ("mistral-small-latest",),
    }
    chain: list[str] = []
    for name in env_names.get(family, ()):
        val = os.environ.get(name, "").strip()
        if val and val not in chain:
            chain.append(val)
    for model in defaults.get(family, ()):
        if model not in chain:
            chain.append(model)
    return chain


def _family_url(family: str, model: str) -> str:
    """Provider endpoint for a family; the Gemini URL embeds the model name."""
    if family == "gemini":
        return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    return {
        "groq": "https://api.groq.com/openai/v1/chat/completions",
        "openai": "https://api.openai.com/v1/chat/completions",
        "openrouter": "https://openrouter.ai/api/v1/chat/completions",
        "deepseek": "https://api.deepseek.com/v1/chat/completions",
        "mistral": "https://api.mistral.ai/v1/chat/completions",
    }[family]

def _get_api_providers() -> list[dict[str, str]]:
    """Return available LLM providers in rotation order.

    The gate uses SupremeAI's API pool directly. Sources, in order:
      1. ``LLM_PROVIDER_KEYS`` JSON (the unified pool synced from Infisical).
      2. Every Infisical-exported env key per provider family: the base key
         (``GEMINI_API_KEY``), numbered variants (``GEMINI_API_KEY_2``..``_12``),
         documented aliases (``GOOGLE_API_KEY``) and comma pools
         (``GROQ_API_KEYS``).

    Each key is emitted as its own entry, so the caller keeps checking keys
    until one returns a valid verdict - a 429/403/401 on one key never aborts
    the whole provider. ``EVALUATOR_MAX_KEYS_PER_PROVIDER`` caps keys tried per
    provider.
    """
    providers: list[dict[str, str]] = []
    seen_keys: set[str] = set()

    def _add(provider_name: str, key: str, url: str, model: str, slot: str) -> None:
        identity = (provider_name, key, model)
        if not key or identity in seen_keys:
            return
        seen_keys.add(identity)
        providers.append({
            "name": provider_name,
            "key": key,
            "url": url,
            "model": model,
            "slot": slot,
        })

    raw_max = os.environ.get("EVALUATOR_MAX_KEYS_PER_PROVIDER", "").strip()
    try:
        max_keys = max(1, int(raw_max)) if raw_max else None
    except ValueError:
        max_keys = None

    # 0. K1.2 unified-first route (owner unified-key plan) — SUPREMEAI_API_KEY +
    #    SUPREMEAI_LLM_ENDPOINT/SUPREMEAI_CORE_URL থাকলে প্ল্যাটফর্মের OpenAI-compatible
    #    লেন সবার আগে; অনুপস্থিত হলে নিচের legacy পুলগুলোই আজকের মতো চলে (cutover-safe)।
    route = unified_llm_route()
    if route:
        _add("supremeai", route[1], route[0],
             os.environ.get("SUPREMEAI_EVAL_MODEL", "").strip() or "auto",
             UNIFIED_TOKEN_ENV)

    # 1. Unified API pool JSON (LLM_PROVIDER_KEYS) from Infisical.
    # Model selection matches the gateway: this deployment's gemini-2.5-flash
    # free-tier quota is exhausted, so the primary default is flash-lite and
    # every family gets an ordered fallback-model chain tried per key.
    raw_pool = os.environ.get("LLM_PROVIDER_KEYS", "").strip()
    if raw_pool:
        try:
            pool_data = json.loads(raw_pool)
            if not isinstance(pool_data, dict):
                raise ValueError("Invalid provider pool shape")
            for pname, entries in pool_data.items():
                items = entries if isinstance(entries, list) else [entries]
                family = str(pname).lower()
                chain = _model_chain(family)
                for item in items:
                    if isinstance(item, dict) and item.get("key"):
                        model = str(item.get("model") or (chain[0] if chain else ""))
                        url = str(item.get("url") or (_family_url(family, model) if model else ""))
                        _add(str(pname), str(item["key"]), url, model,
                             f"LLM_PROVIDER_KEYS[{pname}]")
                    elif isinstance(item, str) and item.strip() and chain:
                        _add(str(pname), item.strip(),
                             _family_url(family, chain[0]), chain[0],
                             f"LLM_PROVIDER_KEYS[{pname}]")
        except (ValueError, TypeError) as exc:
            # বাংলা: গোপন pool payload log না করে অকার্যকর configuration জানাই।
            print(f"::warning::Invalid LLM provider pool ({type(exc).__name__}); semantic review unavailable.", file=sys.stderr)
            return []

    # 2. Every Infisical-exported env key - walk the whole vault pool per
    #    family, emitting one entry per (key, model) so an exhausted model on
    #    a healthy key is retried on the family's fallback model. Sources
    #    include the gateway's documented aliases (provider_chain.py) and
    #    .env.example names, because the vault may store a family's key under
    #    any of them.
    provider_key_env = lambda family: f"SUPREMEAI_PROVIDER_KEY_{family.upper()}"
    env_key_sources = {
        "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_AI_API_KEY", "GEMINI_TOKEN", "JULES_API_KEY", provider_key_env("gemini"), "GEMINI_API_KEYS"),
        "groq": ("GROQ_API_KEY", provider_key_env("groq"), "GROQ_API_KEYS"),
        "openai": ("OPENAI_API_KEY", provider_key_env("openai"), "OPENAI_API_KEYS"),
        "openrouter": ("OPENROUTER_API_KEY", provider_key_env("openrouter"), "OPENROUTER_API_KEYS"),
        "deepseek": ("DEEPSEEK_API_KEY", provider_key_env("deepseek"), "DEEPSEEK_API_KEYS"),
        "mistral": ("MISTRAL_API_KEY", provider_key_env("mistral"), "MISTRAL_API_KEYS"),
    }
    for family, sources in env_key_sources.items():
        for model in _model_chain(family):
            for source in sources:
                for env_name, raw_val in iter_numbered_keys(source):
                    tokens = [t.strip() for t in raw_val.split(",")] if "," in raw_val else [raw_val]
                    for token in tokens:
                        _add(family, token, _family_url(family, model), model, env_name)

    if max_keys is not None:
        capped: list[dict[str, str]] = []
        # The cap is per (provider, model): every model in the family chain
        # gets its own budget, so fallback models are never crowded out.
        per_provider: dict[tuple[str, str], int] = {}
        for entry in providers:
            bucket = (entry["name"], entry["model"])
            used = per_provider.get(bucket, 0)
            if used >= max_keys:
                continue
            per_provider[bucket] = used + 1
            capped.append(entry)
        providers = capped
    return providers


def call_llm_provider(provider: dict[str, str], prompt: str) -> str | None:
    """Call an LLM provider and return response text or None."""
    try:
        if provider["name"] == "gemini":
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.0, "maxOutputTokens": 600},
            }
            headers = {"Content-Type": "application/json", "x-goog-api-key": provider["key"]}
        else:
            payload = {
                "model": provider["model"],
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.0,
                "max_tokens": 600,
            }
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {provider['key']}"}

        req = urllib.request.Request(
            provider["url"],
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=LLM_TIMEOUT_SECONDS) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        if provider["name"] == "gemini":
            return data["candidates"][0]["content"]["parts"][0]["text"]
        return data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as exc:
        print(f"Warning: LLM provider {provider['name']} failed (HTTP {exc.code})")
        return None
    except Exception as exc:
        print(f"Warning: LLM provider {provider['name']} failed ({type(exc).__name__})")
        return None


def parse_llm_verdict(raw: str | None) -> dict[str, Any] | None:
    """Parse JSON verdict from raw LLM output."""
    if not raw:
        return None
    text = raw.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except Exception:
        return None


def run_semantic_verification(files: list[str], diff: str, title: str = "") -> dict[str, Any]:
    """Execute semantic verification via LLM or deterministic fallback."""
    # Missing evidence can never prove that a high-risk patch is safe.
    if not diff.strip():
        return {"approved": False, "security_verdict": "UNKNOWN", "anti_bloat_verdict": "UNKNOWN",
                "reasons": ["High-risk diff unavailable; semantic verification not performed"],
                "confidence": "unverified"}
    # বাংলা: বড় diff-ও গোপন credential-এর deterministic scan থেকে বাদ নয়।
    # এটি semantic review নয়; পুরো diff-এর scan clean হলেও বড় diff আটকে থাকবে।
    secret_hits = scan_regex_secrets(diff)
    if secret_hits:
        return {
            "approved": False,
            "security_verdict": "FAIL",
            "anti_bloat_verdict": "UNKNOWN",
            "reasons": [f"Concrete secret pattern detected: {hit}" for hit in secret_hits],
            "confidence": "deterministic-regex",
        }
    if len(diff) > DIFF_CHAR_LIMIT:
        return {"approved": False, "security_verdict": "UNKNOWN", "anti_bloat_verdict": "UNKNOWN",
                "reasons": ["Diff exceeds semantic review limit; manual review required"],
                "confidence": "unverified"}

    # 2. Check for test files in changes
    has_test = any(re.search(r"tests?|test_.*\.py$", f, re.IGNORECASE) for f in files)

    # 3. Attempt LLM Pool (only when non-empty diff text is available)
    # Never transmit code to an external provider by default or incur API costs.
    # Enabling this requires an explicit repository policy for privacy and cost.
    providers = (_get_api_providers()
                 if os.getenv("SEMANTIC_VERIFIER_ALLOW_EXTERNAL_DIFF", "").lower() == "true"
                 else [])
    prompt = (
        "You are SupremeAI's Senior Security & Architecture Gatekeeper.\n"
        "Analyze the following High-Risk PR diff against these 3 strict criteria:\n"
        "1. Security: Zero hardcoded secrets, no permission bypass, no IDOR, safe database migrations.\n"
        "2. Anti-Bloat: Minimal surgical patch satisfying Occam's razor. No dead code or sprawling layers.\n"
        "3. Anti-Regression: Logical correctness and absence of breaking side-effects.\n\n"
        "Output ONLY a raw JSON object with no markdown formatting or prose:\n"
        "{\n"
        '  "approved": true or false,\n'
        '  "security_verdict": "PASS" or "FAIL",\n'
        '  "anti_bloat_verdict": "PASS" or "FAIL",\n'
        '  "reasons": ["<short reason 1>", "<short reason 2>"],\n'
        '  "summary": "<concise 1-line verdict summary>"\n'
        "}\n\n"
        f"PR Title: {title}\n"
        f"High Risk Files: {files}\n"
        f"Diff:\n{diff}\n"
    )

    total = len(providers)
    for attempt, prov in enumerate(providers, start=1):
        slot = prov.get("slot") or prov["name"]
        print(f"[API-POOL] Checking key {attempt}/{total} ({prov['name']} via {slot})")
        raw_res = call_llm_provider(prov, prompt)
        parsed = parse_llm_verdict(raw_res)
        if (isinstance(parsed, dict) and type(parsed.get("approved")) is bool
                and parsed.get("security_verdict") in ("PASS", "FAIL")
                and parsed.get("anti_bloat_verdict") in ("PASS", "FAIL")):
            parsed["approved"] = (parsed["approved"] and parsed["security_verdict"] == "PASS"
                                  and parsed["anti_bloat_verdict"] == "PASS")
            # Model output may echo code, secrets, or workflow commands.
            parsed.pop("summary", None)
            parsed["reasons"] = ["External semantic verdict received; inspect review evidence separately"]
            parsed["confidence"] = f"llm-verified ({prov['name']})"
            print(f"[API-POOL] Valid API key found on attempt {attempt}/{total} ({slot}); failover stopped.")
            return parsed
        print(f"[API-POOL] Key {slot} produced no valid verdict; trying next pool key.")

    # A clean secret regex is not a semantic security or anti-bloat review.
    # Slot names (never values) go into the annotation so the pool inventory
    # is diagnosable even when Actions log storage is unavailable.
    _slots = ", ".join(
        f"{p.get('name', '?')}:{p.get('slot', 'unknown')}[{p.get('model', '?')}]" for p in providers[:12]
    )
    print(f"::warning::Semantic review unavailable ({total} provider key(s) checked, none valid; pool: {_slots}); high-risk PR not verified.")
    return {
        "approved": False,
        "security_verdict": "UNKNOWN",
        "anti_bloat_verdict": "UNKNOWN",
        "reasons": ["Semantic review unavailable; secret regex alone is insufficient"],
        "confidence": "unverified",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="SupremeAI AI Semantic PR Verifier Gate")
    parser.add_argument("--pr", help="Pull request number to evaluate")
    parser.add_argument("--files", nargs="*", help="Explicit list of files to evaluate")
    parser.add_argument("--dry-run", action="store_true", help="Print evaluation without exiting 1 on failure")
    args = parser.parse_args()

    files = args.files or []
    if args.pr:
        # Explicit caller files cannot override the real PR evidence.
        try:
            files = get_pr_files(args.pr) if shutil.which("gh") else []
        except Exception as exc:
            print(f"::warning::PR file evidence unavailable ({type(exc).__name__})", file=sys.stderr)
            files = []

    if not files and not args.pr:
        files = get_changed_files_from_git()

    if not files:
        if args.pr:
            print("::error::PR changed-file evidence unavailable; verification not performed.")
            return 1
        print("✅ [AI-VERIFIER] No local changed files detected. Gate PASSED.")
        return 0

    risk_level, risky_files = classify_pr_risk(files)

    print("=======================================================================")
    print("SupremeAI AI Semantic PR Verification Gate")
    print(f"Risk Level: {risk_level}")
    print(f"Total Files Changed: {len(files)}")
    print("=======================================================================")

    # LOW RISK SHORT-CIRCUIT (Instant zero-quota pass)
    if risk_level == "LOW":
        print("✅ [AI-VERIFIER] PR is Low Risk (no core security or migration files modified).")
        print("⚡ Approved immediately without external LLM compute. Gate PASSED.")
        return 0

    # HIGH RISK ENFORCEMENT
    print(f"⚠️ [AI-VERIFIER] HIGH RISK FILES DETECTED ({len(risky_files)}):")
    for rf in risky_files[:10]:
        print(f"   • {json.dumps(rf, ensure_ascii=True)}")
    if len(risky_files) > 10:
        print(f"   ... and {len(risky_files) - 10} more.")

    print("\n🔍 Extracting diff for semantic audit...")
    diff = get_diff_text(risky_files, pr_number=str(args.pr) if args.pr else None)
    verdict = run_semantic_verification(risky_files, diff, title=f"PR #{args.pr or 'Local'}")

    print("───────────────────────────────────────────────────────────────────────")
    print(f"Verdict: {'✅ APPROVED' if verdict.get('approved') else '❌ REJECTED'}")
    print(f"Confidence: {verdict.get('confidence')}")
    print(f"Security: {verdict.get('security_verdict')}")
    print(f"Anti-Bloat: {verdict.get('anti_bloat_verdict')}")
    if verdict.get("summary"):
        print(f"Summary: {verdict.get('summary')}")
    if verdict.get("reasons"):
        print("Reasons:")
        for r in verdict.get("reasons", []):
            print(f"   - {r}")
    print("───────────────────────────────────────────────────────────────────────")

    if not verdict.get("approved"):
        if args.dry_run:
            print("⚠️ [AI-VERIFIER] Rejected in dry-run mode (exit 0).")
            return 0
        if verdict.get("confidence") == "unverified":
            print("::error::AI semantic review incomplete; high-risk PR remains unverified. Review the evidence and limits; no approval was granted.")
        else:
            print("::error::AI semantic verification rejected the high-risk PR; review the reported finding.")
        return 1

    print("✅ [AI-VERIFIER] High-risk semantic verification successfully PASSED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

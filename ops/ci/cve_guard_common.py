"""cve_guard_common.py — CVE-guard ট্রায়োর শেয়ার্ড pure-হেল্পার (#2226 D5).

বাংলা মন্তব্য: js/npm/py_dep_cve_guard-এর copy-কৃত ফাংশনগুলোর একমাত্র উৎস এখানে।
GUARD_TAG/ECOSYSTEM/BASELINE_PATH/LOCK মান guard-নির্দিষ্ট, তাই সেগুলো প্যারামিটার
হিসেবে ঢোকানো হয় (প্রতিটি guard-এ ১–৩ লাইনের adapter থাকে, যুক্তি নয়)। stdlib-only;
`spec_from_file_location` দিয়ে load করলেও (bump_candidate_probe) চলে — তাই কোনো
repo-প্যাকেজ import নেই।
"""

from __future__ import annotations

import json
import subprocess  # nosec B404 - static list-argv git helper, shell=False
import time
import urllib.request
from pathlib import Path

# OSV querybatch SSOT — তিনটি js/npm guard একই endpoint/chunk/retry/timeout মান ব্যবহার করে।
OSV_QUERYBATCH = "https://api.osv.dev/v1/querybatch"
OSV_CHUNK = 250
OSV_TIMEOUT = 120
OSV_RETRIES = 3


def evidence(tag: str, msg: str) -> None:
    """প্রতিটি guard নিজের GUARD_TAG দিয়ে এটি কল করে (copy-কৃত print নয়)।"""
    print(f"{tag} {msg}")


def subprocess_run(cmd: list[str], cwd: Path) -> str:
    proc = subprocess.run(  # nosec B603 - static list-argv tool invocation, shell=False
        cmd, cwd=cwd, capture_output=True, text=True, timeout=30, check=False
    )
    return proc.stdout


def git_head(repo_root: Path) -> str:
    try:
        out = subprocess_run(
            ["git", "log", "-1", "--format=%h %ad", "--date=short"], cwd=repo_root
        )
        return out.strip() or "unknown"
    except Exception as exc:  # provenance is best-effort, recorded as evidence
        return f"unknown (git probe failed: {exc.__class__.__name__})"


def load_baseline_at(
    repo_root: Path, baseline_path: Path
) -> tuple[dict[str, list[str]], dict]:
    """Load the versioned baseline. Unreadable baseline is fail-closed drift."""
    path = repo_root / baseline_path
    if not path.is_file():
        raise FileNotFoundError(
            f"baseline missing: {baseline_path} (run --baseline to create)"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    findings = data.get("findings")
    if not isinstance(findings, dict):
        raise ValueError("baseline malformed: 'findings' must be an object")
    clean: dict[str, list[str]] = {}
    for pair, ids in findings.items():
        if not isinstance(pair, str) or not isinstance(ids, list):
            raise ValueError("baseline malformed: findings must be pair -> id list")
        clean[pair] = [str(i) for i in ids]
    return clean, data.get("meta", {})


def query_osv_batch_at(
    pairs: list[tuple[str, str]],
    endpoint: str,
    ecosystem: str,
    *,
    chunk: int = OSV_CHUNK,
    retries: int = OSV_RETRIES,
    timeout: int = OSV_TIMEOUT,
) -> dict[tuple[str, str], list[str]]:
    """One querybatch POST per `chunk` pairs; returns pair -> advisory ids.

    Raises RuntimeError after `retries` failed attempts on any chunk — the
    honest-skip decision lives in each guard's evaluate().
    """
    queries = [
        {"package": {"name": name, "ecosystem": ecosystem}, "version": version}
        for name, version in pairs
    ]
    found: dict[tuple[str, str], list[str]] = {}
    for start in range(0, len(queries), chunk):
        batch = queries[start:start + chunk]
        body = json.dumps({"queries": batch}).encode("utf-8")
        response: dict = {}
        last_error: Exception | None = None
        for attempt in range(retries):
            try:
                req = urllib.request.Request(
                    endpoint,
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
                    response = json.loads(resp.read().decode("utf-8"))
                last_error = None
                break
            except Exception as exc:  # retried below, evidence kept
                last_error = exc
                if attempt < retries - 1:
                    time.sleep(2 * (attempt + 1))
        if last_error is not None:
            raise RuntimeError(
                f"OSV querybatch unreachable after {retries} attempt(s): {last_error}"
            )
        results = response.get("results")
        if not isinstance(results, list) or len(results) != len(batch):
            raise ValueError(
                f"OSV querybatch response malformed: expected {len(batch)} results"
            )
        for query, result in zip(batch, results):
            vulns = (result or {}).get("vulns") or []
            if not vulns:
                continue
            key = (query["package"]["name"], query["version"])
            ids = sorted({str(v.get("id")) for v in vulns if v.get("id")})
            if ids:
                found[key] = ids
        if start + chunk < len(queries):
            time.sleep(1.0)
    return found


def compare_ratchet(
    current: dict[str, list[str]], baseline: dict[str, list[str]]
) -> tuple[list[dict], list[dict]]:
    """Shrink-only ratchet compare: current pairs -> baselined advisory ids.

    drift: new pair, or an id inside a known pair that the baseline omits.
    improvements: baselined ids/pairs that disappeared (shrink-the-floor
    hints — the baseline entry may be removed in the same change).

    Shared verbatim by the js/npm/py CVE guards (#2226 D5 completion).
    Each guard's evaluate()/build_baseline_report() stay guard-specific:
    their surfaces (lockfile shapes, key formats) legitimately differ.
    """
    drift: list[dict] = []
    improvements: list[dict] = []
    for pair in sorted(current):
        cur = list(current[pair])
        base = baseline.get(pair, [])
        new_ids = [i for i in cur if i not in base]
        if not base:
            drift.append({"pair": pair, "ids": new_ids, "kind": "new-pair"})
        elif new_ids:
            drift.append({"pair": pair, "ids": new_ids, "kind": "new-id"})
    for pair in sorted(baseline):
        gone = [i for i in baseline[pair] if i not in current.get(pair, [])]
        if gone or pair not in current:
            remaining = current.get(pair, [])
            improvements.append(
                {"pair": pair, "resolved_ids": gone, "remaining": remaining}
            )
    return drift, improvements

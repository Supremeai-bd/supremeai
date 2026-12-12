"""self_heal_common — স্তর ২ (deterministic) ও স্তর ৩ (AI) fixer-এর নিরাপদ ভিত্তি (#2094, #2190)।

বাংলা মন্তব্য — threat model ও contract:
- **Fork PR কখনো নয়** (`isCrossRepository`) — বাইরের author-এর কোড/লেখা secret-এর কাছে যায় না।
  same-repo branch-এর author-এর আগে থেকেই write access আছে (pull_request CI তাদের secret দেয়),
  তাই same-repo PR-এ ট্রাস্ট-সীমানা বাড়ে না।
- **Token কখনো ডিস্কে নয়**: clone/push প্রতি-কমান্ড `-c http.extraheader` দিয়ে — `.git/config`-এ
  বা clone URL-এ token থাকে না।
- **PR-এর কোড চালাতে হলে** (`run_untrusted`): scrubbed env (কোনো token/LLM key নয়), নতুন process
  session, শেষে পুরো process-group kill — পটভূমিতে কিছু টিকে থাকে না।
- **Push সবসময় আলাদা পরিষ্কার clone থেকে** (`push_files`): PR কোড যে ডিরেক্টরিতে চলেছে সেখান থেকে
  কখনো push নয় (`.git/config`/hooks বিকৃতির পথ বন্ধ); hooks বন্ধ; parent = যাচাই করা head SHA,
  তাই author মাঝে push করলে non-fast-forward → আমরা হার মানি (race-safe)।
- **Cap প্রতি PR-এ মোট** (প্রতি SHA-তে নয়): bot push নতুন SHA বানায় — per-SHA cap হলে
  push→লাল→push অসীম লুপ হত।
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import signal
import subprocess  # nosec B404 - static list-argv git/gh invocations only
import tempfile
from pathlib import Path
from typing import Any

import ci_failure_evidence as evidence  # বাংলা: script-mode sibling import (scripts/ci import-পথের প্রথমে)

BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
_SAFE_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "PYTHONIOENCODING", "SYSTEMROOT")


def gh_bin() -> str:
    path = shutil.which("gh")
    if not path:
        raise subprocess.CalledProcessError(127, ["gh"], stderr="gh CLI not found on PATH")
    return path


def gh_json(args: list[str], *, timeout: int = 60) -> Any:
    out = subprocess.run([gh_bin(), *args], text=True, capture_output=True,  # nosec B603 - list-argv
                         timeout=timeout, check=True).stdout
    return json.loads(out or "null")


def marker_total(comments: list[str], marker: str) -> int:
    """বাংলা: `<!-- {marker}:<sha12>:N -->` — PR-এর সব SHA মিলিয়ে কতবার চেষ্টা হয়েছে (মোট cap-এর জন্য)।"""
    pattern = re.compile(rf"<!--\s*{re.escape(marker)}:[0-9a-fA-F]+:\d+\s*-->")
    return sum(len(pattern.findall(body or "")) for body in comments)


def eligible(pr: dict[str, Any]) -> bool:
    """বাংলা: draft/fork/head-ছাড়া PR কখনো self-heal নয়।"""
    return bool(pr.get("headRefOid")) and bool(pr.get("headRefName")) \
        and not pr.get("isDraft") and not pr.get("isCrossRepository")


def list_failed_prs(repo: str, *, label: str = "hold:ci-failed", limit: int = 30) -> list[dict[str, Any]]:
    """বাংলা: label-ধারী খোলা PR + তাদের head-এর সর্বশেষ unified-pipeline run-এর failed job ও annotation।"""
    raw = gh_json(["pr", "list", "--repo", repo, "--state", "open", "--label", label, "--limit", str(limit),
                   "--json", "number,isDraft,isCrossRepository,headRefOid,headRefName,comments"], timeout=120)
    prs: list[dict[str, Any]] = []
    for item in raw or []:
        pr = {**item, "comments": [str(c.get("body") or "") for c in item.get("comments") or []],
              "failed_jobs": [], "evidence": []}
        if eligible(pr):
            _attach_failure(repo, pr)
        prs.append(pr)
    return prs


def _attach_failure(repo: str, pr: dict[str, Any]) -> None:
    # বাংলা: REST API সরাসরি; job id = check-run id (annotation endpoint)।
    url = f"repos/{repo}/actions/workflows/unified-pipeline.yml/runs?head_sha={pr['headRefOid']}&per_page=1"
    runs = (gh_json(["api", url]) or {}).get("workflow_runs") or []
    if not runs or runs[0].get("conclusion") != "failure":
        return
    jobs = (gh_json(["api", f"repos/{repo}/actions/runs/{runs[0]['id']}/jobs?per_page=100"]) or {}).get("jobs") or []
    failed = [j for j in jobs if j.get("conclusion") in ("failure", "timed_out")]
    pr["failed_jobs"] = [str(j.get("name") or "") for j in failed]
    for job in failed[:4]:
        notes = gh_json(["api", f"repos/{repo}/check-runs/{job['id']}/annotations?per_page=50"]) or []
        for note in notes[:20]:
            message = str((note or {}).get("message") or "")[:600]
            if message and (note or {}).get("annotation_level") == "failure" and not evidence.NOISE_RE.match(message):
                pr["evidence"].append({"job": str(job.get("name") or ""), "path": str(note.get("path") or ""),
                                       "message": message})
        # বাংলা (#2220 ধাপ ২): annotation-এ সাধারণত শুধু "exit code 1" — আসল টেস্ট/assert/ফাইল log-এ।
        pr["evidence"] += evidence.job_evidence(repo, job, evidence.gh_runner)


def auth_args(token: str) -> list[str]:
    """বাংলা: প্রতি-কমান্ড auth header — config-এ লেখা হয় না, process-list-এ শুধু base64 header।"""
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return ["-c", f"http.extraheader=AUTHORIZATION: basic {basic}"]


def _git(cwd: str | None, *args: str, token: str = "", timeout: int = 300) -> subprocess.CompletedProcess:
    cmd = ["git", "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}", "-c", "core.hooksPath=/dev/null",
           *(auth_args(token) if token else []), *(["-C", cwd] if cwd else []), *args]
    return subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, check=False)  # nosec B603


def checkout(remote: str, branch: str, head_sha: str, dest: str, *, token: str = "") -> bool:
    """বাংলা: branch-এর shallow clone, ঠিক `head_sha`-তে detached (অন্য কিছু হলে False)।"""
    if _git(None, "clone", "--quiet", "--depth=1", "--branch", branch, remote, dest, token=token).returncode:
        return False
    # বাংলা: planning-এর পর head সরলে False — পুরনো head-এ fix নয়
    return _git(dest, "rev-parse", "HEAD").stdout.strip() == head_sha


def run_untrusted(cmd: list[str], cwd: str, *, timeout: int = 300) -> subprocess.CompletedProcess:
    """বাংলা: PR-এর কোড চালানো — secret-মুক্ত env, আলাদা session, শেষে পুরো group kill।"""
    env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    env["HOME"] = cwd
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE,  # nosec B603
                            stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        out = "timeout"
        proc.returncode = 124
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        if proc.poll() is None:
            proc.wait()
    return subprocess.CompletedProcess(cmd, proc.returncode, out or "", "")


def push_files(remote: str, branch: str, head_sha: str, files: dict[str, str], message: str,
               *, token: str = "") -> str:
    """বাংলা: পরিষ্কার clone-এ শুধু `files` লিখে commit → `branch`-এ push।

    Return: pushed | no_change | race_lost | error।
    """
    with tempfile.TemporaryDirectory() as tmp:
        clean = str(Path(tmp, "clean"))
        if not checkout(remote, branch, head_sha, clean, token=token):
            return "race_lost"
        for rel, content in files.items():
            target = Path(clean, rel)
            if Path(clean).resolve() not in target.resolve().parents or target.is_symlink():
                return "error"  # বাংলা: path traversal/symlink — কখনো নয়
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        if not _git(clean, "status", "--porcelain").stdout.strip():
            return "no_change"
        if _git(clean, "add", "--", *files).returncode or _git(clean, "commit", "--quiet", "-m", message).returncode:
            return "error"
        push = _git(clean, "push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", token=token)
        if push.returncode == 0:
            return "pushed"
        text = (push.stderr or "").lower()
        return "race_lost" if ("fetch first" in text or "non-fast-forward" in text or "rejected" in text) else "error"


def comment(repo: str, number: int, body: str, *, dry_run: bool) -> None:
    if dry_run:
        print(f"[dry-run] comment #{number}: {body[:80]}")
        return
    subprocess.run([gh_bin(), "pr", "comment", str(number), "--repo", repo, "--body", body],  # nosec B603
                   text=True, capture_output=True, timeout=60, check=False)

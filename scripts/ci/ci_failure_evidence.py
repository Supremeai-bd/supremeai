#!/usr/bin/env python3
"""CI failure evidence from job logs, not only annotations (#2220 phase 2).

বাংলা মন্তব্য — কেন:
  pytest/guard লাল হলে GitHub annotation-এ প্রায় সবসময় শুধু "Process completed with exit code 1" (path
  `.github`) থাকে — কোন টেস্ট, কোন assert, কোন ফাইল তা থাকে না। তাই স্তর-৩ AI (`bounded_ai_fixer`) এতদিন
  প্রমাণ ছাড়াই patch চাইত (মাপা: একটিও কাজের patch নয়), আর infra/কোড বাছাই-ও অন্ধ ছিল।
  এখানে job log (Actions REST `actions/jobs/<id>/logs`, শুধু পড়া) থেকে pytest-এর `FAILED`/`ERROR` লাইন,
  `E   ` assert লাইন, `path:line:` রেফারেন্স আর `Error:` লাইন ছেঁকে ছোট, সীমিত প্রমাণ বানানো হয়।

নিরাপত্তা: log PR-কোডের আউটপুট — **untrusted data**; prompt-এ ব্যবহারকারী অংশ untrusted হিসেবেই যায়।
GitHub log-এ secret আগেই mask থাকে; তবু আকার সীমিত (MAX_LINES/MAX_CHARS) আর path শুধু repo-relative।
"""

from __future__ import annotations

import re
import subprocess  # nosec B404 - static list-argv gh invocation only
from typing import Any, Callable

MAX_LINES = 24
MAX_CHARS = 3000
#: বাংলা: কাজের কিছু বলে না — evidence থেকে বাদ।
NOISE_RE = re.compile(r"^Process completed with exit code \d+\.?$|^The job was not started", re.IGNORECASE)
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ?")
_FAILED_RE = re.compile(r"^(FAILED|ERROR) ([\w./-]+\.py)(?:::([^\s]+))?(?: - (.*))?$")
_E_RE = re.compile(r"^E {2,}\S.*")
_REF_RE = re.compile(r"^([\w][\w./-]*\.(?:py|ts|tsx|js|mjs|yml|yaml|json|toml|sh)):(\d+)(?::\d+)?:? (.+)$")
_ERRWORD_RE = re.compile(r"(?:^|\s)(?:\w*Error|error|FAIL|✗|❌)\b[:\s]")
_SAFE_PATH_RE = re.compile(r"^(?!/)(?!.*\.\.)[\w][\w./-]*$")

Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def _clean(line: str) -> str:
    return _TS_RE.sub("", line.rstrip("\r\n")).removeprefix("##[error]")


def parse_log(text: str) -> dict[str, Any]:
    """বাংলা: log থেকে {tests, lines, paths} — সীমিত, ক্রম-রক্ষিত, ডুপ্লিকেট-মুক্ত।"""
    tests: list[str] = []
    lines: list[str] = []
    paths: list[str] = []

    def keep(line: str) -> None:
        if line not in lines and len(lines) < MAX_LINES:
            lines.append(line[:300])

    def add_path(path: str) -> None:
        if _SAFE_PATH_RE.match(path) and path not in paths and not path.startswith((".github/", "home/")):
            paths.append(path)

    for raw in text.splitlines():
        line = _clean(raw).strip()
        if not line or NOISE_RE.match(line) or line.startswith(("##[group]", "##[endgroup]", "::")):
            continue
        failed = _FAILED_RE.match(line)
        ref = _REF_RE.match(line)
        if failed:
            tests.append(f"{failed.group(2)}::{failed.group(3) or ''}".rstrip(":"))
            add_path(failed.group(2))
            keep(line)
        elif _E_RE.match(line):
            keep(line)
        elif ref:
            add_path(ref.group(1))
            keep(line)
        elif _ERRWORD_RE.search(line):
            keep(line)
    body = "\n".join(lines)
    return {"tests": list(dict.fromkeys(tests))[:20], "lines": lines,
            "excerpt": body[:MAX_CHARS], "paths": paths[:10]}


def job_log(repo: str, job_id: int | str, run: Runner) -> str:
    """বাংলা: একটি job-এর পুরো log (শুধু পড়া); না পেলে খালি — evidence fail-open, সিদ্ধান্ত নয়।"""
    try:
        res = run(["gh", "api", f"repos/{repo}/actions/jobs/{job_id}/logs"])
    except (OSError, subprocess.SubprocessError):
        return ""
    return res.stdout if res.returncode == 0 and isinstance(res.stdout, str) else ""


def job_evidence(repo: str, job: dict[str, Any], run: Runner) -> list[dict[str, str]]:
    """বাংলা: bounded_ai_fixer-এর evidence-আকৃতি: [{job, path, message}] — log থেকে।"""
    parsed = parse_log(job_log(repo, job.get("id", ""), run))
    name = str(job.get("name") or "")
    if not parsed["lines"]:
        return []
    paths = parsed["paths"] or [""]
    evidence = [{"job": name, "path": paths[0], "message": parsed["excerpt"]}]
    evidence += [{"job": name, "path": path, "message": "(referenced in the failing log above)"} for path in paths[1:6]]
    return evidence


def gh_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=60)  # nosec B603 - list-argv gh

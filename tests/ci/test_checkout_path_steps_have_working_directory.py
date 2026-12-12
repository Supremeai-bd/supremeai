"""বাংলা: checkout ভিন্ন ডিরেক্টরিতে হলে প্রতিটি `scripts/…` step-কে সেখানে যেতে হবে।

মাপা ঘটনা (২০২৬-১২-১১, PR #2185): `merge-verified-pr` জবে checkout হয়
`path: _verifier-base`-এ, কিন্তু "Release the owner-review hold" step-এ
`working-directory` ছিল না। ফলে `python3 scripts/ci/apply_label.py` রুট থেকে
খোঁজা হচ্ছিল ⇒ python `exit 2` (ফাইল নেই) ⇒ step লাল ⇒ "Merge Verified PR"
লাল ⇒ PR-এ `hold:ci-failed` — অথচ লেবেল লেখার অনুমতি ঠিকই ছিল।

এই টেস্ট সেই শ্রেণির বাগ ধরে: কোনো job-এর **সব** checkout একই সাবডিরে-তে গেলে,
আর কোনো step-এ `defaults.run.working-directory` না থাকলে, যে step রিপো-আপেক্ষিক
পাথ (`scripts/`, `tests/`, `core/`, …) চালায় তার নিজের `working-directory`
থাকতেই হবে — অথবা স্পষ্ট পূর্ণ পাথ (`$GITHUB_WORKSPACE/...`) ব্যবহার করতে হবে।

Job-লেভেল `defaults.run.working-directory` থাকলে সেই job বাদ (সেখানে ইতিমধ্যেই
ঠিকানা ঠিক)। দুটো ভিন্ন checkout path থাকলে ambiguity-তে fail করি না — তখন
step-ভিত্তিক নিয়ম প্রযোজ্য নয় বলেই ধরি।
"""
from __future__ import annotations

import re

from workflow_split_support import unified_jobs  # noqa: E402 — split workflow loader

# বাংলা: রিপো-আপেক্ষিক প্রথম সেগমেন্ট — এগুলো রুট থেকে চালালে ভুল ডিরেক্টরিতে খোঁজা হয়।
REPO_RELATIVE = (
    r"scripts|tests|core|gateway|browser|config|docs|deploy|frontend|supabase|\.github"
)
# বাংলা: `python3 scripts/x.py`, `bash scripts/y.sh`, `npx --prefix . ...`
PATH_CALL = re.compile(rf"(?:^|[\s\"'])(?:{REPO_RELATIVE})/")


def _checkout_paths(job: dict) -> set[str]:
    paths = set()
    for step in job.get("steps", []):
        uses = str(step.get("uses") or "")
        if not uses.startswith("actions/checkout"):
            continue
        paths.add(str((step.get("with") or {}).get("path") or ".").strip("/") or ".")
    return paths


def _job_default_wd(job: dict) -> str | None:
    try:
        return (job.get("defaults") or {}).get("run", {}).get("working-directory")
    except AttributeError:  # malformed YAML — অন্য guard-এর কাজ, এখানে উঁকি দিই না
        return None


def _offenders(name: str, job: dict) -> list[str]:
    if _job_default_wd(job):
        return []
    paths = _checkout_paths(job)
    if len(paths) != 1:
        return []
    (checkout_wd,) = paths
    if checkout_wd == ".":
        return []  # checkout রুটেই — step-ও রুটে, ঠিকানায় কোনো ফাঁক নেই
    bad = []
    for step in job.get("steps", []):
        run = step.get("run")
        if not isinstance(run, str) or not PATH_CALL.search(run):
            continue
        if "$GITHUB_WORKSPACE" in run or "${{ github.workspace }}" in run:
            continue  # স্পষ্ট পূর্ণ পাথ — ঠিকানা অনুমান করে না
        wd = step.get("working-directory")
        if wd is None:
            bad.append(f"{name}:{str(step.get('name'))[:60]}")
            continue
        if str(wd).strip("/") != checkout_wd:
            bad.append(f"{name}:{str(step.get('name'))[:60]} (wd={wd})")
    return bad


def test_every_script_step_runs_where_the_checkout_is():
    bad: list[str] = []
    for name, job in unified_jobs().items():
        bad.extend(_offenders(name, job))
    assert not bad, (
        "checkout সাবডিরে-তে, কিন্তু step-এ working-directory নেই ⇒ python exit 2 "
        "(ফাইল নেই) এবং লাল step — #2185-এ ঠিক এটাই হয়েছিল: " + ", ".join(bad)
    )


def test_guard_can_actually_fail():
    """বাংলা: নিয়মটা সত্যিই ধরতে পারে কিনা — synthetic job দিয়ে প্রমাণ।"""
    broken = {
        "steps": [
            {"uses": "actions/checkout@v5", "with": {"path": "_verifier-base"}},
            {"name": "no wd", "run": "python3 scripts/ci/apply_label.py remove"},
        ]
    }
    assert _offenders("jm", broken) == ["jm:no wd"]
    fixed = {
        "steps": [
            {"uses": "actions/checkout@v5", "with": {"path": "_verifier-base"}},
            {
                "name": "ok",
                "working-directory": "_verifier-base",
                "run": "python3 scripts/ci/apply_label.py remove",
            },
        ]
    }
    assert _offenders("jm", fixed) == []
    root_checkout = {
        "steps": [
            {"uses": "actions/checkout@v5"},
            {"name": "root ok", "run": "python3 scripts/ci/apply_label.py remove"},
        ]
    }
    assert _offenders("jm", root_checkout) == []

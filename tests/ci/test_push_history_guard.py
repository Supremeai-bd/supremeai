"""বাংলা: push-history guard (#2080) — force-push ও stale-tree ধরা পড়ে কি না।

কেন বাস্তব গিট রেপো: গার্ডের পুরো রায় `git merge-base --is-ancestor`-এর উপর
নির্ভর, তাই mock করা মানে ঠিক যে অংশটা পরীক্ষা করা দরকার সেটাই বাদ দেওয়া।
এখানে tmp_path-এ একটা আসল রিমোট+দুই ক্লোন বানানো হয়, যা আজকের দুর্ঘটনার আকৃতিটাই
(Rule-7 shared feature branch) ফুটিয়ে তোলে।
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.ci import push_history_guard as guard  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    import os

    env = {
        **os.environ,
        "HOME": "/tmp",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    proc = subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=cwd, capture_output=True, text=True, check=True, env=env,
    )
    return proc.stdout.strip()


@pytest.fixture()
def repos(tmp_path: Path) -> dict[str, Path]:
    """বাংলা: origin + agentA + agentB — একই feature ব্রাঞ্চ দুজনে ব্যবহার করছে।"""
    origin = tmp_path / "origin.git"
    origin.mkdir()
    _git(origin, "init", "--bare", "-b", "main")

    seed = tmp_path / "seed"
    _git(tmp_path, "clone", str(origin), str(seed))
    (seed / "a.txt").write_text("one\n", encoding="utf-8")
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "seed")
    _git(seed, "push", "origin", "main")
    _git(seed, "checkout", "-b", "feature")
    _git(seed, "push", "origin", "feature")

    clones = {}
    for name in ("agentA", "agentB"):
        path = tmp_path / name
        _git(tmp_path, "clone", str(origin), str(path))
        _git(path, "checkout", "feature")
        _git(path, "config", "user.email", "t@t")
        _git(path, "config", "user.name", "t")
        clones[name] = path
    return {"origin": origin, "seed": seed, **clones}


def _ref(local: Path, remote: Path, branch: str = "feature") -> tuple[str, str, str, str]:
    return (
        f"refs/heads/{branch}",
        _git(local, "rev-parse", "HEAD"),
        f"refs/heads/{branch}",
        _git(remote, "rev-parse", f"refs/heads/{branch}"),
    )


@pytest.fixture(autouse=True)
def _bind_repo(repos: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    """বাংলা: গার্ডকে ওই ক্লোনে বাঁধি — নইলে সে প্রসেসের cwd (আসল রেপো) দেখে রায় দেয়।"""
    monkeypatch.setattr(guard, "REPO", str(repos["agentA"]))
    return repos


def test_clean_ff_push_passes(repos: dict[str, Path]) -> None:
    """বাংলা: রিমোটের উপরে একটা নতুন কমিট — নিরাপদ fast-forward।"""
    a = repos["agentA"]
    (a / "b.txt").write_text("two\n", encoding="utf-8")
    _git(a, "add", ".")
    _git(a, "commit", "-m", "agentA work")
    ref = _ref(a, repos["origin"])
    assert guard.judge_ref(ref, base="origin/feature", allow_stale=True) == []


def test_force_push_over_a_colleague_commit_is_blocked(repos: dict[str, Path]) -> None:
    """বাংলা: agentB রিমোটে ঠেলেছে, agentA সেটা না জেনে রিরাইট করছে → ব্লক।

    এটাই ২০২৬-১২-১০-এর প্রথম অর্ধেক: রিমোটে একটা কমিট আছে যা লোকাল history-তে নেই।
    """
    a, b = repos["agentA"], repos["agentB"]
    (b / "b.txt").write_text("from B\n", encoding="utf-8")
    _git(b, "add", ".")
    _git(b, "commit", "-m", "agentB work")
    _git(b, "push", "origin", "feature")
    _git(a, "fetch", "origin")

    # agentA নিজের কমিট বানায় B-এর কমিটের উপর rebase না করে (পুরোনো বেসে reset)
    _git(a, "reset", "--hard", "origin/feature~1")
    (a / "a.txt").write_text("from A\n", encoding="utf-8")
    _git(a, "add", ".")
    _git(a, "commit", "-m", "agentA work")

    ref = _ref(a, repos["origin"])
    problems = guard.judge_ref(ref, base="origin/feature", allow_stale=True)
    assert any("NON-FAST-FORWARD" in p for p in problems), problems


def test_reset_to_an_older_base_is_both_a_force_push_and_a_stale_tree(repos: dict[str, Path]) -> None:
    """বাংলা: আজকের আসল দুর্ঘটনা — git-এর চোখে বৈধ FF, তবু revert।

    agentB-এর কমিট branch-এর ইতিহাসে আছে (তাই force-push নয়), কিন্তু agentA-র
    HEAD সেই কমিটের **উপরে নয়** — অর্থাৎ push করলে B-এর কাজ মুছে যাবে। এটা git
    নিজে কখনো বলবে না; এই গার্ডের দ্বিতীয় প্রশ্নটাই ধরে।
    """
    a, b = repos["agentA"], repos["agentB"]
    (b / "b.txt").write_text("from B\n", encoding="utf-8")
    _git(b, "add", ".")
    _git(b, "commit", "-m", "agentB work")
    _git(b, "push", "origin", "feature")
    _git(a, "fetch", "origin")

    base_before_b = _git(a, "rev-parse", "origin/feature~1")
    _git(a, "reset", "--hard", base_before_b)
    (a / "a.txt").write_text("from A\n", encoding="utf-8")
    _git(a, "add", ".")
    _git(a, "commit", "-m", "agentA work")

    ref = _ref(a, repos["origin"])
    problems = guard.judge_ref(ref, base="origin/feature")
    # বাংলা: এখানে **দুটোই** সত্য — রিমোটের কমিট (B-র) HEAD-এর ancestor নয় (force-push),
    # আর HEAD origin/feature-এর উপরে নয় (stale tree)। একই কাজের দুই দিক।
    assert any("STALE-TREE" in p for p in problems), problems
    assert any("NON-FAST-FORWARD" in p for p in problems), problems

    # বাংলা: বাইপাস সত্যিই কাজ করে — আর সেটাও প্রমাণিত (নিঃশব্দ কিছু নয়)।
    assert guard.judge_ref(ref, base="origin/feature", allow_stale=True, allow_non_ff=True) == []


def test_main_is_left_to_the_other_hook(repos: dict[str, Path]) -> None:
    """বাংলা: double ownership নয় — main/master এখানে বিচার্য নয়।"""
    ref = ("refs/heads/main", "deadbeef", "refs/heads/main", "cafebabe")
    assert guard.judge_ref(ref, base="origin/feature") == []


def test_cli_blocks_with_exit_1_and_explains(repos: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    """বাংলা: CLI চুক্তি — stdin থেকে রেফ, exit 1, আর কেন তা লেখা।"""
    a, b = repos["agentA"], repos["agentB"]
    (b / "b.txt").write_text("from B\n", encoding="utf-8")
    _git(b, "add", ".")
    _git(b, "commit", "-m", "agentB work")
    _git(b, "push", "origin", "feature")
    _git(a, "fetch", "origin")
    _git(a, "reset", "--hard", "origin/feature~1")
    (a / "a.txt").write_text("from A\n", encoding="utf-8")
    _git(a, "add", ".")
    _git(a, "commit", "-m", "agentA work")

    local_sha = _git(a, "rev-parse", "HEAD")
    remote_sha = _git(repos["origin"], "rev-parse", "refs/heads/feature")
    line = f"refs/heads/feature {local_sha} refs/heads/feature {remote_sha}\n"
    assert guard.check(line, base="origin/feature") == 1
    output = capsys.readouterr().err
    assert "NON-FAST-FORWARD" in output or "STALE-TREE" in output
    assert "git rebase" in output

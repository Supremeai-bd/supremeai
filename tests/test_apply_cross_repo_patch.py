# tests/test_apply_cross_repo_patch.py
# বাংলা মন্তব্য: apply_cross_repo_patch.py-এর ক্রস-রেপো প্যাচ ভ্যালিডেশন ও অ্যাপ্লিকেশন লজিকের পূর্ণ ইউনিট টেস্ট

import subprocess
from scripts.ci.test_apply_cross_repo_patch import TestSyncLifecycle
from pathlib import Path
from scripts.ci.apply_cross_repo_patch import (
    is_loop_prevented,
    find_patches,
    validate_patch,
    verify_patch_apply,
    apply_patch,
    get_patch_targets,
    is_already_applied,
    create_source_cleanup_pr,
)


def test_is_loop_prevented():
    # বাংলা মন্তব্য: canonical sync bot চলবে; dependency-bot নীতি আগের মতোই বন্ধ।
    assert is_loop_prevented("github-actions[bot]") is False
    assert is_loop_prevented("app/github-actions") is False
    assert is_loop_prevented("dependabot[bot]") is True
    assert is_loop_prevented("renovate[bot]") is True
    # সাধারণ এজেন্ট বা হিউম্যানে ফলস দেবে
    assert is_loop_prevented("supremeai-admin") is False
    assert is_loop_prevented("coder-1") is False


def test_find_patches(tmp_path: Path):
    patch_dir = tmp_path / ".patches" / "public"
    patch_dir.mkdir(parents=True)

    # ফাঁকা ডিরেক্টরিতে কিছু নেই
    assert find_patches(patch_dir) == []

    # বিভিন্ন ফাইল তৈরি
    (patch_dir / "01-feature.patch").write_text("diff --git a/test b/test", encoding="utf-8")
    (patch_dir / "02-fix.diff").write_text("diff --git a/fix b/fix", encoding="utf-8")
    (patch_dir / "notes.txt").write_text("some notes", encoding="utf-8")

    patches = find_patches(patch_dir)
    assert len(patches) == 2
    names = [p.name for p in patches]
    assert names == ["01-feature.patch", "02-fix.diff"]


def test_validate_patch(tmp_path: Path):
    # অস্তিত্বহীন ফাইল
    ok, msg = validate_patch(tmp_path / "nonexistent.patch")
    assert ok is False
    assert "not found" in msg.lower()

    # খালি ফাইল
    empty_p = tmp_path / "empty.patch"
    empty_p.write_text("", encoding="utf-8")
    ok, msg = validate_patch(empty_p)
    assert ok is False
    assert "empty" in msg.lower()

    # অবৈধ ফরম্যাট
    invalid_p = tmp_path / "invalid.patch"
    invalid_p.write_text("hello world without git diff markers", encoding="utf-8")
    ok, msg = validate_patch(invalid_p)
    assert ok is False
    assert "invalid patch format" in msg.lower()

    # বৈধ ফরম্যাট
    valid_p = tmp_path / "valid.patch"
    valid_p.write_text("diff --git a/file.txt b/file.txt\n--- a/file.txt\n+++ b/file.txt\n@@ -1 +1 @@\n-old\n+new", encoding="utf-8")
    ok, msg = validate_patch(valid_p)
    assert ok is True
    assert msg == "Valid"


def test_patch_apply_with_git_repo(tmp_path: Path):
    # বাংলা মন্তব্য: টেস্টের জন্য একটি লোকাল git রিপো ইনিশিয়ালাইজ করা
    target_repo = tmp_path / "target_repo"
    target_repo.mkdir()

    subprocess.run(["git", "init"], cwd=target_repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test Runner"], cwd=target_repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@supremeai.live"], cwd=target_repo, check=True)

    test_file = target_repo / "greeting.txt"
    test_file.write_text("Hello World\n", encoding="utf-8")
    subprocess.run(["git", "add", "greeting.txt"], cwd=target_repo, check=True)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=target_repo, check=True)

    # বৈধ প্যাচ তৈরি (Hello World -> Hello SupremeAI)
    patch_file = tmp_path / "greeting.patch"
    patch_content = (
        "diff --git a/greeting.txt b/greeting.txt\n"
        "--- a/greeting.txt\n"
        "+++ b/greeting.txt\n"
        "@@ -1 +1 @@\n"
        "-Hello World\n"
        "+Hello SupremeAI\n"
    )
    patch_file.write_text(patch_content, encoding="utf-8")

    # Dry-run check
    can_apply, check_msg = verify_patch_apply(target_repo, patch_file)
    assert can_apply is True

    # Real apply
    applied, apply_msg = apply_patch(target_repo, patch_file)
    assert applied is True
    assert test_file.read_text(encoding="utf-8") == "Hello SupremeAI\n"

    # পুনরায় একই প্যাচ দিলে কনফ্লিক্ট ধরা পড়বে
    can_apply_again, conflict_msg = verify_patch_apply(target_repo, patch_file)
    assert can_apply_again is False

    # বাংলা মন্তব্য: numstat থেকে টার্গেট ফাইলের নাম নিখুঁতভাবে পাওয়া
    targets = get_patch_targets(patch_file)
    assert targets == ["greeting.txt"]


def test_is_already_applied(tmp_path: Path):
    """বাংলা মন্তব্য: প্যাচ আগে থেকেই apply করা থাকলে reverse-check True দেবে।"""
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo, check=True)
    f = repo / "a.txt"
    f.write_text("one\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "i"], cwd=repo, check=True, capture_output=True)

    patch = tmp_path / "p.patch"
    patch.write_text(
        "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one\n+two\n",
        encoding="utf-8",
    )

    # not applied yet → False
    assert is_already_applied(repo, patch) is False
    # apply → True
    subprocess.run(["git", "apply", str(patch)], cwd=repo, check=True, capture_output=True)
    assert is_already_applied(repo, patch) is True


def test_create_source_cleanup_pr_no_token(tmp_path: Path, monkeypatch):
    """GH_TOKEN না থাকলে cleanup False ফেরত দেবে (fail-visible, silent skip নয়)।"""
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    ok = create_source_cleanup_pr(
        "Supremeai-bd/supremeai",
        [tmp_path / "missing.patch"],
        source_dir=tmp_path,
    )
    assert ok is False


def test_one_conflicting_patch_does_not_block_the_rest(tmp_path: Path, monkeypatch, capsys):
    """বাংলা (#9 register): conflict জানানো হয় ও exit 1, কিন্তু সুস্থ patch তবুও apply হয়।"""
    import scripts.ci.apply_cross_repo_patch as mod

    target = tmp_path / "target"
    target.mkdir()
    for cmd in (["git", "init", "-q", "-b", "main"], ["git", "config", "user.name", "T"],
                ["git", "config", "user.email", "t@example.com"]):
        subprocess.run(cmd, cwd=target, check=True, capture_output=True)
    (target / "a.txt").write_text("one\n", encoding="utf-8")
    (target / "b.txt").write_text("two\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=target, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=target, check=True)
    patches = tmp_path / "patches"
    patches.mkdir()
    (patches / "a-conflict.patch").write_text(
        "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-zzz\n+yyy\n", encoding="utf-8")
    (patches / "b-clean.patch").write_text(
        "diff --git a/b.txt b/b.txt\n--- a/b.txt\n+++ b/b.txt\n@@ -1 +1 @@\n-two\n+TWO\n", encoding="utf-8")
    monkeypatch.setattr(mod, "is_loop_prevented", lambda *a, **k: False)
    # বাংলা মন্তব্য: merged-sync-PR lookup নেটওয়ার্কে gh চালায় — টেস্টে "merged PR নেই" ধরে hermetic রাখা।
    monkeypatch.setattr(mod, "merged_sync_pr_for", lambda *a, **k: None)
    monkeypatch.setattr("sys.argv", ["x", "--patch-dir", str(patches), "--target-dir", str(target), "--apply"])
    assert mod.main() == 1
    assert (target / "b.txt").read_text(encoding="utf-8") == "TWO\n"
    out = capsys.readouterr().out
    assert "Conflict for a-conflict.patch" in out and "1 blocked patch(es): a-conflict.patch" in out


def test_token_push_env_replaces_checkout_header_without_putting_token_in_argv(monkeypatch):
    """বাংলা (main Sync-লাল root-fix): checkout-এর read-only header আগে খালি, তারপর PAT header।"""
    import base64

    import scripts.ci.apply_cross_repo_patch as mod

    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.pager")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "cat")
    env = mod.token_push_env("PAT_FIXTURE")
    assert env["GIT_CONFIG_COUNT"] == "3"
    assert env["GIT_CONFIG_KEY_0"] == "core.pager"  # caller's config is preserved
    assert env["GIT_CONFIG_KEY_1"] == env["GIT_CONFIG_KEY_2"] == "http.https://github.com/.extraheader"
    assert env["GIT_CONFIG_VALUE_1"] == ""  # reset — checkout's persisted GITHUB_TOKEN header is dropped
    expected = base64.b64encode(b"x-access-token:PAT_FIXTURE").decode()
    assert env["GIT_CONFIG_VALUE_2"] == f"AUTHORIZATION: basic {expected}"


def test_cleanup_push_auth_belt_unsets_checkout_header_and_sets_cred_helper(tmp_path: Path, monkeypatch):
    """বাংলা (২০২৬-১২-০৭ main Sync-লাল root-fix): push-এর আগে checkout-এর read-only extraheader
    local-ভাবে unset এবং GH_TOKEN-পাঠ credential helper বসতে হবে; token কোনো argv-তে নয়।"""
    import scripts.ci.apply_cross_repo_patch as mod

    patch = tmp_path / ".patches" / "public" / "y.patch"
    patch.parent.mkdir(parents=True)
    patch.write_text("diff --git a/a b/a\n")
    monkeypatch.setenv("GH_TOKEN", "PAT_FIXTURE")
    monkeypatch.setattr(mod, "sync_pr_state", lambda *a, **k: "new")
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    assert mod.create_source_cleanup_pr("Supremeai-bd/supremeai", [patch], source_dir=tmp_path) is True
    unset = [c for c in calls if c[:4] == ["git", "config", "--local", "--unset-all"]]
    helper = [c for c in calls if c[:3] == ["git", "config", "--local"] and "credential.helper" in c]
    push_idx = next(i for i, c in enumerate(calls) if c[:2] == ["git", "push"])
    assert unset and unset[0][-1] == mod._GITHUB_AUTH_HEADER_KEY
    assert helper and "$GH_TOKEN" in helper[0][-1]
    # বাংলা মন্তব্য: unset ও helper অবশ্যই push-এর আগে বসবে।
    assert calls.index(unset[0]) < push_idx and calls.index(helper[0]) < push_idx
    assert all("PAT_FIXTURE" not in part for c in calls for part in c)


def test_cleanup_failure_paths_emit_error_annotations(tmp_path: Path, monkeypatch, capsys):
    """বাংলা: cleanup-এর যেকোনো উপ-ধাপ ভেঙে গেলে check-run annotation (::error::) ছাড়া নীরব ফেল নয়।"""
    import scripts.ci.apply_cross_repo_patch as mod

    patch = tmp_path / ".patches" / "public" / "z.patch"
    patch.parent.mkdir(parents=True)
    patch.write_text("diff --git a/a b/a\n")
    monkeypatch.setenv("GH_TOKEN", "PAT_FIXTURE")
    monkeypatch.setattr(mod, "sync_pr_state", lambda *a, **k: "new")

    def failing_push(cmd, **kwargs):
        if cmd[:2] == ["git", "push"]:
            raise subprocess.CalledProcessError(128, cmd, output="", stderr="remote: error: GH013")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(mod.subprocess, "run", failing_push)
    assert mod.create_source_cleanup_pr("Supremeai-bd/supremeai", [patch], source_dir=tmp_path) is False
    out = capsys.readouterr().out
    assert "::error title=cleanup::" in out and "git commit/push failed" in out


def test_cleanup_push_uses_the_pat_env_and_never_the_bare_checkout_token(tmp_path: Path, monkeypatch):
    """বাংলা: cleanup branch push-এ PAT env যায়; token কখনো argv-তে নয় (log/exception-এ ফাঁস নয়)।"""
    import scripts.ci.apply_cross_repo_patch as mod

    patch = tmp_path / ".patches" / "public" / "x.patch"
    patch.parent.mkdir(parents=True)
    patch.write_text("diff --git a/a b/a\n")
    monkeypatch.setenv("GH_TOKEN", "PAT_FIXTURE")
    monkeypatch.setattr(mod, "sync_pr_state", lambda *a, **k: "new")
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs.get("env")))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    assert mod.create_source_cleanup_pr("Supremeai-bd/supremeai", [patch], source_dir=tmp_path) is True
    push = [(c, e) for c, e in calls if c[:2] == ["git", "push"]]
    assert len(push) == 1
    _cmd, env = push[0]
    assert env is not None and env["GIT_CONFIG_VALUE_" + str(int(env["GIT_CONFIG_COUNT"]) - 1)].startswith("AUTHORIZATION: basic ")
    assert all("PAT_FIXTURE" not in part for c, _ in calls for part in c)

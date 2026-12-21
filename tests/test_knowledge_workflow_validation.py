"""Exercise the actual shared-knowledge workflow shell without external services."""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests' / 'ci'))  # workflow_split_support
from workflow_split_support import job_text, workflow_text  # noqa: E402 — umbrella + called reusable part
# বাংলা (#2362): shared-knowledge job এখন mirror-sync.yml → _ci-mirror-sync.yml লেনে; একই রানের
# কার্যকর টেক্সট দুই ফাইল মিলিয়েই পড়া হয় (unified-pipeline নয়)।

# বাংলা (#12): পুরনো mirror-sync.yml umbrella ৫ddffd30-তে deleted; cross-repo sync
# এখন _ci-mirror-sync.yml-এ। prefix তাই আরও কাজে লাগে না (কোনো local-call নেই),
# কিন্তু রাখা হলো workflow_text()-এর আকৃতি না ভাঙতে।
MIRROR = "_ci-mirror-sync.yml"
MIRROR_PREFIX = "_ci-"


def _mirror_job_text():
    return job_text(MIRROR, MIRROR_PREFIX, "sync-collective-ai-knowledge")


def workflow_step():
    text = workflow_text(MIRROR, MIRROR_PREFIX)
    step = text.split('      - name: Validate legacy shared knowledge (no storage)\n', 1)[1]
    body = step.split('        run: |\n', 1)[1]
    # বাংলা: শুধু এই স্টেপের run-ব্লক (১০-স্পেস ইনডেন্ট) — আগে ফাইলের বাকি সবটা bash-এ
    # যেত, পরের কোনো স্টেপ-নামে '(' এলেই syntax error (rc=2) দিত।
    lines = []
    for line in body.splitlines(keepends=True):
        if line.strip() and not line.startswith(' ' * 10):
            break
        lines.append(line)
    return textwrap.dedent(''.join(lines))


def invoke(tmp_path, *, subject, share='', issue='', fail_on=''):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    git = bin_dir / 'git'
    git.write_text('#!/bin/sh\nprintf "%s\\n" "$TEST_SUBJECT"\n')
    git.chmod(0o755)
    python = bin_dir / 'python3'
    python.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALLS"\ncase "$*" in *"$FAIL_ON"*) [ -z "$FAIL_ON" ] || exit 7;; esac\n')
    python.chmod(0o755)
    summary = tmp_path / 'summary'
    calls = tmp_path / 'calls'
    env = dict(os.environ, PATH=f'{bin_dir}:' + os.environ['PATH'], TEST_SUBJECT=subject,
               DISPATCH_SHARE_JSON=share, DISPATCH_SCAN_ISSUE=issue, GH_REPO='owner/repo',
               GITHUB_STEP_SUMMARY=str(summary), CALLS=str(calls), FAIL_ON=fail_on)
    result = subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', workflow_step()],
                            cwd=ROOT, env=env, capture_output=True, text=True)
    return result, calls.read_text().splitlines() if calls.exists() else [], summary.read_text()


def test_post_merge_and_dispatch_are_explicitly_validation_only(tmp_path):
    result, calls, summary = invoke(tmp_path, subject='change (#917)', share='{"insight":"sample"}', issue='45')
    assert result.returncode == 0
    assert len(calls) == 3
    assert all(call.endswith(' --dry-run') for call in calls)
    assert calls[0] == 'scripts/ci/ingest_pr_knowledge.py --pr-num 917 --dry-run'
    assert 'nothing is stored, reviewed, or approved' in summary
    assert 'summary-md' not in workflow_step()
    assert 'SUPABASE_SERVICE_ROLE_KEY' not in _mirror_job_text()


@pytest.mark.parametrize('failure', ['ingest_pr_knowledge.py', '--share-json', '--scan-issue'])
def test_validation_errors_fail_job(tmp_path, failure):
    result, _, _ = invoke(tmp_path, subject='change (#917)', share='{}', issue='45', fail_on=failure)
    assert result.returncode == 7


def test_non_pr_push_does_not_attempt_ingestion(tmp_path):
    result, calls, _ = invoke(tmp_path, subject='ordinary commit')
    assert result.returncode == 0
    assert calls == []

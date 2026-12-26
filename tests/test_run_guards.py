"""Changed-file guard selection remains fail-safe and non-vacuous."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ops' / 'ci'))  # #2567: scripts/ci → ops/ci
import run_guards as runner

REPO = Path(__file__).resolve().parents[1]


def test_unknown_guards_and_constitution_guards_are_never_filtered():
    assert runner._matches(['docs/example.md'], runner._paths_for(['python', 'ops/ci/unknown_guard.py']))
    assert runner._matches(['docs/example.md'], runner._paths_for(['python', 'ops/ci/workflow_validity_guard.py']))


def test_watch_paths_filter_only_unrelated_changes():
    cmd = ['python', 'ops/ci/check_gateway_bypass.py', '--check']
    assert runner._matches(['apps/gateway/main.py'], runner._paths_for(cmd))  # #2567
    assert not runner._matches(['docs/example.md'], runner._paths_for(cmd))
    assert runner._matches([], runner._paths_for(cmd))


def test_select_keeps_always_run_guards_and_excludes_unrelated(monkeypatch):
    critical = ['python', 'ops/ci/workflow_validity_guard.py', '--check']
    gateway = ['python', 'ops/ci/check_gateway_bypass.py', '--check']
    monkeypatch.setattr(runner, 'GUARDS', [critical, gateway])
    selected, total = runner.select('full', ['docs/example.md'])
    assert total == 2 and selected == [critical]


def test_watch_paths_all_alive_in_tree():
    # বাংলা (#2631 regression-ratchet): restructure (#2567/#2571/#2578) ফোল্ডার সরালে watch
    # prefix-গুলো মৃত হয়ে যায় — _matches() কখনো মিলত না, সংশ্লিষ্ট guard PR-lane-এ নীরবে
    # বন্ধ হয়ে যায়। তাই প্রতিটি WATCH_PATHS এন্ট্রি লাইভ ট্রিতে থাকতে হবে: হয় exact tracked
    # ফাইল, নয়তো কোনো tracked পাথ ওই prefix দিয়ে শুরু। নতুন restructure হলে এই টেস্টই
    # ড্রিফ্ট ধরবে — টেবিল সঙ্গে সঙ্গে রিপয়েন্ট করতে হবে, অন্যথায় PR লাল।
    tracked = subprocess.run(
        ['git', 'ls-files'], cwd=REPO, capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    tracked = [t.strip() for t in tracked if t.strip()]
    # বাংলা: HOLD_BACK-এর বাইরের সব guard-এর এন্ট্রি লাইভ হতে হবে; HOLD_BACK-এর ভেতরেরগুলো
    # ইচ্ছাকৃত মৃত (pre-existing red — ফিক্স হলে HOLD_BACK থেকে সরিয়ে রিপয়েন্ট করতে হবে)।
    assert runner.HOLD_BACK <= set(runner.WATCH_PATHS), 'HOLD_BACK-এ অজানা guard আছে'
    dead = []
    for guard, paths in runner.WATCH_PATHS.items():
        assert isinstance(paths, tuple), f'{guard}: watch paths must be a tuple (trailing comma!), got {type(paths).__name__}'
        if guard in runner.HOLD_BACK:
            continue
        for p in paths:
            if p and not any(t == p or t.startswith(p) for t in tracked):
                dead.append(f'{guard}: {p}')
    assert not dead, f'dead WATCH_PATHS prefixes (restructure drift — repoint them): {dead}'


def test_restructured_paths_switch_guards_on():
    # বাংলা (#2631): restructure-পরবর্তী লাইভ path-এ guard-চয়ন ফিরে আসতে হবে —
    # এই পাথগুলো পুরনো টেবিলে মৃত prefix-এর কারণে সাইলেন্ট ড্রপ হয়ে যেত।
    assert runner._matches(
        ['apps/core/main.py'], runner._paths_for(['python', 'ops/ci/check_gateway_bypass.py', '--check']),
    )
    assert runner._matches(
        ['ops/ci/anything.py'], runner._paths_for(['python', 'ops/ci/skill_conformance_guard.py', '--check']),
    )
    assert runner._matches(
        ['config/api-schemas/openapi.json'], runner._paths_for(['python', 'ops/ci/openapi_breaking_guard.py', '--check']),
    )
    assert runner._matches(
        ['infra/supabase/schema.sql'], runner._paths_for(['python', 'ops/ci/check_database_schema.py', '--check']),
    )
    assert runner._matches(
        ['apps/gateway/Dockerfile'], runner._paths_for(['python', 'ops/ci/check_dockerfile_security.py', '--check']),
    )


def test_repointed_hold_back_guards_switch_on():
    # বাংলা (#1159 residual): #2631-এ HOLD_BACK-এ স্থগিত দুটি guard-এর dead prefix
    # রিপয়েন্ট-পরবর্তী লাইভ switch-on চুক্তি — আর কখনো সাইলেন্ট-ড্রপ নয়।
    # npm_dep_cve_guard-এর watch এখন guard-নিজস্ব LOCK_PATHS surface-এর সাথে সমান।
    assert runner._matches(
        ['infra/mcp-control-plane/package-lock.json'], runner._paths_for(['python', 'ops/ci/npm_dep_cve_guard.py', '--check']),
    )
    assert runner._matches(
        ['apps/browser/cloudflare-worker/package-lock.json'], runner._paths_for(['python', 'ops/ci/npm_dep_cve_guard.py', '--check']),
    )
    assert runner._matches(
        ['render.yaml'], runner._paths_for(['python', 'ops/ci/npm_dep_cve_guard.py', '--check']),
    )
    assert runner._matches(
        ['apps/core/services/dep.py'], runner._paths_for(['python', 'ops/ci/hollow_read_guard.py', '--check']),
    )
    assert runner._matches(
        ['ops/ci/reader.py'], runner._paths_for(['python', 'ops/ci/hollow_read_guard.py', '--check']),
    )
    # বাংলা: মৃত prefix আর নেই — পুরনো পাথ দিয়ে guard আর জাগে না বলে যাচাই (ডেড-এন্ট্রি অনুপস্থিতির প্রমাণ)
    assert not runner._matches(
        ['browser/legacy.js'], runner._paths_for(['python', 'ops/ci/npm_dep_cve_guard.py', '--check']),
    )
    # বাংলা (#2779 precision contract): ফাইল-স্তরের সত্য-input surface — সোর্স-বদলে
    # guard জাগবে না (live ব্যর্থতা-শিক্ষা: #2777 Tier-1), কিন্তু manifest/lockfile-বদলে জাগবে।
    assert not runner._matches(
        ['infra/mcp-control-plane/src/adapters/devtools/cdp.ts'], runner._paths_for(['python', 'ops/ci/npm_dep_cve_guard.py', '--check']),
    )
    assert runner._matches(
        ['infra/mcp-control-plane/package.json'], runner._paths_for(['python', 'ops/ci/npm_dep_cve_guard.py', '--check']),
    )
    assert runner._matches(
        ['infra/edge-gateway/package-lock.json'], runner._paths_for(['python', 'ops/ci/npm_dep_cve_guard.py', '--check']),
    )
    assert runner._matches(
        ['.agents/skills/devtools-audit/package-lock.json'], runner._paths_for(['python', 'ops/ci/npm_dep_cve_guard.py', '--check']),
    )
    assert not runner._matches(
        ['core/legacy.py'], runner._paths_for(['python', 'ops/ci/hollow_read_guard.py', '--check']),
    )
    # বাংলা: HOLD_BACK খালি — কোনো guard আর স্থগিত নয় (ratchet-চুক্তি সম্পূর্ণ)
    assert runner.HOLD_BACK == frozenset()

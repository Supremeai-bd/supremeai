"""#2120 — dead-code/shim inventory অবশ্যই SHA provenance ও execution-time freshness বহন করবে।

একটি inventory-র সংখ্যা তখনই ভরসাযোগ্য যখন প্রমাণ থাকে **কোন commit/tree-এ**
মাপা হলো এবং **কখন** মাপা হলো — নইলে পুরনো inventory একটি deletion decision
নিতে পারে যেটা আজকের tree-তে ভুল (#2120-র মূল ঝুঁকি)। এই টেস্ট দুটি টুলের
provenance চুক্তি pin করে:

  * `scripts/ci/b2_shim_inventory.py` — `--json` মোডে stdout আগের মতোই খালি
    list (backward-compat pin); provenance একটি এক-লাইন JSON হিসেবে stderr-এ।
  * `scripts/security/find_dead_code.py` — vulture চলার আগেই stdout-এ
    `PROVENANCE {...}` হেডার (vulture অনুপস্থিত থাকলেও provenance থাকবে)।

উভয় স্ট্যাম্প best-effort: git-বিহীন পরিবেশে ক্র্যাশ নয়, স্পষ্ট null।
"""
from __future__ import annotations

import json
import subprocess  # nosec B404 - list-argv git/py reads for provenance assertions
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PY = sys.executable
PROV_KEYS = {"head_sha", "head_ref", "executed_at_utc", "tree_dirty"}
FRESH_WINDOW = timedelta(minutes=5)


def _current_head() -> str:
    out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO,  # nosec B603,B404
                         capture_output=True, text=True, check=True, timeout=10)
    return out.stdout.strip()


def _parse_ts(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _assert_fresh(prov: dict) -> None:
    """executed_at_utc এখনকার ঘড়ির ৫ মিনিটের ভেতরে হতে হবে — এটাই 'execution-time
    freshness': স্ট্যাম্পটা বিল্ড-টাইমে বেক হওয়া পুরনো সংখ্যা নয়, রান-টাইম প্রমাণ।"""
    assert _parse_ts(prov["executed_at_utc"]) >= datetime.now(timezone.utc) - FRESH_WINDOW


def _run(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=REPO, capture_output=True, text=True,  # nosec B603,B404
                          check=False, timeout=timeout)


def test_b2_json_stdout_stays_a_bare_list():
    """Backward-compat pin: `--json` stdout আগের মতোই bare list — existing
    consumer-দের ভাঙা যাবে না; provenance শুধু stderr-এ যোগ হয়।"""
    r = _run([PY, "scripts/ci/b2_shim_inventory.py", "--json"])
    assert r.returncode == 0, r.stderr[-400:]
    payload = json.loads(r.stdout)
    assert isinstance(payload, list), "stdout shape changed — consumer pin broken"
    assert all(isinstance(e, dict) and "path" in e and "refs" in e for e in payload)


def test_b2_json_stderr_carries_fresh_provenance():
    r = _run([PY, "scripts/ci/b2_shim_inventory.py", "--json"])
    assert r.returncode == 0, r.stderr[-400:]
    prov = json.loads(r.stderr.strip().splitlines()[-1])
    assert PROV_KEYS <= set(prov), f"missing provenance keys: {prov}"
    assert prov["head_sha"] == _current_head(), "head_sha is not this tree's HEAD"
    assert isinstance(prov["tree_dirty"], bool)
    _assert_fresh(prov)


def test_b2_text_mode_prints_provenance_header():
    r = _run([PY, "scripts/ci/b2_shim_inventory.py"])
    assert r.returncode == 0, r.stderr[-400:]
    first = r.stdout.splitlines()[0]
    assert first.startswith("PROVENANCE "), f"text mode lost its header: {first!r}"
    prov = json.loads(first[len("PROVENANCE "):])
    assert prov["head_sha"] == _current_head()
    _assert_fresh(prov)


def test_find_dead_code_prints_provenance_before_vulture():
    """provenance হেডার vulture-এর আগে আসবে — vulture ইনস্টল না থাকলেও রান
    তার কোন commit/tree-এ চেষ্টা হলো সেই প্রমাণ রেখে যাবে (স্যান্ডবক্স/CI-তে
    vulture না থাকা সাধারণ; exit code হয়তো 1 — সেটা এই টেস্টের বিষয় নয়)।"""
    r = _run([PY, "scripts/security/find_dead_code.py"])
    first = r.stdout.splitlines()[0]
    assert first.startswith("PROVENANCE "), f"missing header: {r.stdout[:200]!r}"
    prov = json.loads(first[len("PROVENANCE "):])
    assert PROV_KEYS <= set(prov)
    assert prov["head_sha"] == _current_head()
    _assert_fresh(prov)


def test_provenance_degrades_gracefully_outside_git():
    """git-বিহীন ডিরেক্টরিতেও ক্র্যাশ নেই — ঘাটতি স্পষ্ট null হিসেবে থাকে।"""
    import tempfile

    from scripts.ci.b2_shim_inventory import _provenance

    with tempfile.TemporaryDirectory() as tmp:
        prov = _provenance(Path(tmp))
    assert prov["head_sha"] is None
    assert prov["head_ref"] is None
    assert prov["tree_dirty"] is None
    assert prov["executed_at_utc"]  # সময়টা তবু থাকে — freshness প্রমাণ দরকার
    _assert_fresh(prov)

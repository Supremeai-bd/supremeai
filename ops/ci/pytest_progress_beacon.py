"""scripts/ci/pytest_progress_beacon.py — ব্যাটারি কোথায় আটকে আছে, লগ ছাড়াই (#2220)।

কেন (মাপা, ~৪০টি PR run, ২০২৬-১২): ব্যাটারি স্বাভাবিকভাবে ৯৩–১৬৫s-এ শেষ হয়, কিন্তু
৪ বার (`48914166596`, `48920870857`, `49004036670`, `49021412939`) সেশন ঝুলে
থেকেছে — তিনবার budget-guard ৪৫৩s-এ থামিয়েছে, একবার মানুষ ৩৯১s-এ বাতিল করেছে।
অপরাধী টেস্টের নাম শুধু faulthandler-ডাম্পে (job log) থাকে, আর job log পড়া
সবসময় যায় না; annotation-এ শুধু "সেশন শেষ নয়" ছিল।

এই plugin শুধু **controller** প্রসেসে (xdist worker-এ নিষ্ক্রিয়) চলে এবং প্রতিটি
টেস্ট-ইভেন্টে একটা ছোট JSON (`PYTEST_PROGRESS_BEACON` env-এর পথে) atomic-ভাবে লেখে:
কোন phase, কতগুলো শেষ, মোট কত, আর এই মুহূর্তে কোন টেস্টগুলো চলছে। ফাইলের mtime-ই
"শেষ অগ্রগতি"। `run_pytest_budgeted.py --stall-seconds` এটা পড়ে:
    * অগ্রগতি থেমে গেলে নির্দিষ্ট ৪৫০s-এর অপেক্ষা ছাড়াই ডাম্প + থামায়;
    * annotation-এ চলমান টেস্টের নাম লেখে (বা "সব টেস্ট শেষ, teardown/worker-exit
      আটকে" — সেটাও আলাদা রোগনির্ণয়)।
টেস্টের আচরণ, নির্বাচন বা ফল কিছুই বদলায় না — শুধু পর্যবেক্ষণ।
"""
from __future__ import annotations

import json
import os
import time

import pytest

ENV_VAR = "PYTEST_PROGRESS_BEACON"
MAX_LISTED = 20


class Beacon:
    """controller-এর অগ্রগতি-অবস্থা; প্রতিটি পরিবর্তনে ফাইলে লেখা হয়।"""

    def __init__(self, path: str) -> None:
        self.path = path
        self.phase = "collect"
        self.done = 0
        self.total: int | None = None
        self.inflight: dict[str, float] = {}

    def snapshot(self) -> dict:
        now = time.time()
        running = sorted(self.inflight.items(), key=lambda kv: kv[1])
        return {
            "schema": 1,
            "pid": os.getpid(),
            "updated": now,
            "phase": self.phase,
            "done": self.done,
            "total": self.total,
            "inflight": [
                {"nodeid": nodeid, "started": round(started, 3)}
                for nodeid, started in running[:MAX_LISTED]
            ],
            "inflight_count": len(running),
        }

    def write(self) -> None:
        tmp = f"{self.path}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(self.snapshot(), handle)
            os.replace(tmp, self.path)
        except OSError:
            pass  # পর্যবেক্ষণ কখনো টেস্ট-রানকে ভাঙবে না

    # ── ইভেন্ট ────────────────────────────────────────────────────────────
    def start(self, nodeid: str) -> None:
        self.phase = "tests"
        self.inflight[nodeid] = time.time()
        self.write()

    def report(self, nodeid: str, when: str) -> None:
        # বাংলা: xdist-এ worker মরলে teardown আসে না, আসে when="???" — সেটাও "শেষ"।
        if when not in ("setup", "call") and self.inflight.pop(nodeid, None) is not None:
            self.done += 1
        self.write()

    def add_total(self, count: int) -> None:
        # xdist-এ প্রতিটি worker একই সংগ্রহ জানায় — সর্বোচ্চটাই মোট
        self.total = max(self.total or 0, count)
        self.write()

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self.write()


_BEACON: Beacon | None = None


def pytest_configure(config: pytest.Config) -> None:
    global _BEACON
    path = os.environ.get(ENV_VAR, "")
    if not path or hasattr(config, "workerinput"):
        return
    _BEACON = Beacon(path)
    _BEACON.write()


def pytest_collection_finish(session: pytest.Session) -> None:
    if _BEACON is not None and session.items:
        _BEACON.add_total(len(session.items))


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_node_collection_finished(node, ids) -> None:
    if _BEACON is not None:
        _BEACON.add_total(len(ids))


def pytest_runtest_logstart(nodeid: str, location) -> None:
    if _BEACON is not None:
        _BEACON.start(nodeid)


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if _BEACON is not None:
        _BEACON.report(report.nodeid, report.when or "")


def pytest_sessionfinish(session: pytest.Session) -> None:
    if _BEACON is not None:
        _BEACON.set_phase("sessionfinish")


def pytest_unconfigure(config: pytest.Config) -> None:
    global _BEACON
    if _BEACON is not None:
        _BEACON.set_phase("exiting")
        _BEACON = None


def read_beacon(path: str) -> dict | None:
    """runner-এর জন্য: beacon পড়ো; না থাকলে/ভাঙা হলে None।"""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def describe(beacon: dict | None) -> str:
    """এক লাইনে: কোথায় আটকে আছে (annotation-যোগ্য)।"""
    if not beacon:
        return "no progress beacon yet — stuck before the first test started (collection/startup)"
    phase = beacon.get("phase")
    done, total = beacon.get("done"), beacon.get("total")
    inflight = beacon.get("inflight") or []
    count = beacon.get("inflight_count", len(inflight))
    head = f"phase={phase} done={done}/{total if total is not None else '?'}"
    if inflight:
        now = time.time()
        names = "; ".join(
            f"{item.get('nodeid')} (running {now - float(item.get('started') or now):.0f}s)"
            for item in inflight
        )
        more = f" (+{count - len(inflight)} more)" if count > len(inflight) else ""
        return f"{head} · running: {names}{more}"
    if phase == "collect":
        return f"{head} · stuck in collection/startup — no test has started"
    return f"{head} · no test running — stuck after tests in session teardown / worker exit"

#!/usr/bin/env python3
"""smart_common — ops/ এর এক-লাইন বুদ্ধিমান কমন-লেয়ার (DRY ফেজ-৩)।

বাংলা: ১৯৯টি স্ক্রিপ্টে `Path(__file__).resolve().parents[N]` + sys.path.insert
বয়লারপ্লেট রিপিট হচ্ছে; ১১২টিতে নিজস্ব subprocess-হেল্পার, ২২২টিতে argparse
বয়লারপ্লেট। এই মডিউল তিন ধরনের বয়লারপ্লেট এক জায়গায় নামায় — প্রতিটি নতুন
স্ক্রিপ্ট ৩-৮ লাইন ছোট হয়, আর সাধারণ আচরণ (adaptive-retry, timeout, fail-loud
logging) এক জায়গা থেকে সবার জন্য এগিয়ে যায়।

ব্যবহার (যেকোনো ops/**/x.py থেকে):
    import sys; from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ops/ রুট
    from lib.smart_common import ROOT, run, log, die, cli

    args = cli({"--json": None, "--timeout": int}, desc="আমার কাজ")
    out = run(["git", "log", "-1"], timeout=30)
    log("শেষ কমিট:", out.stdout.strip())

আচরণ-নীতি (auto-adapting):
    1. stdlib-only — যেকোনো CI/cron, যেকোনো cwd থেকে চলে।
    2. সব I/O-তে env-ওভাররাইড (SUPREMEAI_*) — স্ক্রিপ্ট না-খুলেই পিন করা যায়।
    3. run() ট্রানজিয়েন্ট ব্যর্থতায় adaptive-backoff retry করে; SUPREMEAI_DRY_RUN=1
       দিলে কমান্ড শুধু প্রিন্ট হয়, চলে না — ভয়ংকর অপারেশন আগে ঝালাই।
    4. fail-loud: die() সবসময় অশূন্য exit-code দিয়ে বেরোয়, চুপচাপ ০ না।
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess  # nosec B404 - static list-argv tool invocation only, shell=False (run() wrapper-এ)
import sys
import time
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Dict, NoReturn, Optional, Sequence, Union

__all__ = [
    "ROOT", "SCRIPTS", "repo_path", "env_str", "env_int", "env_bool",
    "log", "ok", "warn", "die", "run", "git", "read_json", "write_json",
    "cli", "retry", "SmartCommonError",
]


class SmartCommonError(RuntimeError):
    """run()/read_json() ইত্যাদির fail-loud ব্যর্থতা।"""


# ---- পাথ SSOT (import-সাইড-ইফেক্ট: import করলেই রেডি) ----
SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parent


def repo_path(*parts: str) -> Path:
    """repo-root-সাপেক্ষ পাথ — cwd যেখানেই হোক ঠিক জায়গায় পৌঁছায়।"""
    return ROOT.joinpath(*parts)


def env_str(name: str, default: str = "") -> str:
    return os.getenv(name, default)


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        warn(f"{name}={os.getenv(name)!r} পূর্ণসংখ্যা নয় — ডিফল্ট {default} ধরা হলো")
        return default


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# ---- ইউনিফর্ম লগিং (CI-বান্ধব, prefix-সহ) ----

def log(*parts: Any) -> None:
    print("[script]", *parts, flush=True)


def ok(*parts: Any) -> None:
    print("[script] ✅", *parts, flush=True)


def warn(*parts: Any) -> None:
    print("[script] ⚠️", *parts, flush=True, file=sys.stderr)


def die(msg: str, code: int = 1) -> NoReturn:
    print(f"[script] ❌ {msg}", file=sys.stderr, flush=True)
    raise SystemExit(code)


# ---- subprocess একক: adaptive-retry + dry-run ----

_TRANSIENT = ("connection", "timed out", "timeout", "rate limit", "503", "reset", "temporarily")

CmdResult = subprocess.CompletedProcess


def _looks_transient(text: str) -> bool:
    low = text.lower()
    return any(marker in low for marker in _TRANSIENT)


def run(
    cmd: Sequence[Union[str, Path]],
    *,
    cwd: Optional[Path] = None,
    timeout: int = 120,
    retries: Optional[int] = None,
    check: bool = False,
    dry_run: Optional[bool] = None,
    env_extra: Optional[Dict[str, str]] = None,
) -> CmdResult:
    """কমান্ড চালায়; ট্রানজিয়েন্ট ব্যর্থতায় adaptive backoff (0.5s→1s→2s, jitter)।

    retries ডিফল্ট: SUPREMEAI_RUN_RETRIES (তা না থাকলে ২)। SUPREMEAI_DRY_RUN=1
    হলে কমান্ড শুধু প্রিন্ট হয় (exit 0) — স্ক্রিপ্ট নিজের পরিবর্তন না-করেই রিহার্স।
    """
    if dry_run is None:
        dry_run = env_bool("SUPREMEAI_DRY_RUN")
    argv = [str(c) for c in cmd]
    if dry_run:
        preview = f"[dry-run] {' '.join(argv)}"
        log(preview)
        return CmdResult(argv, 0, preview + "\n", "")
    attempts = retries if retries is not None else env_int("SUPREMEAI_RUN_RETRIES", 2)
    environ = dict(os.environ)
    if env_extra:
        environ.update(env_extra)
    delay = 0.5
    last: Optional[CmdResult] = None
    for attempt in range(attempts + 1):
        try:
            proc = subprocess.run(  # nosec B603 - argv তালিকা, শেল-ফর্ম নয়
                argv, cwd=str(cwd or ROOT), capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                timeout=timeout, check=False, env=environ,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            if attempt < attempts:
                log(f"attempt {attempt + 1} ব্যর্থ ({exc.__class__.__name__}) — {delay:.1f}s পরে আবার")
                time.sleep(delay + random.uniform(0, delay / 2))  # nosec B311 - jitter only
                delay *= 2
                continue
            if check:
                raise SmartCommonError(f"{argv[0]} চালানো গেল না: {exc}") from exc
            return CmdResult(argv, 127, "", str(exc))
        if proc.returncode == 0:
            return proc
        last = proc
        if attempt < attempts and _looks_transient(proc.stderr + proc.stdout):
            log(f"returncode {proc.returncode} (transient?) — {delay:.1f}s পরে আবার")
            time.sleep(delay + random.uniform(0, delay / 2))  # nosec B311 - jitter only
            delay *= 2
            continue
        break
    if check:
        raise SmartCommonError(
            f"কমান্ড ব্যর্থ (rc={last.returncode if last else '?'}): {' '.join(argv)}\n"
            f"{(last.stderr if last else '')[-800:]}"
        )
    return last  # type: ignore[return-value]


def git(*args: Union[str, Path], **kw: Any) -> CmdResult:
    return run(["git", *args], **kw)


# ---- নিরাপদ JSON I/O (atomic write — অর্ধ-লেখা ফাইল র‍্যাচেট-গার্ড ভাঙে না) ----

def read_json(path: Union[str, Path], default: Any = None) -> Any:
    p = Path(path)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if default is not None:
            return default
        raise SmartCommonError(f"{p} নেই — প্রথমে generator চালাও") from None
    except json.JSONDecodeError as exc:
        raise SmartCommonError(f"{p} ভাঙা JSON: {exc}") from exc


def write_json(path: Union[str, Path], data: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(p)


# ---- কমপ্যাক্ট CLI (argparse বয়লারপ্লেটের এক-লাইন প্রতিস্থাপন) ----

def cli(spec: Optional[Dict[str, Any]] = None, desc: str = "") -> argparse.Namespace:
    """spec: {"--name": type|None, "--flag": bool} — SUPREMEAI_* env-কে ডিফল্ট বুঝে।

    "x": int          → --x N   (ডিফল্ট SUPREMEAI_X বা না থাকলে None)
    "flag": bool      → --flag  (store_true; env SUPREMEAI_FLAG=1 হলে ডিফল্ট সত্য)
    "name": "d"       → --name "d"  (ধ্রুব ডিফল্ট)
    """
    parser = argparse.ArgumentParser(description=desc)
    for name, typ in (spec or {}).items():
        flag = name if name.startswith("-") else f"--{name}"
        dest = flag.lstrip("-").replace("-", "_")
        if typ is bool:
            parser.add_argument(flag, dest=dest, action="store_true",
                                default=env_bool("SUPREMEAI_" + dest.upper()))
        elif isinstance(typ, str):
            parser.add_argument(flag, dest=dest, default=env_str("SUPREMEAI_" + dest.upper(), typ))
        elif typ in (int, float, str):
            env_default = env_str("SUPREMEAI_" + dest.upper())
            default = typ(env_default) if env_default else None
            parser.add_argument(flag, dest=dest, type=typ, default=default)
        else:
            parser.add_argument(flag, dest=dest, default=None)
    return parser.parse_args()


# ---- retry ডেকোরেটর (নেটওয়ার্ক/API কলের জন্য adaptive backoff) ----

def retry(times: int = 3, base: float = 0.5) -> Callable:
    """ব্যর্থ ফাংশনকে backoff-সহ আবার চালায়; শেষ ব্যর্থতায় ব্যতিক্রম ছুঁড়ে দেয়।"""
    def deco(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            delay = base
            for attempt in range(times):
                try:
                    return fn(*args, **kwargs)
                except Exception:  # noqa: BLE001 - retry-ই উদ্দেশ্য
                    if attempt == times - 1:
                        raise
                    time.sleep(delay + random.uniform(0, delay / 2))  # nosec B311 - jitter only
                    delay *= 2
            return None
        return wrapper
    return deco


def _self_test() -> int:
    """python ops/lib/smart_common.py — পরিবেশ-নিরপেক্ষ আত্মযাচাই।"""
    assert ROOT.name, "ROOT খালি নয়"  # nosec B101 - hermetic self-test sanity assert, no untrusted input
    assert (ROOT / "ops").is_dir(), f"repo-root ভুল: {ROOT}"  # nosec B101 - hermetic self-test sanity assert, no untrusted input
    assert repo_path("ops", "lib", "smart_common.py").is_file()  # nosec B101 - hermetic self-test sanity assert, no untrusted input (file lives at ops/lib since #2567)
    assert env_int("SUPREMEAI_SELF_TEST_INT", 7) == 7  # nosec B101 - hermetic self-test sanity assert, no untrusted input
    assert env_bool("SUPREMEAI_SELF_TEST_BOOL", False) is False  # nosec B101 - hermetic self-test sanity assert, no untrusted input
    probe = run([sys.executable, "-c", "print('pong')"], timeout=30)
    assert probe.stdout.strip() == "pong"  # nosec B101 - hermetic self-test sanity assert, no untrusted input
    res = run([sys.executable, "-c", "print('x'); raise SystemExit(1)"], retries=0)
    assert res.returncode == 1  # nosec B101 - hermetic self-test sanity assert, no untrusted input
    dry = run(["git", "status"], dry_run=True)
    assert dry.returncode == 0 and "dry-run" in dry.stdout  # nosec B101 - hermetic self-test sanity assert, no untrusted input
    ok("smart_common self-test: সব যাচাই সফল")
    return 0


if __name__ == "__main__":
    raise SystemExit(_self_test())

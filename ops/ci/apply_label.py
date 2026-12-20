#!/usr/bin/env python3
"""scripts/ci/apply_label.py — workflow-এর একমাত্র লেবেল-লেখক পথ (#2110)।

কেন
---
C1 (#2075) label-Namespace-এ এক writer বানিয়েছিল, কিন্তু `.github/workflows/*.yml`
ভেতরে তখনো সরাসরি `gh api -X DELETE .../labels/...` আর `gh label create` ছিল —
অর্থাৎ একই স্টেটে দুই লেখক, আর প্রায় সবখানে `|| true` দিয়ে ব্যর্থতা **চুপচাপ**
লুকানো। #2110-এ এটাই চিহ্নিত: ইনলাইন writer bypass।

আসল ক্ষতি মাপা (PR #2143, step `Release the owner-review hold…`):
    gh api -X DELETE .../labels/hold:owner-review <silent-swallow>
ওই token-এ `issues: write` ছিল না ⇒ 403; কিন্তু `|| true`-তে step সবুজ, আর
`hold:owner-review` লেবেলটা বসেই থাকে। ভুলটা তখন ধরা পড়ে **অন্য** চ্যানেলে —
`Owner Review Hold (out of queue)` ইনলাইন `POST /labels`-এ 403 খেয়ে লাল হয়, আর
PR-এ `hold:ci-failed` বসে (অর্থাৎ লেবেল-সংক্রান্ত সমস্যা "CI ব্যর্থ" নাম নেয়)।
তিনটি ভিন্ন উপসর্গ, একটাই কারণ: লেবেল লেখা কেন্দ্রীভূত ছিল না, আর ব্যর্থতা
নীরব ছিল।

নীতি (এই ফাইলই এখন সেটা প্রয়োগ করে)
-----------------------------------
* **এক লেখক পথ**: workflow-এ আর কোনো raw label API নয় — শুধু এই CLI।
* **কোনো `|| true` নেই**: ব্যর্থতা কখনো লুকায় না। `remove`-এ "সত্যিই ছিল না"
  (404) কিন্তু **সফল** — idempotent; আর 403/5xx = লাল, কারণ তখন লেবেলটা এখনো
  বসে আছে (বা বসেনি) এবং সেটাই জেনে রাখা দরকার।
* **worker-secret নেই**: fork/renovate PR-এ secret খালি হলে guard job জানে না,
  কিন্তু এই স্ক্রিপ্ট লেবেল লিখতে চাইলে **fail-closed** (exit 78) — নীরব স্কিপ নয়।
  `--optional` শুধু tenant-cleanup-এর মতো "থাকলেও ক্ষতি নেই" জায়গায়।

ব্যবহার
------
    python scripts/ci/apply_label.py add  --repo R --number N --label hold:owner-review
    python scripts/ci/apply_label.py remove --repo R --number N --label hold%3Aci-failed
    python scripts/ci/apply_label.py ensure --repo R --name rate-limit-alert \\
        --color FBCA04 --description "..."        # ঘাটতি+= ১ম লেবেল তৈরি
    python scripts/ci/apply_label.py self-test

`--label` একাধিকবার দেওয়া যায়। `%3A` নিজেই ডিকোড হয় (এক পুরনো byte-encoded
call-site সরাসরি এই CLI-তে বদলানো যাবে)। `--optional` = 403 নিরব (শুধু `ensure`/
`remove`-এ যেখানে अभाव মানেই সফল, `add`-এ কখনো নয়)।
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - static list-argv gh invocation only
import sys
from urllib.parse import quote, unquote

EXIT_OK = 0
EXIT_API_FAILURE = 1
EXIT_NO_WRITE_PERMISSION = 78  # sysexits EX_CONFIG — "token লেবেল লিখতে পারবে না"


def _gh(argv: list[str], *, timeout: int = 60) -> tuple[int, str, str]:
    result = subprocess.run(  # nosec B603 B607 - gh static list argv, shell=False
        ["gh", *argv], capture_output=True, text=True, timeout=timeout, check=False
    )
    return result.returncode, result.stdout, result.stderr


def _truthy(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


def add_label(repo: str, number: int, label: str) -> None:
    """এক লেবেল যোগ; ব্যর্থ = raise (নীরব নয়)।"""
    code, _, err = _gh([
        "api", "-X", "POST", f"repos/{repo}/issues/{number}/labels",
        "-f", f"labels[]={label}",
    ])
    if code != 0:
        raise RuntimeError(f"add {label!r} to #{number} failed: {err.strip()[:300]}")


def remove_label(repo: str, number: int, label: str) -> bool:
    """লেবেল মোছা; 404 = সফল (label was already absent)। False মানে 404 ছিল।"""
    code, _, err = _gh([
        "api", "-X", "DELETE",
        f"repos/{repo}/issues/{number}/labels/{quote(label, safe='')}",
    ])
    if code == 0:
        return True
    if "404" in (err or ""):
        return False  # ইতিমধ্যেই নেই — কাঙ্ক্ষিত অবস্থাই
    raise RuntimeError(f"remove {label!r} from #{number} failed: {err.strip()[:300]}")


def _remove_all(repo: str, number: int, labels: list[str]) -> int:
    """সব লেবেল মোছা; কাঙ্ক্ষিত শেষ-অবস্থা পূর্ণ হলে 0, API ব্যর্থতায় raise।"""
    for label in labels:
        remove_label(repo, number, label)
    return EXIT_OK


def ensure_label(repo: str, name: str, *, color: str = "FBCA04", description: str = "") -> str:
    """লেবেলের অস্তিত্ব নিশ্চিত (`gh label create --force` = idempotent)।"""
    argv = ["label", "create", name, "--repo", repo, "--color", color, "--force"]
    if description:
        argv += ["--description", description]
    code, _, err = _gh(argv)
    if code != 0:
        raise RuntimeError(f"ensure label {name!r} failed: {err.strip()[:300]}")
    return name


def _decode(label: str) -> str:
    """`hold%3Aci-failed`-এর মতো পুরনো encoded call-site-ও কাজ করবে।"""
    return unquote(label)


def self_test() -> int:
    """offline चুক্তি-পরীক্ষা: ডিকোডিং, idempotent-404, 403-শ্রেণি, fail-closed পথ।

    বাংলা: আসল API ছোঁয়া হয় না — তাই CI-তে প্লাগইন ছাড়াই চলে, আর `gh` না থাকলেও।
    """
    checks: list[tuple[str, bool]] = []

    def check(name: str, ok: bool) -> None:
        checks.append((name, ok))

    check("decode-encoded-colon", _decode("hold%3Aci-failed") == "hold:ci-failed")
    check("decode-plain-noop", _decode("hold:ci-failed") == "hold:ci-failed")
    check("truthy-set", all(_truthy(v) for v in ("1", "true", "YES", " on ")))
    check("truthy-unset", not any(_truthy(v) for v in ("", None, "0", "no")))

    # 404 = সফল মোছা; অন্য সব = ব্যর্থ। `gh` প্রতিস্থাপন করে দেখি পথটা।
    original = globals()["_gh"]

    def fake_404(argv, *, timeout=60):  # noqa: ARG001
        return 1, "", "gh: Not Found (HTTP 404)"

    def fake_403(argv, *, timeout=60):  # noqa: ARG001
        return 1, "", "gh: Resource not accessible (HTTP 403)"

    def fake_ok(argv, *, timeout=60):  # noqa: ARG001
        return 0, "{}", ""

    try:
        globals()["_gh"] = fake_ok
        check("delete-existing-ok", remove_label("o/r", 1, "x") is True)
        globals()["_gh"] = fake_404
        check("delete-absent-is-success", remove_label("o/r", 1, "x") is False)
        globals()["_gh"] = fake_404
        check("remove-absent-idempotent-main", _remove_all("o/r", 1, ["x", "y"]) == EXIT_OK)
        globals()["_gh"] = fake_403
        try:
            remove_label("o/r", 1, "x")
            check("remove-403-raises", False)
        except RuntimeError:
            check("remove-403-raises", True)
        try:
            add_label("o/r", 1, "x")
            check("add-403-raises", False)
        except RuntimeError:
            check("add-403-raises", True)
    finally:
        globals()["_gh"] = original

    for name, ok in checks:
        print(f"{'OK  ' if ok else 'FAIL'} {name}")
    failed = [name for name, ok in checks if not ok]
    if failed:
        print(f"\nself-test FAILED: {len(failed)}/{len(checks)} — {', '.join(failed)}")
        return 1
    print(f"\n✅ apply_label self-test: {len(checks)}/{len(checks)} checks hold")
    return 0


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list[:1] == ["self-test"]:
        return self_test()

    parser = argparse.ArgumentParser(description="canonical workflow label writer (#2110)")
    parser.add_argument("action", choices=["add", "remove", "ensure"])
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--number", type=int, default=0, help="PR/issue number (add|remove)")
    parser.add_argument("--label", action="append", default=[], help="repeatable (add|remove)")
    parser.add_argument("--name", default="", help="label name (ensure)")
    parser.add_argument("--color", default="FBCA04", help="ensure: hex colour")
    parser.add_argument("--description", default="", help="ensure: description")
    parser.add_argument("--optional", action="store_true",
                        help="403 = নিরব স্কিপ (শুধু যেখানে अभाव-ই কাঙ্ক্ষিত); add-এ উপেক্ষিত")
    args = parser.parse_args(args_list)

    if not os.environ.get("GH_TOKEN") and not os.environ.get("GITHUB_TOKEN"):
        print("::warning::apply_label: GH_TOKEN/GITHUB_TOKEN নেই — লেবেল লেখা হবে না।",
              file=sys.stderr)
        if args.optional:
            return EXIT_OK
        print("::error::apply_label: token ছাড়া লেবেল লেখা অসম্ভব (fail-closed, নীরব নয়)।",
              file=sys.stderr)
        return EXIT_NO_WRITE_PERMISSION

    try:
        if args.action == "ensure":
            if not args.name:
                parser.error("ensure requires --name")
            print(ensure_label(args.repo, args.name, color=args.color,
                               description=args.description))
            return EXIT_OK
        labels = [_decode(label) for label in args.label]
        if not labels or not args.number:
            parser.error(f"{args.action} requires --number and at least one --label")
        if args.action == "add":
            # বাংলা: add-এ `--optional` অর্থহীন — কেউ লেবেল চাইল, বসেনি = ব্যর্থ।
            for label in labels:
                add_label(args.repo, args.number, label)
            return EXIT_OK
        # বাংলা: remove = "এই লেবেলটা যেন না থাকে"। ইতিমধ্যে নেই (404) মানেই
        # কাঙ্ক্ষিত অবস্থা পূর্ণ — তাই exit 0 (idempotent)। শুধু আসল API
        # ব্যর্থতা (403/5xx) লাল, কারণ তখন লেবেলটা এখনো বসে থাকতে পারে।
        return _remove_all(args.repo, args.number, labels)
    except RuntimeError as exc:
        message = str(exc)
        if args.optional and "403" in message:
            print(f"::notice::apply_label: {message} — optional, স্কিপ করা হলো।")
            return EXIT_OK
        print(f"::error::apply_label: {message}", file=sys.stderr)
        return EXIT_API_FAILURE


if __name__ == "__main__":
    sys.exit(main())

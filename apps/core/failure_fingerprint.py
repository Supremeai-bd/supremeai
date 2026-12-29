"""Legacy import alias for :mod:`core.errors.fingerprint`.

বাংলা মন্তব্য: পুরনো import path ভাঙা যাবে না — thin alias, canonical কোড
domain package-এ (core/errors/fingerprint.py)। আগে ছিল আংশিক re-export
(শুধু make_fingerprint) — ফলে হিস্টরিক path ব্যবহারকারী integration-এর
private helper (যেমন _normalize_message) নীরবে ভাঙত। sys.modules alias-এ
পুরো মডিউল identity বজায় থাকে (repo-র নিজস্ব রীতি: core/execution_policy.py)।
"""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("core.errors.fingerprint")

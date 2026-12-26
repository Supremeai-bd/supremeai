"""Spill storage backends: file (local/fallback) + Upstash Redis REST (production)।

ToolOutputSpiller-এর storage seam-এর production বাস্তবায়ন।
  - FileSpillStorage: workspace-এর ভেতরে content ফাইল (local dev ও fallback)। Locator
    থেকে sha256 ফাইলের নাম তৈরি হয় — path traversal অসম্ভব।
  - RedisRestSpillStorage: SupremeAI-এর Redis chain (Upstash REST mode, health probe-এ
    দেখা) অনুযায়ী SET/GET কমান্ড পাঠায়। URL/token শুধু env reference থেকে আসে
    (UPSTASH_REDIS_REST_URL / UPSTASH_REDIS_REST_TOKEN) — কোডে কখনো secret নেই।
    transport inject করা যায়, ফলে network ছাড়াই test করা যায়।

ব্যর্থতা নীতি: put fail করলে spiller মূল output-ই মডেলকে দেয় (data loss নয়) —
এই store-গুলো exception তুলবে, ধরবে spiller।
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Optional


class FileSpillStorage:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, locator: str) -> Path:
        return self.root / (hashlib.sha256(locator.encode()).hexdigest() + ".txt")

    def put(self, locator: str, content: str) -> None:
        self._path(locator).write_text(content, encoding="utf-8")

    def get(self, locator: str) -> str:
        return self._path(locator).read_text(encoding="utf-8")


# transport: (url, headers, body_json_str) -> response_text
Transport = Callable[[str, dict, str], str]


def _urllib_transport(url: str, headers: dict, body: str) -> str:
    req = urllib.request.Request(url, data=body.encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 - fixed Upstash endpoint from env
        return resp.read().decode()


class RedisRestSpillStorage:
    """Upstash REST দিয়ে SET/GET। Env ref: UPSTASH_REDIS_REST_URL, UPSTASH_REDIS_REST_TOKEN।"""

    def __init__(self, transport: Transport | None = None, url_env: str = "UPSTASH_REDIS_REST_URL",
                 token_env: str = "UPSTASH_REDIS_REST_TOKEN", key_prefix: str = "spill:"):
        self._transport = transport or _urllib_transport
        self._url_env = url_env
        self._token_env = token_env
        self.key_prefix = key_prefix

    def _call(self, command: list) -> object:
        url = os.environ.get(self._url_env, "").rstrip("/")
        token = os.environ.get(self._token_env, "")
        if not url:
            raise RuntimeError(f"{self._url_env} env ref সেট নেই — Redis spill ব্যবহার করা যাবে না")
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        raw = self._transport(url, headers, json.dumps(command))
        data = json.loads(raw)
        return data.get("result")

    def put(self, locator: str, content: str) -> None:
        self._call(["SET", self.key_prefix + locator, content])

    def get(self, locator: str) -> str:
        result = self._call(["GET", self.key_prefix + locator])
        if result is None:
            raise KeyError(f"spill locator পাওয়া যায়নি: {locator}")
        return str(result)

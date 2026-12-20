"""CI-র shared Gemini vector embedding transport; chat completion নয়।"""

from __future__ import annotations

import json
import sys
import urllib.request
from typing import List, Optional


def generate_embedding_gemini(text: str, gemini_key: str, dim: int = 768) -> Optional[List[float]]:
    """উভয় caller-এর বিদ্যমান model, dimension, truncation ও fail-soft চুক্তি।"""
    if not gemini_key:
        return None
    # বাংলা মন্তব্য (exception): gateway embedding path-এ একই model/নির্দিষ্ট
    # 768 মাত্রা ও caller-owned key চুক্তি নেই; vector space মিশানো যাবে না।
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:embedContent?key={gemini_key}"
    payload = {
        "content": {"parts": [{"text": text[:8000]}]},
        "outputDimensionality": dim,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # nosec B310 - fixed Gemini HTTPS endpoint
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("embedding", {}).get("values")
    except Exception as err:
        # বাংলা: exception message-এ key-সহ URL থাকতে পারে, শুধু ধরন দেখাই।
        print(f"::warning::Gemini embedding failed: {type(err).__name__}", file=sys.stderr)
        return None

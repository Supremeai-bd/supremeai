"""Shared MCP Tower HTTP response parsing — single source of logic.

বাংলা মন্তব্য: Core proxy route (`core/api/routes/mcp_tower.py`) ও agent bridge
(`core/tools/agent_tools.py`) দুটোই একই Tower `tools/call` response পড়ে। আগে
এই লজিক দুই জায়গায় হুবহু copy করা ছিল — anti-duplication gate
(`detect_new_duplicates.py --max-new 0`) তাই একে core/ shared module-এ
চেয়েছিল। কোড বদলালে এক জায়গায়ই বদলাবে।

Fail-closed contract: অচল/ব্যর্থ response কখনো সাইলেন্টলি ফাঁকা হবে না —
সবসময় `TowerResponseError` (একটি `RuntimeError` subclass) তুলবে, যাতে
প্রতিটি caller নিজের ভাষায় (HTTP 502 / RuntimeError) translate করতে পারে।
"""

from __future__ import annotations

import json
from typing import Any

__all__ = ["TowerResponseError", "parse_tower_response"]


class TowerResponseError(RuntimeError):
    """Tower returned an unusable or failed response (fail-closed)."""


def parse_tower_response(response: Any) -> dict[str, Any]:
    """Parse a Tower `tools/call` HTTP response into its final JSON result.

    Accepts any object exposing `.text` and `.json()` (httpx.Response-like).
    Handles both transports the Tower uses: SSE (`data:` lines) and plain JSON.
    Raises TowerResponseError on invalid payloads, JSON-RPC errors, and
    `isError` tool results; returns the unwrapped `content[0].text` JSON
    (or a `{"raw": ...}` fallback) when present.
    """
    payload: dict[str, Any] | None = None
    for line in response.text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            try:
                payload = json.loads(line[5:].strip())
                break
            except json.JSONDecodeError:
                continue
    if payload is None:
        try:
            payload = response.json()
        except Exception as exc:
            raise TowerResponseError("Invalid Tower response") from exc
    if not isinstance(payload, dict) or "error" in payload:
        raise TowerResponseError("Tower tool call failed")
    result = payload.get("result")
    if not isinstance(result, dict) or result.get("isError") is True:
        raise TowerResponseError("Tower tool call failed")
    # content[0].text is JSON string
    content = result.get("content", [])
    if content and isinstance(content[0], dict) and "text" in content[0]:
        try:
            return json.loads(content[0]["text"])
        except (json.JSONDecodeError, TypeError):
            return {"raw": content[0]["text"]}
    return result

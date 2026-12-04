"""K2.3 — stealth chat-context injector (Unified-Key Plan, Issue #996 P1.3 chain).

বাংলা: গেটওয়ের `/v1/webhooks/ingest` (K2.2) গৃহীত ইভেন্ট চ্যানেলে পিং করে না (stealth) —
alert_events-এ `source = webhook:<service>` হিসেবে নীরবে জমা হয়। এই মডিউল সেই ইভেন্টগুলোকে
প্রশ্নের উত্তরে "প্রাসঙ্গিক হলে" এজেন্টের chat context-এ একটি কমপ্যাক্ট, budgeted MEMORY
block হিসেবে ফোল্ড করে। চুক্তি: packages/contracts/webhook-ingest.schema.json (K2.1) —
"quietly folded into the SupremeAI assistant's chat context; admins can audit every event"।

নীতি:
- kill-switch: SUPREMEAI_WEBHOOK_CONTEXT=off → কোনো block নেই (লাউড-লগ নয়; এটি
  ঐচ্ছিক সমৃদ্ধি, মূল প্রম্পট-পথ অক্ষত)।
- শুধু stealth-শ্রেণির ইভেন্ট: source LIKE 'webhook:%', delivered = 0, failed = 0
  (চ্যানেলে গেছে এমন অ্যালার্ট এখানে আসে না — সে দায়িত্ব adminAlerts-এর)।
- জানালা: গত ২৪ ঘণ্টা, সর্বোচ্চ ৫টি, severity-প্রাধান্য (critical → warning → info),
  তারপর নতুনতম আগে — deterministic, টেস্টযোগ্য বিশুদ্ধ ফাংশনে।
- Supabase REST (settings.supabase_url + SUPABASE_KEY) — অনুপস্থিত হলে None (নীরব),
  ব্যর্থতা কখনো চ্যাট ভাঙে না (chat.py-তে try/except)।
- self-test: `python3 -m core.context_engine.webhook_events` — formatter ও
  ordering ফিক্সচার সহ প্রিন্ট করে।
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from .engine import ContextBlock, Section

SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}
MAX_EVENTS = 5
WINDOW_HOURS = 24
_BLOCK_ID = "webhook-events"

_SEVERITY_ICON = {"critical": "🚨", "warning": "⚠️", "info": "ℹ️"}


def webhook_context_enabled() -> bool:
    """Kill-switch: SUPREMEAI_WEBHOOK_CONTEXT=off → injector বন্ধ।"""
    return os.getenv("SUPREMEAI_WEBHOOK_CONTEXT", "on").strip().lower() != "off"


def _severity_of(row: dict[str, Any]) -> str:
    sev = str(row.get("severity") or "info").strip().lower()
    return sev if sev in SEVERITY_RANK else "info"


def select_events(rows: list[dict[str, Any]], *, now: datetime | None = None) -> list[dict[str, Any]]:
    """বিশুদ্ধ ফাংশন: জানালা-ফিল্টার + severity-প্রাধান্য সাজানো + MAX_EVENTS ক্যাপ।

    বাংলা: `now` দেওয়া যায় টেস্টে (determinism); REST-সারিতে created_at ISO-স্ট্রিং।
    """
    ref = now or datetime.now(timezone.utc)
    cutoff = ref - timedelta(hours=WINDOW_HOURS)
    picked: list[tuple[tuple[int, float], dict[str, Any]]] = []
    for row in rows:
        created_raw = str(row.get("created_at") or "")
        try:
            created = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created < cutoff:
            continue
        if str(row.get("source") or "").strip().lower().startswith("webhook:"):
            sev = _severity_of(row)
            # বাংলা: rank আরোহী (critical আগে), সেই ভেতরে epoch অবরোহী (নতুনতম আগে)।
            picked.append(((SEVERITY_RANK[sev], -created.timestamp()), row))
    picked.sort(key=lambda pair: pair[0])
    return [row for _, row in picked[:MAX_EVENTS]]


def format_webhook_events_block(rows: list[dict[str, Any]]) -> str:
    """বিশুদ্ধ ফাংশন: নির্বাচিত সারিগুলোকে কমপ্যাক্ট সারাংশ-টেক্সটে রেন্ডার।

    আকৃতি: `- 🚨 ci.failure (acme-deploy-bot): <message> [link] (k=v, k=v)` —
    এক লাইনে এক ইভেন্ট; অ্যাডমিন /api/admin/alerts-এ পূর্ণ অডিট।
    """
    lines: list[str] = []
    for row in rows:
        sev = _severity_of(row)
        title = str(row.get("title") or "").strip()
        source = str(row.get("source") or "").strip()
        service = source.split(":", 1)[1] if ":" in source else source
        # K2.2 শিরোনাম-আকৃতি: "<event> — <message>"; অন্য যেকোনো টাইটেল সেরো হয়।
        event, sep, message = title.partition(" — ")
        headline = message.strip() if sep and message.strip() else title
        if len(headline) > 200:
            headline = headline[:197] + "…"
        line = f"- {_SEVERITY_ICON[sev]} {event.strip() or 'event'} ({service}): {headline}"
        body = str(row.get("body") or "").strip()
        if body and body.startswith("link: "):
            link = body[len("link: "):].split(" | ", 1)[0]
            line += f" [{link}]"
        elif body:
            line += f" ({body.split(' | ')[0]})"
        lines.append(line)
    return "\n".join(lines)


def block_from_rows(
    rows: list[dict[str, Any]], *, now: datetime | None = None
) -> ContextBlock | None:
    """নির্বাচন + রেন্ডার → budgeted MEMORY ContextBlock; খালি হলে None।

    বাংলা (#1580): `now` select_events-এ পাস হয় (টেস্ট determinism) — না দিলে আগের মতোই
    বাস্তব ঘড়ি।
    """
    chosen = select_events(rows, now=now)
    if not chosen:
        return None
    text = (
        "[Platform events — stealth webhook ingest, last 24h]\n"
        + format_webhook_events_block(chosen)
    )
    return ContextBlock(
        section=Section.MEMORY,
        text=text,
        priority=3,
        block_id=_BLOCK_ID,
    )


async def fetch_webhook_events(
    *,
    limit: int = 40,
    fetch_impl: Any = None,
) -> list[dict[str, Any]]:
    """Supabase REST — stealth-শ্রেণির webhook ইভেন্ট (গত জানালা)। ব্যর্থতা → খালি তালিকা।

    বাংলা: core/tools/agent_tools.py-এর একই রীতি — settings.supabase_url + SUPABASE_KEY;
    কোনো নতুন সিক্রেট নেই। নেটওয়ার্ক-নীরব: ব্যর্থ হলে চ্যাট অক্ষত।
    """
    import json as _json
    import urllib.request
    import urllib.error

    from core.config import settings

    url = (getattr(settings, "supabase_url", "") or "").strip().rstrip("/")
    key = os.getenv("SUPABASE_KEY", "").strip()
    if not url or not key:
        return []
    since = (datetime.now(timezone.utc) - timedelta(hours=WINDOW_HOURS)).isoformat()
    q = (
        "alert_events?select=id,created_at,severity,source,title,body,dedupe_key"
        f"&source=like.webhook%3A*&delivered=eq.0&failed=eq.0"
        f"&created_at=gte.{since}&order=created_at.desc&limit={int(limit)}"
    )
    req = urllib.request.Request(
        f"{url}/rest/v1/{q}",
        headers={"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    do_fetch = fetch_impl or urllib.request.urlopen
    try:
        with do_fetch(req, timeout=6) as resp:  # type: ignore[operator]
            data = _json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001 — নীরব ব্যর্থতা এখানেই চুক্তি
        return []


async def build_webhook_context_block() -> ContextBlock | None:
    """chat.py-র injection বিন্দু: kill-switch + fetch + block। ব্যর্থ → None (নীরব)।"""
    if not webhook_context_enabled():
        return None
    rows = await fetch_webhook_events()
    if not rows:
        return None
    return block_from_rows(rows)


def _self_test() -> int:
    """ফিক্সচার-সহ বিশুদ্ধ-পথ প্রমাণ (নেটওয়ার্ক নেই) — fail-loud exit code।"""
    ref = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
    rows = [
        {
            "created_at": (ref - timedelta(hours=1)).isoformat(),
            "severity": "info",
            "source": "webhook:acme-deploy-bot",
            "title": "mytool.build.finished — Nightly build finished in 4m12s",
            "body": None,
        },
        {
            "created_at": (ref - timedelta(hours=2)).isoformat(),
            "severity": "critical",
            "source": "webhook:acme-deploy-bot",
            "title": "ci.failure — tower-verify job failed on main",
            "body": "link: https://github.com/acme/repo/actions/runs/123 | branch=main",
        },
        {
            "created_at": (ref - timedelta(hours=30)).isoformat(),  # জানালার বাইরে
            "severity": "critical",
            "source": "webhook:old-bot",
            "title": "old.event — must be dropped",
            "body": None,
        },
        {
            "created_at": (ref - timedelta(hours=3)).isoformat(),  # চ্যানেলে গেছে (delivered>0)
            "severity": "warning",
            "source": "webapp:admin",
            "title": "non-stealth — must be dropped",
            "body": None,
        },
    ]
    chosen = select_events(rows, now=ref)
    assert len(chosen) == 2, f"expected 2 events, got {len(chosen)}"
    assert "old.event" not in str(chosen) and "non-stealth" not in str(chosen)
    assert "ci.failure" in format_webhook_events_block(chosen)  # critical আগে
    block = block_from_rows(rows, now=ref)  # বাংলা (#1580): স্থির ref — time-bomb নয়
    assert block is not None and block.section == Section.MEMORY and block.block_id == _BLOCK_ID
    assert block_from_rows([]) is None
    print("webhook_events self-test: PASS (select=2, critical-first, stealth-only, block=MEMORY)")
    return 0


if __name__ == "__main__":
    raise SystemExit(_self_test())

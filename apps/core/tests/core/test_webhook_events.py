"""K2.3 — stealth webhook chat-context injector চুক্তি-টেস্ট।

বাংলা: গেটওয়ে `/v1/webhooks/ingest` (K2.2) নীরবে জমা করা ইভেন্টগুলোর নির্বাচন,
রেন্ডার ও block-গঠন সম্পূর্ণ deterministic — কোনো নেটওয়ার্ক ছাড়াই প্রমাণ:
stealth-শ্রেণি ফিল্টার, ২৪-ঘণ্টা জানালা, severity-প্রাধান্য (critical আগে), ক্যাপ ৫,
kill-switch, এবং MEMORY-block গঠন (budgeted assembly-র সাথে)।
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from core.context_engine import ContextBlock, ContextEngine, Section
from core.context_engine.webhook_events import (
    MAX_EVENTS,
    block_from_rows,
    format_webhook_events_block,
    select_events,
    webhook_context_enabled,
)

REF = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)


def _row(
    hours_ago: float,
    severity: str,
    source: str,
    title: str,
    body: str | None = None,
) -> dict:
    return {
        "created_at": (REF - timedelta(hours=hours_ago)).isoformat(),
        "severity": severity,
        "source": source,
        "title": title,
        "body": body,
    }


def test_select_keeps_only_stealth_webhook_rows():
    rows = [
        _row(1, "info", "webhook:acme-bot", "build.done — ok"),
        _row(2, "warning", "webapp:admin", "non-stealth — dropped"),
        _row(3, "critical", "webhook:x", "crash — seen"),
    ]
    chosen = select_events(rows, now=REF)
    sources = [r["source"] for r in chosen]
    assert "webapp:admin" not in sources
    assert len(chosen) == 2


def test_select_respects_window_and_cap():
    rows = [_row(30 + i, "info", "webhook:bot", f"old {i} — x") for i in range(3)]
    rows += [_row(i, "info", "webhook:bot", f"fresh {i} — x") for i in range(MAX_EVENTS + 2)]
    chosen = select_events(rows, now=REF)
    assert len(chosen) == MAX_EVENTS
    assert all("old" not in r["title"] for r in chosen)


def test_select_orders_critical_first_then_newest():
    rows = [
        _row(4, "info", "webhook:bot", "i — info"),
        _row(3, "warning", "webhook:bot", "w — warn"),
        _row(5, "critical", "webhook:bot", "c-old — crit"),
        _row(1, "critical", "webhook:bot", "c-new — crit"),
    ]
    chosen = select_events(rows, now=REF)
    titles = [r["title"] for r in chosen]
    assert titles[0].startswith("c-new") and titles[1].startswith("c-old")
    assert titles[2].startswith("w ") and titles[3].startswith("i ")


def test_format_renders_compact_lines_with_link_and_context():
    text = format_webhook_events_block(
        [
            _row(
                1,
                "critical",
                "webhook:acme-bot",
                "ci.failure — tower-verify job failed on main",
                body="link: https://github.com/acme/r/actions/runs/1 | branch=main",
            )
        ]
    )
    assert text == (
        "- 🚨 ci.failure (acme-bot): tower-verify job failed on main "
        "[https://github.com/acme/r/actions/runs/1]"
    )


def test_block_builds_budgeted_memory_block_and_assembles():
    rows = [
        _row(1, "critical", "webhook:acme-bot", "ci.failure — job failed on main"),
        _row(2, "info", "webhook:acme-bot", "build.done — nightly ok"),
    ]
    # বাংলা (#1580): স্থির REF-এর সাপেক্ষে সারি — `now=REF` না দিলে 24h জানালা পেরিয়ে
    # (2026-12-01 থেকে) টেস্ট time-bomb-এর মতো লাল হতো।
    block = block_from_rows(rows, now=REF)
    assert block is not None
    assert block.section == Section.MEMORY
    assert block.block_id == "webhook-events"
    assert block.priority == 3
    assert "ci.failure" in block.text and "build.done" in block.text

    assembled = ContextEngine().assemble(
        [block, ContextBlock(section=Section.USER, text="what failed?", priority=0, block_id="user")]
    )
    assert "ci.failure" in assembled.prompt
    assert "what failed?" in assembled.prompt
    assert assembled.report.fits


def test_block_none_for_empty_or_out_of_window():
    assert block_from_rows([], now=REF) is None
    assert block_from_rows([_row(48, "critical", "webhook:bot", "old — x")], now=REF) is None


def test_kill_switch(monkeypatch):
    monkeypatch.setenv("SUPREMEAI_WEBHOOK_CONTEXT", "off")
    assert webhook_context_enabled() is False
    monkeypatch.setenv("SUPREMEAI_WEBHOOK_CONTEXT", "on")
    assert webhook_context_enabled() is True

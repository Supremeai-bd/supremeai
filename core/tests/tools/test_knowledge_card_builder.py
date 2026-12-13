"""Characterization checks for the category-split knowledge-card registry."""

from __future__ import annotations

import dataclasses
import hashlib
import json

from core.tools.knowledge.card_builder import build_knowledge_cards

EXPECTED_CARD_COUNT = 52
# বাংলা (2026-12-14, #2265 nightly red): B1 batch-7 hard-cut (#2184)-এ card ডেটা বৈধভাবে
# বদলেছিল — master_cognitive_orchestrator → cognitive_pipeline_dispatcher পুনঃনির্দেশ ও
# crew_departments → swarm_agent_roles বিনিময় — কিন্তু characterization pin হালনাগাদ হয়নি
# (484e6e = 90f4ce7a যুগের মাপা)। মাপা বর্তমান payload এখন পিন (count 52 অপরিবর্তিত)।
EXPECTED_CARD_PAYLOAD_SHA256 = "55e66cdbb0106e539800cdf9e4b0b3496ad41c92862ad56a5515a7b0274129b2"


def _payload(cards: list[object]) -> str:
    return json.dumps(
        [dataclasses.asdict(card) for card in cards],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def test_category_split_preserves_card_data_and_order() -> None:
    cards = build_knowledge_cards()

    assert len(cards) == EXPECTED_CARD_COUNT
    assert (
        hashlib.sha256(_payload(cards).encode("utf-8")).hexdigest() == EXPECTED_CARD_PAYLOAD_SHA256
    )


def test_each_build_returns_fresh_card_objects() -> None:
    first = build_knowledge_cards()
    second = build_knowledge_cards()

    assert first == second
    assert all(left is not right for left, right in zip(first, second, strict=True))

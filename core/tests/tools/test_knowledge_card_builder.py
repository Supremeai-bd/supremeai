"""Characterization checks for the category-split knowledge-card registry."""

from __future__ import annotations

import dataclasses
import hashlib
import json

from core.tools.knowledge.card_builder import build_knowledge_cards

EXPECTED_CARD_COUNT = 52
EXPECTED_CARD_PAYLOAD_SHA256 = "484e6edba3ee25f190f6064faaba43a8f2dc46f98bd046dc6d5893ff112f8f91"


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

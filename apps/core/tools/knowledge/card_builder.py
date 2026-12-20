from __future__ import annotations

# বাংলা: sibling `tools.*` শর্ট-নাম ইমপোর্ট ইচ্ছাকৃতভাবে **একটাই** থাকে (আগের মতো)।
# import_namespace_guard-এর নিয়ম: প্যাকেজের ভিতরের sibling মডিউল শর্ট-নামে টেনে
# আনা যাবে না (twin-নেমের ঝুঁকি)। তাই বাকি ছয়টা মডিউল ওই এক প্যাকেজ হ্যান্ডল
# থেকেই নেওয়া হয় — কার্ড স্প্লিট করলেও শর্ট-নামের সংখ্যা বাড়ে না।
try:
    from tools.knowledge import cards as _cards_pkg
except ImportError:
    from . import cards as _cards_pkg

ToolKnowledgeCard = _cards_pkg.ToolKnowledgeCard
build_engine_cards = _cards_pkg.build_engine_cards
build_evolution_cards = _cards_pkg.build_evolution_cards
build_memory_cards = _cards_pkg.build_memory_cards
build_orchestrator_cards = _cards_pkg.build_orchestrator_cards
build_radar_cards = _cards_pkg.build_radar_cards
build_shield_cards = _cards_pkg.build_shield_cards


def build_knowledge_cards() -> list[ToolKnowledgeCard]:
    """Build the same ordered card list while keeping category data separate."""
    categorized = (
        *build_radar_cards(),
        *build_shield_cards(),
        *build_engine_cards(),
        *build_memory_cards(),
        *build_orchestrator_cards(),
        *build_evolution_cards(),
    )
    return [card for _, card in sorted(categorized, key=lambda indexed_card: indexed_card[0])]

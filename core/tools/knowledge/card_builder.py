from __future__ import annotations

try:
    from tools.knowledge.cards import ToolKnowledgeCard
    from tools.knowledge.cards_engine import build_engine_cards
    from tools.knowledge.cards_evolution import build_evolution_cards
    from tools.knowledge.cards_memory import build_memory_cards
    from tools.knowledge.cards_orchestrator import build_orchestrator_cards
    from tools.knowledge.cards_radar import build_radar_cards
    from tools.knowledge.cards_shield import build_shield_cards
except ImportError:
    from .cards import ToolKnowledgeCard
    from .cards_engine import build_engine_cards
    from .cards_evolution import build_evolution_cards
    from .cards_memory import build_memory_cards
    from .cards_orchestrator import build_orchestrator_cards
    from .cards_radar import build_radar_cards
    from .cards_shield import build_shield_cards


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

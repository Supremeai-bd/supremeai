"""বাংলা: competitive kit-এর demo অংশ; পুরনো আচরণ অপরিবর্তিত।"""

from core.monitoring.logging_config import logger

from .citations import CitationVerifier
from .confidence import ConfidenceScorer
from .context import SmartContextManager
from .personality import PersonalityEngine, PersonalityType
from .routing import MultiLLMRouter
from .safety import SAFETY_CONFIGS, SafetyLevel, TunableSafetyLayer


async def demonstrate_competitive_advantages():
    """Show off all our competitive advantages!"""

    logger.debug("\n" + "=" * 70)
    logger.debug("🏆 SUPERAI COMPETITIVE ADVANTAGE DEMONSTRATION")
    logger.debug("=" * 70)

    # 1. Show Personality System
    logger.debug("\n🎭 1. PERSONALITY ENGINE (No competitor has this!)")
    logger.debug("-" * 50)
    engine = PersonalityEngine()

    for personality in list(PersonalityType)[:3]:
        config = engine.set_personality(personality)
        logger.debug(f"\n{config.emoji} {config.name}:")
        logger.debug(f"   Sample: {config.response_style['greeting']}")

    # 2. Show Tunable Safety
    logger.debug("\n\n🛡️ 2. TUNABLE SAFETY LAYER (Exploits ChatGPT's censorship!)")
    logger.debug("-" * 50)
    safety = TunableSafetyLayer(SafetyLevel.PROFESSIONAL)

    test_content = "This is some sample content to check"
    result = safety.check_content(test_content)
    logger.debug(f"Safety Level: {safety.current_level.value}")
    logger.debug(f"Content Allowed: {result['allowed']}")
    logger.debug(f"Confidence: {result['confidence']}")

    # Show different levels
    logger.debug("\nAvailable Safety Levels:")
    for level in SafetyLevel:
        config = SAFETY_CONFIGS[level]
        logger.debug(f"  • {level.value}: {(config['strictness'] * 100):.0f}% strict")

    # 3. Show Confidence Scoring
    logger.debug("\n\n📊 3. CONFIDENCE SCORING (Exploits hallucination problem!)")
    logger.debug("-" * 50)
    scorer = ConfidenceScorer()

    sample_query = "What is quantum computing?"
    sample_response = """Quantum computing is a revolutionary technology that harnesses quantum mechanical phenomena. According to research published in Nature 2024, quantum computers can solve certain problems exponentially faster than classical computers. IBM, Google, and startups like IonQ are leading development."""

    confidence = scorer.score_response(sample_query, sample_response)
    logger.debug(f"Overall Confidence: {confidence.overall * 100:.0f}%")
    logger.debug("\nBreakdown:")
    for metric, value in confidence.breakdown.items():
        bar = "█" * int(value * 10) + "░" * (10 - int(value * 10))
        logger.debug(f"  {metric}: {bar} {value * 100:.0f}%")
    logger.debug("\nSuggestions:")
    for suggestion in confidence.suggestions[:3]:
        logger.debug(f"  • {suggestion}")

    # 4. Show Smart Context
    logger.debug("\n\n🧠 4. SMART CONTEXT MANAGER (Beats Claude's 200K limit!)")
    logger.debug("-" * 50)
    context_manager = SmartContextManager(max_active_tokens=1000)

    # Simulate long conversation
    for i in range(20):
        await context_manager.add_message(
            "user" if i % 2 == 0 else "assistant",
            f"This is message number {i}. " * 10,  # Make it long
        )

    summary = context_manager.get_full_context_summary()
    logger.debug(f"Active Messages: {summary['active_messages']}")
    logger.debug(f"Archived Fragments: {summary['archived_fragments']}")
    logger.debug(f"Total Tokens Ever Used: {summary['total_tokens_ever']:.0f}")
    logger.debug(f"Compression Ratio: {summary['compression_ratio']:.1f}x")

    # 5. Show Multi-LLM Routing
    logger.debug("\n\n🔄 5. MULTI-LLM ROUTER (Uses competitors as muscle!)")
    logger.debug("-" * 50)
    router = MultiLLMRouter()

    # Simulate various requests
    tasks = [
        ("Write a Python function to sort a list", "coding"),
        ("Explain quantum entanglement simply", "qa"),
        ("Write a poem about coding", "creative_writing"),
        ("Summarize the benefits of AI", "analysis"),
    ]

    for prompt, task_type in tasks:
        result = await router.route_request(prompt, task_type=task_type)
        logger.debug(f"\nTask: {task_type}")
        logger.debug(f"  Routed to: {result['provider']}/{result['model']}")
        logger.debug(f"  Cost: ${result['cost']:.4f}")
        logger.debug(f"  Latency: {result['latency_ms']}ms")
        logger.debug(f"  Cached: {'Yes ✓' if result['cached'] else 'No'}")

    # Final stats
    logger.debug("\n\n📈 USAGE STATISTICS:")
    stats = router.get_usage_stats()
    logger.debug(f"Total Requests: {stats['total_requests']}")
    logger.debug(f"Total Cost: ${stats['total_cost_usd']:.4f}")
    logger.debug(f"vs OpenAI Only: ${stats['savings_vs_openai_only']:.2f} saved!")
    logger.debug("\nBy Provider:")
    for provider, data in stats["by_provider"].items():
        logger.debug(f"  {provider}: {data['requests']} req ({data['percentage']}%)")

    logger.debug("\n" + "=" * 70)
    logger.debug("✅ Competitive advantage demonstration complete!")
    logger.debug("=" * 70 + "\n")

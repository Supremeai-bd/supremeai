"""বাংলা: আগের CLI এখন `python -m core.competitive_kit` দিয়ে চলে।"""

import asyncio

from core.monitoring.logging_config import logger

from .demo import demonstrate_competitive_advantages
from .personality import PersonalityType
from .safety import SafetyLevel

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="SuperAI Competitive Advantage Kit")
    parser.add_argument("--demo", action="store_true", help="Run demonstration")
    parser.add_argument(
        "--personality",
        choices=[p.value for p in PersonalityType],
        help="Test specific personality",
    )
    parser.add_argument(
        "--safety-level", choices=[s.value for s in SafetyLevel], help="Set safety level"
    )

    args = parser.parse_args()

    if args.demo:
        asyncio.run(demonstrate_competitive_advantages())
    else:
        logger.debug("""
╔═══════════════════════════════════════════════════════════════════╗
║       SuperAI Competitive Advantage Implementation Kit            ║
╠═══════════════════════════════════════════════════════════════════╣
║                                                                   ║
║  Components Included:                                              ║
║  1. 🎭 Personality Engine (6 unique personalities)                 ║
║  2. 🛡️ Tunable Safety Layer (5 levels vs competitors' fixed)     ║
║  3. 📊 Confidence Scoring (Transparent AI trust)                   ║
║  4. 🔗 Citation Verifier (Validates links unlike Perplexity)       ║
║  5. 🧠 Smart Context Manager (Unlimited memory!)                  ║
║  6. 🔄 Multi-LLM Router (Uses competitors as muscle!)             ║
║                                                                   ║
║  Usage:                                                           ║
║    python superai_competitive_kit.py --demo   Run full demo        ║
║                                                                   ║
╚═══════════════════════════════════════════════════════════════════╝
        """)

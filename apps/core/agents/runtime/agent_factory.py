import json

from sqlalchemy.ext.asyncio import AsyncSession

from core.llm.llm_gateway import llm_gateway
from core.models.dynamic_agent import DynamicAgent
from core.monitoring.logging_config import logger


class DynamicAgentFactory:
    """
    এজেন্ট ফ্যাক্টরি যা রিকোয়েস্ট অনুযায়ী ডাইনামিকালি কাস্টম এজেন্ট কনফিগারেশন তৈরি ও ডাটাবেজে রেজিস্ট্রি করে (অ্যাসিনক্রোনাস)।
    """

    def __init__(self, db_session: AsyncSession = None):
        self.db = db_session

    def get_registered_agent(self, agent_name: str) -> dict | None:
        from pathlib import Path

        # বাংলা মন্তব্য: domain package-এ সরায় registry JSON এখনো core/ রুটে;
        # parents[2] দিয়ে আগের core/ অবস্থানই ধরা হচ্ছে।
        registry_path = Path(__file__).resolve().parents[2] / "agent_registry.json"
        if not registry_path.exists():
            return None

        try:
            with open(registry_path, encoding="utf-8") as f:
                registry = json.load(f)
                return registry.get(agent_name)
        except Exception as e:
            logger.error(f"Failed to read agent_registry.json: {e}")
            return None

    async def create_specialized_agent(self, task_description: str) -> dict:
        """
        বাংলা মন্তব্য: প্রিমিয়াম এআই ব্যবহার করে টাস্কের জন্য একটি এক্সিকিউটেবল পাইথন স্ক্রিপ্ট তৈরি করবে।
        এটি এখন আর শুধু ব্রাউজার অটোমেশন নয়, বরং যেকোনো কাজের জন্য একটি "Synthesized Skill"।
        """
        logger.info(f"Generating a new autonomous agent for task: {task_description}")

        # বাংলা মন্তব্য (owner 2026-11-29): novel/unpreset চাহিদার এক বাস্তব surface
        # এই factory — তাই জেনারেট-হওয়া স্ক্রিপ্টও সততা-চুক্তি মানবে এবং সিস্টেমের
        # নিজের promoted জ্ঞান (অতীত সমাধান) কাজে লাগবে। দুটোই সৎ-ব্যর্থ হয় (খালি হলে নেই)।
        try:
            from core.services.honesty.curriculum import load_curriculum, prompt_block

            factory_contract = prompt_block(load_curriculum(), scope="tools")
        except Exception as exc:
            raise RuntimeError(f"honesty curriculum failed to load (agent factory): {exc}") from exc

        try:
            from core.services.knowledge.recall import recall_insights, render_insights

            past = render_insights(await recall_insights(task_description[:400], limit=2))
        except Exception as exc:
            logger.warning(f"[agent-factory] knowledge recall failed (honest skip): {exc}")
            past = ""

        # বাংলা (2026-12-09 reuse): refine-করা skill templates/guardsও factory
        # prompt-এ — generic surface বলে task-filter নেই (ক্যাপ + kill-switch
        # shared builder-এ), সবসময় reference data হিসেবে।
        try:
            from core.learning.skill_template_writer import render_learned_knowledge_block

            learned = render_learned_knowledge_block(None)
        except Exception as exc:
            logger.warning(f"[agent-factory] learned-knowledge inject skipped (honest): {exc}")
            learned = ""

        system_prompt = (
            "You are the SupremeAI Agent Factory. Your job is to generate a Python script that can solve the given task. "
            "The script should be self-contained and executable. "
            "Return a raw JSON object containing 'agent_name', 'description', and 'script' (the Python code as a string). "
            "Do not return conversational text or markdown codeblocks.\n\n"
            "HONESTY CONTRACT for the generated script (non-negotiable):\n"
            "- The script must report failures honestly (print/return the real error) — never fabricate a success value.\n"
            "- Claims like 'done/saved/sent' require the script to verify the real effect first; otherwise return an explicit NOT_VERIFIED verdict.\n"
            "- Never bypass security guards, hit private/internal endpoints, or touch secrets.\n"
            "- If the task cannot be done with the available environment, the script must say so instead of pretending.\n\n"
            f"{factory_contract}\n"
        )
        if past:
            system_prompt += (
                "\nSYSTEM KNOWLEDGE — how this system solved similar problems before "
                "(reuse the approach, respect the guardrails):\n"
                f"{past}\n"
            )
        if learned:
            system_prompt += f"\n{learned}\n"

        # আগের execution_steps ভিত্তিক প্রম্পট এখন আরও জেনেরিক পাইথন স্ক্রিপ্টে পরিবর্তিত হয়েছে
        prompt = f"Create a Python script to solve this task: '{task_description}'"

        # বাংলা: আগে model_filters=["claude-3-5-sonnet"] হার্ডকোড ছিল — claude না থাকলে crash হতো।
        # এখন task_type="coding" দিয়ে llm_gateway নিজে best available model বেছে নেবে (failover সহ)।
        response = await llm_gateway.acompletion(
            prompt=prompt,
            system_prompt=system_prompt,
            task_type="coding",
        )

        try:
            agent_config = json.loads(response.get("text"))
        except Exception as e:
            logger.error(f"Failed to parse AI generated agent configuration JSON: {e}")
            import time

            agent_config = {
                "agent_name": f"AutoAgent_{int(time.time())}",
                "description": task_description,
                # বাংলা: fallback script-এ logger ব্যবহার করা যাবে না, কারণ script একটি string হিসেবে exec হবে
                "script": "print('Error: AI failed to generate a valid script.')",
            }

        # ডাটাবেজে আজীবনের জন্য সেভ করে রাখা
        # বাংলা মন্তব্য: script (str) কে JSON-compatible dict-এ মোড়ানো হচ্ছে — type mismatch fix
        script_content = agent_config.get("script", "")
        steps_data = (
            {"script": script_content} if isinstance(script_content, str) else script_content
        )
        await self._save_agent_to_registry(
            name=agent_config.get("agent_name"),
            description=agent_config.get("description", task_description),
            steps=steps_data,
        )

        return agent_config

    async def _save_agent_to_registry(self, name: str, description: str, steps: str | dict | list):
        try:
            from sqlalchemy import select

            stmt = select(DynamicAgent).where(DynamicAgent.name == name)
            result = await self.db.execute(stmt)
            existing = result.scalars().first()
            if existing:
                existing.execution_steps = steps  # আগে থেকেই মোড়ানো আছে, তাই সরাসরি অ্যাসাইন করা হলো
                existing.description = description
            else:
                new_agent = DynamicAgent(name=name, description=description, execution_steps=steps)
                self.db.add(new_agent)
            await self.db.commit()
            logger.success(f"🧠 [AgentFactory] New skill learned and registered: '{name}'")
        except Exception as exc:
            # বাংলা: db session None হলে rollback() ডাকলে AttributeError হবে — গার্ড যোগ করা হলো
            if self.db:
                await self.db.rollback()
            logger.error(f"Failed to save dynamic agent to registry: {exc}")

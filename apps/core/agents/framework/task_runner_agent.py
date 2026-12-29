from __future__ import annotations

import asyncio
import traceback
from dataclasses import dataclass
from typing import Any

from core.agents.framework.capability_receipts import (
    aggregate_status,
    evidence_digest,
    make_receipt,
)
from core.errors.error_bus import with_error_bus
from core.monitoring.logging_config import logger
from core.performance_enhancer import get_performance_optimizer


@dataclass
class StepResult:
    name: str
    success: bool
    output: Any = None
    error: str | None = None
    # বাংলা মন্তব্য (#2161): executor wired না থাকলে step "unsupported" — কাজ হয়নি,
    # তাই success=False; কিন্তু এটা crash/ব্যর্থতাও নয়, তাই self-healing ডাকা হয় না।
    unsupported: bool = False


def _step_receipt(result: StepResult) -> dict[str, Any]:
    """বাংলা মন্তব্য (#2165): একটি step-এর সত্য-রসিদ।

    - সফল step = ``completed`` (executor চালিয়ে ফল পেয়েছে);
    - ``unsupported`` step = ``blocked`` — কোনো executor wired নেই, কিছুই চেষ্টা হয়নি;
    - অন্যথায় ``failed`` — চেষ্টা হয়েছে কিন্তু যাচাইযোগ্য ফল নেই।
    """
    if result.success:
        # বাংলা (audit P1 #2374): completed = post-condition digest ছাড়া হয় না।
        return make_receipt(
            result.name,
            "completed",
            executor="core",
            evidence=evidence_digest(result.output),
        )
    detail = result.error
    if not detail and isinstance(result.output, dict):
        detail = str(result.output.get("message") or "") or None
    if result.unsupported:
        return make_receipt(result.name, "blocked", executor="core", detail=detail)
    return make_receipt(result.name, "failed", executor="core", detail=detail)


class AutonomousAgent:
    @with_error_bus("__init__")
    def __init__(self, name: str = "autonomous-agent") -> None:
        self.name = name
        self.history: list[dict[str, Any]] = []
        # বাংলা মন্তব্য (#2161): আগে summarize/execute placeholder step থেকেই
        # AutoSkillCreator দিয়ে "auto-skill" বানানো হতো — অথচ কোনো কাজ চলেনি, তাই
        # অচল কাজ থেকে ভুয়া "শেখা" skill তৈরি হতো। hook সরানো হয়েছে।

        # Add performance optimizer
        self.performance_optimizer = get_performance_optimizer()

    def plan(self, task_description: str) -> dict[str, Any]:
        lowered = (task_description or "").lower()
        plan: dict[str, Any] = {"steps": [], "summary": ""}
        if any(word in lowered for word in ["fix", "debug", "error", "issue"]):
            plan["summary"] = "Investigate issue, propose fix, apply fix, verify."
            plan["steps"] = [
                "investigate",
                "propose_fix",
                "apply_fix",
                "verify",
            ]
        elif any(word in lowered for word in ["build", "create", "implement", "feature"]):
            plan["summary"] = "Scaffold implementation, implement core, add basic tests."
            plan["steps"] = [
                "scaffold",
                "implement",
                "basic_tests",
            ]
        elif any(word in lowered for word in ["analyze", "review", "audit"]):
            plan["summary"] = "Read inputs, analyze structure, summarize findings."
            plan["steps"] = [
                "read_inputs",
                "analyze",
                "summarize",
            ]
        else:
            plan["summary"] = "Default quick execution."
            plan["steps"] = ["execute", "summarize"]
        return plan

    def execute(self, task_description: str, context: str | None = None) -> dict[str, Any]:
        plan = self.plan(task_description)
        results: list[StepResult] = []

        # Track execution performance
        import time

        start_time = time.time()

        for step in plan["steps"]:
            try:
                step_result = self._run_step(step, task_description, context)
                results.append(step_result)
            except Exception as exc:  # pylint: disable=broad-except
                logger.exception("Agent step failed")
                results.append(
                    StepResult(
                        name=step,
                        success=False,
                        error="".join(traceback.format_exception_only(type(exc), exc)).strip(),
                    )
                )
                break

        time.time() - start_time

        self.history.append(
            {
                "task": task_description,
                "context": context,
                "plan": plan,
                "results": [
                    {
                        "name": r.name,
                        "success": r.success,
                        "unsupported": r.unsupported,
                        "output": r.output,
                        "error": r.error,
                    }
                    for r in results
                ],
            }
        )
        # বাংলা মন্তব্য (#2161): placeholder (unsupported) step কখনো success গোনা হয় না।
        # status: "success" (সব step সত্যিই চলেছে) | "unsupported" (কোনো step-এর
        # executor নেই, কিছুই করা হয়নি) | "failed" (কোনো step আসলে ব্যর্থ)।
        unsupported_steps = [r.name for r in results if r.unsupported]
        failed = [r for r in results if not r.success and not r.unsupported]
        success = bool(results) and not unsupported_steps and not failed
        status = "failed" if failed else ("unsupported" if unsupported_steps else "success")
        outputs = [
            result.output for result in results if result.success and result.output is not None
        ]
        errors = [result.error for result in results if result.error]
        # বাংলা মন্তব্য (#2165): পুরনো status/keys অক্ষুণ্ণ; রসিদ ও সমষ্টি যোগ করা হচ্ছে।
        receipts = [_step_receipt(result) for result in results]

        # Handle real failures with self-healing (unsupported ≠ crash, তাই এখানে নয়)
        if failed:
            try:
                asyncio.get_running_loop()
                if not hasattr(self, "_background_tasks"):
                    self._background_tasks = set()
                task = asyncio.ensure_future(
                    self.performance_optimizer.handle_failure(
                        error_type="AGENT_EXECUTION_ERROR",
                        error_message=f"Agent {self.name} failed to complete task: {task_description}",
                        context={
                            "agent_name": self.name,
                            "task_description": task_description,
                            "context": context,
                            "failed_step": results[-1].name if results else "unknown",
                            "error": results[-1].error
                            if results and results[-1].error
                            else "unknown",
                            "dependency_tree": ["autonomous_agent", self.name],
                        },
                    )
                )
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)
            except RuntimeError:
                # If no event loop is running, run it directly
                asyncio.run(
                    self.performance_optimizer.handle_failure(
                        error_type="AGENT_EXECUTION_ERROR",
                        error_message=f"Agent {self.name} failed to complete task: {task_description}",
                        context={
                            "agent_name": self.name,
                            "task_description": task_description,
                            "context": context,
                            "failed_step": results[-1].name if results else "unknown",
                            "error": results[-1].error
                            if results and results[-1].error
                            else "unknown",
                            "dependency_tree": ["autonomous_agent", self.name],
                        },
                    )
                )

        return {
            "success": success,
            "status": status,
            "unsupported_steps": unsupported_steps,
            "plan": plan,
            "steps": [r.name for r in results],
            "output": outputs[-1] if outputs else None,
            "outputs": outputs,
            "errors": errors,
            "receipts": receipts,
            "capability_status": aggregate_status(receipts),
        }

    # বাংলা মন্তব্য (#2161): কোনো step-এ এখনো আসল executor wired নেই। প্রতিটি step
    # স্পষ্ট বলে কী করা হয়নি; real executor যুক্ত হলে এই map-এর বাইরে আলাদা handler
    # দিয়ে success=True ফেরত দিতে হবে — placeholder কখনো success নয়।
    _UNWIRED_STEP_MESSAGES: dict[str, str] = {
        "investigate": "NOT PERFORMED: no investigation tooling is wired into this pipeline step.",
        "propose_fix": "NOT GENERATED: no proposal tooling is wired into this pipeline step.",
        "apply_fix": "NOT APPLIED: no fix tooling is wired into this pipeline step; nothing changed.",
        "verify": "NOT VERIFIED: no test runner is wired into this pipeline step.",
        "scaffold": "NOT SCAFFOLDED: no scaffolding tooling is wired into this pipeline step.",
        "implement": "NOT IMPLEMENTED: no coding tooling is wired into this pipeline step.",
        "basic_tests": "NOT WRITTEN: no test-authoring tooling is wired into this pipeline step.",
        "read_inputs": "NOT READ: no input-gathering tooling is wired into this pipeline step.",
        "analyze": "NOT ANALYZED: no analysis tooling is wired into this pipeline step.",
        "summarize": "NOT SUMMARIZED: no summarization tooling is wired into this pipeline step.",
        "execute": "NOT EXECUTED: no execution tooling is wired into this pipeline step.",
    }

    def _run_step(self, step: str, task_description: str, context: str | None) -> StepResult:
        message = self._UNWIRED_STEP_MESSAGES.get(step, f"Step `{step}` has no handler.")
        return StepResult(
            name=step,
            success=False,
            unsupported=True,
            output={"message": message, "step": step, "performed": False},
        )

    def reflect(self, run: dict[str, Any]) -> dict[str, Any]:
        failures = [err for err in run.get("errors", []) if err]
        unsupported = set(run.get("unsupported_steps", []))
        return {
            "success": run.get("success", False),
            # বাংলা মন্তব্য (#2161): যে step চলেইনি সেটা "completed" নয়।
            "completed_steps": [s for s in run.get("steps", []) if s not in unsupported],
            "unsupported_steps": sorted(unsupported),
            "failures": failures,
            "improvements": (
                ["Reduce broad step scope and add explicit verify step."] if failures else []
            ),
        }

    def run(self, task_description: str, context: str | None = None) -> dict[str, Any]:
        run = self.execute(task_description, context)
        reflection = self.reflect(run)
        return {"run": run, "reflection": reflection}

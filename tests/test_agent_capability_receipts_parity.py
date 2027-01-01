"""Capability receipts — contract parity + Core/Gateway honesty (issue #2165).

বাংলা: সক্ষমতার রসিদের একক শব্দভাণ্ডার ``public-mirror/packages/contracts/agent-capability-receipts.json``।
এই স্যুট (ক) Python মডিউলকে JSON-এর সাথে মেলায়, (খ) JSON-এর ``examples`` দিয়ে সমষ্টি
যাচাই করে, (গ) Core রানার/রুট ও Gateway টুল-লুপে পিন করে যে যা চলেনি তা কখনো
``completed`` বলা হয় না — ``blocked``/``failed``/``queued`` বলা হয়।
TypeScript দিক ``infra/edge-gateway/src/lib/agentCapabilityReceipts.test.ts``-এ
একই JSON-এর সাথে মেলানো হয়।
"""

from __future__ import annotations

import json
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.agents.framework import capability_receipts as receipts_mod
from core.agents.framework.task_runner_agent import AutonomousAgent, StepResult

CONTRACT = receipts_mod.CONTRACT
PROMPT = "fix the failing login test and verify the build"


# --------------------------------------------------------------------------- #
# Contract parity
# --------------------------------------------------------------------------- #
class TestContractParity:
    def test_module_constants_come_from_the_json_contract(self):
        assert receipts_mod.LIFECYCLE == tuple(CONTRACT["lifecycle"])
        assert receipts_mod.STATUSES == tuple(CONTRACT["statuses"])
        assert receipts_mod.EXECUTORS == tuple(CONTRACT["executors"])
        assert receipts_mod.AGGREGATE_ONLY_STATUSES == tuple(CONTRACT["aggregateOnlyStatuses"])
        assert receipts_mod.RECEIPT_STATUSES == tuple(
            s for s in CONTRACT["statuses"] if s not in CONTRACT["aggregateOnlyStatuses"]
        )
        assert receipts_mod.AGGREGATION == CONTRACT["aggregation"]

    def test_stage_rules_match_the_contract(self):
        assert set(receipts_mod.STAGE_BY_STATUS) == set(CONTRACT["stageByStatus"])
        for status, rule in CONTRACT["stageByStatus"].items():
            assert receipts_mod.STAGE_BY_STATUS[status]["allowed"] == tuple(rule["allowed"])
            assert receipts_mod.STAGE_BY_STATUS[status]["default"] == rule["default"]

    def test_contract_file_on_disk_is_the_loaded_contract(self):
        # বাংলা মন্তব্য (#3262): মডিউল এখন নিজে পাথ বানায় না — সিস্টেমের চুক্তি-লোডার বানায়। তাই
        # canonical SSOT (public-mirror) আর standalone ইমেজের vendored কপি — দুটোই লোড-কৃত চুক্তির সমান।
        from core.security import contract_loader

        canonical = contract_loader._CONTRACTS_ROOT / receipts_mod.CONTRACT_FILENAME
        on_disk = json.loads(canonical.read_text(encoding="utf-8"))
        assert on_disk == receipts_mod.load_contract() == CONTRACT
        vendored = contract_loader._VENDORED_ROOT / receipts_mod.CONTRACT_FILENAME
        assert json.loads(vendored.read_text(encoding="utf-8")) == CONTRACT
        assert CONTRACT["contract"] == "agent-capability-receipts"

    @pytest.mark.parametrize("example", CONTRACT["examples"], ids=lambda e: e["name"])
    def test_contract_examples_aggregate_as_declared(self, example):
        receipts = [
            receipts_mod.make_receipt(
                "probe",
                status,
                executor="edge",
                evidence="verifier:test-probe" if status == "completed" else None,
            )
            for status in example["receipts"]
        ]
        assert receipts_mod.aggregate_status(receipts) == example["status"]

    def test_make_receipt_is_fail_closed(self):
        with pytest.raises(ValueError):
            receipts_mod.make_receipt("x", "partial", executor="edge")
        with pytest.raises(ValueError):
            receipts_mod.make_receipt("x", "completed", executor="edge", stage="queued")
        with pytest.raises(ValueError):
            receipts_mod.make_receipt("x", "blocked", executor="edge", stage="executed")
        with pytest.raises(ValueError):
            receipts_mod.make_receipt("x", "completed", executor="nobody", evidence="verifier:v")
        with pytest.raises(ValueError):
            receipts_mod.make_receipt("  ", "completed", executor="edge", evidence="verifier:v")

    def test_completed_without_evidence_is_refused(self):
        # audit P1 #2374: completed কখনো প্রমাণ ছাড়া তৈরি হবে না।
        with pytest.raises(ValueError, match="requires evidence"):
            receipts_mod.make_receipt("web_browse", "completed", executor="edge")
        with pytest.raises(ValueError, match="requires evidence"):
            receipts_mod.make_receipt("web_browse", "completed", executor="edge", evidence="")
        with pytest.raises(ValueError, match="malformed evidence"):
            receipts_mod.make_receipt("web_browse", "completed", executor="edge", evidence="looks-good")
        with pytest.raises(ValueError, match="malformed evidence"):
            receipts_mod.make_receipt("web_browse", "failed", executor="edge", evidence="postcondition:sha256:xyz")

    def test_evidence_digest_is_deterministic_and_well_formed(self):
        a = receipts_mod.evidence_digest({"b": 1, "a": [1, 2]})
        assert a == receipts_mod.evidence_digest({"a": [1, 2], "b": 1})
        assert a != receipts_mod.evidence_digest({"a": [1, 3], "b": 1})
        assert receipts_mod.is_valid_evidence(a)
        assert receipts_mod.is_valid_evidence("verifier:search-results")
        assert not receipts_mod.is_valid_evidence("verifier:")
        assert not receipts_mod.is_valid_evidence(None)

    def test_receipt_shape_and_defaults(self):
        assert receipts_mod.make_receipt(
            "web_browse", "completed", executor="edge", evidence="verifier:browse"
        ) == {
            "capability": "web_browse",
            "executor": "edge",
            "stage": "completed",
            "status": "completed",
            "evidence": "verifier:browse",
        }
        assert receipts_mod.make_receipt(
            "open_virtual_browser",
            "queued",
            executor="client",
            stage="requested",
            action_id="act_browser_1",
            detail="budget exhausted",
        ) == {
            "capability": "open_virtual_browser",
            "executor": "client",
            "stage": "requested",
            "status": "queued",
            "actionId": "act_browser_1",
            "detail": "budget exhausted",
        }

    def test_validate_receipt_flags_tampering(self):
        good = receipts_mod.make_receipt("x", "completed", executor="edge", evidence="verifier:x")
        assert receipts_mod.validate_receipt(good) == []
        bare = {k: v for k, v in good.items() if k != "evidence"}
        assert receipts_mod.validate_receipt(bare)
        assert receipts_mod.validate_receipt({**good, "evidence": "nope"})
        assert receipts_mod.validate_receipt({**good, "stage": "executed"})
        assert receipts_mod.validate_receipt({**good, "status": "partial"})
        assert receipts_mod.validate_receipt({**good, "executor": "nobody"})
        assert receipts_mod.validate_receipt({**good, "capability": ""})
        with pytest.raises(ValueError):
            receipts_mod.aggregate_status([{**good, "stage": "executed"}])


# --------------------------------------------------------------------------- #
# Core runner
# --------------------------------------------------------------------------- #
class TestCoreRunnerReceipts:
    def test_unwired_steps_are_blocked_never_completed(self):
        run = AutonomousAgent("receipts-test").execute(PROMPT)
        # পুরনো চুক্তি অক্ষুণ্ণ
        assert run["status"] == "unsupported"
        assert run["success"] is False
        # নতুন রসিদ: প্রতিটি ধাপের জন্য একটি, সব blocked
        assert len(run["receipts"]) == len(run["steps"])
        assert {r["status"] for r in run["receipts"]} == {"blocked"}
        assert {r["executor"] for r in run["receipts"]} == {"core"}
        assert {r["stage"] for r in run["receipts"]} == {"requested"}
        assert run["capability_status"] == "blocked"
        assert all(r["detail"] for r in run["receipts"])

    def test_mixed_steps_aggregate_to_partial(self, monkeypatch):
        agent = AutonomousAgent("receipts-test")

        def fake_step(step, task_description, context):
            if step == "investigate":
                return StepResult(name=step, success=True, output={"done": True})
            return StepResult(name=step, success=False, unsupported=True, output={"message": "nope"})

        monkeypatch.setattr(agent, "_run_step", fake_step)
        run = agent.execute(PROMPT)
        assert run["status"] == "unsupported"
        assert [r["status"] for r in run["receipts"]] == ["completed", "blocked", "blocked", "blocked"]
        assert run["capability_status"] == "partial"

    def test_all_successful_steps_are_completed(self, monkeypatch):
        agent = AutonomousAgent("receipts-test")
        monkeypatch.setattr(
            agent,
            "_run_step",
            lambda step, task_description, context: StepResult(name=step, success=True, output={"ok": step}),
        )
        run = agent.execute(PROMPT)
        assert run["status"] == "success"
        assert run["capability_status"] == "completed"
        assert all(receipts_mod.validate_receipt(r) == [] for r in run["receipts"])

    def test_failed_step_is_failed_not_blocked(self, monkeypatch):
        agent = AutonomousAgent("receipts-test")

        def fake_step(step, task_description, context):
            if step == "investigate":
                return StepResult(name=step, success=False, error="boom")
            return StepResult(name=step, success=True, output={"ok": True})

        monkeypatch.setattr(agent, "_run_step", fake_step)
        run = agent.execute(PROMPT)
        assert run["status"] == "failed"
        assert run["receipts"][0] == {
            "capability": "investigate",
            "executor": "core",
            "stage": "executed",
            "status": "failed",
            "detail": "boom",
        }
        assert run["capability_status"] == "partial"


# --------------------------------------------------------------------------- #
# Core route
# --------------------------------------------------------------------------- #
@pytest.fixture()
def client():
    from core.api.dependencies import verify_autonomous_agent_token
    from core.api.routes import agent as agent_route

    app = FastAPI()
    app.include_router(agent_route.router)
    app.dependency_overrides[verify_autonomous_agent_token] = lambda: {"sub": "receipts-test"}
    with TestClient(app) as test_client:
        yield test_client


class TestCoreRouteReceipts:
    def test_plan_only_steps_are_queued_not_completed(self, client):
        res = client.post(
            "/api/v1/agents/execute",
            json={"task_id": "t-plan", "prompt": PROMPT, "auto_execute": False},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "planned"
        assert body["receipts"]
        assert {r["status"] for r in body["receipts"]} == {"queued"}
        assert {r["stage"] for r in body["receipts"]} == {"requested"}
        assert body["capability_status"] == "queued"
        assert "completed" not in body["result"].lower()

    def test_execution_receipts_are_returned_with_the_legacy_status(self, client):
        res = client.post(
            "/api/v1/agents/execute",
            json={"task_id": "t-run", "prompt": PROMPT, "auto_execute": True},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "unsupported"
        assert "NOT executed" in body["result"]
        assert body["capability_status"] == "blocked"
        assert {r["status"] for r in body["receipts"]} == {"blocked"}

    def test_response_helper_without_receipts_stays_additive(self):
        from core.api.routes.agent import _execution_response

        response = _execution_response("t-1", {"success": True, "output": "all steps finished"})
        assert response.status == "success"
        assert response.result == "all steps finished"
        assert response.receipts == []
        assert response.capability_status is None

    def test_response_helper_rejects_invalid_receipts(self):
        from core.api.routes.agent import _execution_response

        with pytest.raises(ValueError):
            _execution_response(
                "t-2",
                {
                    "success": True,
                    "output": "x",
                    "receipts": [{"capability": "x", "executor": "core", "stage": "executed", "status": "completed"}],
                },
            )


# --------------------------------------------------------------------------- #
# Gateway tool loop
# --------------------------------------------------------------------------- #
# বাংলা: রেসপন্স-ফ্যাক্টরি ও রুট-ফিক্সচার গেটওয়ে স্যুট থেকেই নেওয়া — নকল সংজ্ঞা নয় (dup guard)।
from gateway.tests.test_chat_tool_loop import (  # noqa: E402
    _client_and_fake,
    _post_body,
    _text_response,
    _tool_response,
)


class TestGatewayReceipts:
    async def test_refused_tool_is_blocked_and_info_shape_is_unchanged(self):
        from gateway.service.chat_tool_loop import run_server_tool_loop

        calls: list[dict] = []

        async def upstream(body):
            calls.append(body)
            if len(calls) == 1:
                return _tool_response("call_1", "delete_everything", json.dumps({"scope": "all"}))
            return _text_response("I cannot run that tool")

        sink: list[dict] = []
        _response, info = await run_server_tool_loop(
            {"messages": [{"role": "user", "content": "do it"}]}, upstream, receipt_sink=sink
        )
        assert info == {"executed": ["delete_everything"], "iterations": 2, "server_side": True}
        assert sink == [
            {
                "capability": "delete_everything",
                "executor": "gateway",
                "stage": "requested",
                "status": "blocked",
                "detail": "tool is not allowlisted for server-side execution",
            }
        ]

    async def test_no_tool_calls_keeps_info_and_empty_sink(self):
        from gateway.service.chat_tool_loop import run_server_tool_loop

        async def upstream(body):
            return _text_response("hello")

        sink: list[dict] = []
        _response, info = await run_server_tool_loop(
            {"messages": [{"role": "user", "content": "hi"}]}, upstream, receipt_sink=sink
        )
        assert info == {"executed": [], "iterations": 1, "server_side": True}
        assert sink == []

    async def test_budget_exhaustion_returns_queued_client_receipts(self):
        from gateway.service.chat_tool_loop import MAX_TOOL_CALLS_PER_TURN, run_server_tool_loop

        async def upstream(body):
            calls = [
                {"id": f"c{i}", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}
                for i in range(MAX_TOOL_CALLS_PER_TURN + 1)
            ]
            return {
                "choices": [
                    {"index": 0, "finish_reason": "tool_calls", "message": {"role": "assistant", "content": None, "tool_calls": calls}}
                ]
            }

        sink: list[dict] = []
        _response, info = await run_server_tool_loop(
            {"messages": [{"role": "user", "content": "many"}]}, upstream, receipt_sink=sink
        )
        assert info["executed"] == []
        assert len(sink) == MAX_TOOL_CALLS_PER_TURN + 1
        assert {r["status"] for r in sink} == {"queued"}
        assert {r["executor"] for r in sink} == {"client"}
        assert {r["stage"] for r in sink} == {"requested"}

    async def test_successful_tool_is_completed(self, monkeypatch):
        from gateway.service.chat_tool_loop import run_server_tool_loop

        fake_search = type(sys)("core.search")
        fake_search.web_search = lambda query, limit: [{"title": "T", "url": "https://e.com", "snippet": query}]
        monkeypatch.setitem(sys.modules, "core.search", fake_search)

        calls: list[dict] = []

        async def upstream(body):
            calls.append(body)
            if len(calls) == 1:
                return _tool_response("call_1", "web_search", json.dumps({"query": "dhaka weather"}))
            return _text_response("sunny")

        sink: list[dict] = []
        await run_server_tool_loop(
            {"messages": [{"role": "user", "content": "weather?"}]}, upstream, receipt_sink=sink
        )
        assert [r["status"] for r in sink] == ["completed"]
        assert sink[0]["executor"] == "gateway"
        assert sink[0]["stage"] == "completed"
        # post-condition digest: handler-এর আসল ফল থেকে তৈরি, খালি নয়।
        assert sink[0]["evidence"].startswith("postcondition:sha256:")

    async def test_soft_failure_is_failed_not_completed(self, monkeypatch):
        from gateway.service import url_open
        from gateway.service.chat_tool_loop import _execute_tool_call_with_receipt

        monkeypatch.setattr(url_open, "fetch_url_context", lambda messages: None)
        payload, receipt = await _execute_tool_call_with_receipt(
            "open_url", json.dumps({"url": "https://x.com"})
        )
        assert payload["result"]["error"] == "page could not be opened"
        assert receipt["status"] == "failed"
        assert receipt["stage"] == "executed"

    async def test_invalid_arguments_are_blocked(self):
        from gateway.service.chat_tool_loop import _execute_tool_call_with_receipt

        _payload, receipt = await _execute_tool_call_with_receipt("web_search", "not-json")
        assert receipt["status"] == "blocked"
        _payload, receipt = await _execute_tool_call_with_receipt("web_search", json.dumps({"wrong": 1}))
        assert receipt["status"] == "blocked"

    def test_summary_shape(self):
        from gateway.service.chat_tool_loop import capability_receipts_summary

        assert capability_receipts_summary([]) == {"receipts": [], "status": "completed"}
        summary = capability_receipts_summary(
            [
                receipts_mod.make_receipt(
                    "web_search", "completed", executor="gateway", evidence="verifier:search"
                ),
                receipts_mod.make_receipt("open_url", "failed", executor="gateway"),
            ]
        )
        assert summary["status"] == "partial"
        assert len(summary["receipts"]) == 2

    def test_route_stamps_receipts_beside_unchanged_tool_loop(self, monkeypatch):
        scripted = [
            _tool_response("call_1", "delete_everything", json.dumps({"scope": "all"})),
            _text_response("I cannot run that tool"),
        ]
        test_client, _seen = _client_and_fake(monkeypatch, scripted)
        response = test_client.post(
            "/v1/chat/completions", json=_post_body(), headers={"X-SupremeAI-Key": "k"}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["tool_loop"] == {
            "executed": ["delete_everything"],
            "iterations": 2,
            "server_side": True,
        }
        assert data["capability_receipts"]["status"] == "blocked"
        assert data["capability_receipts"]["receipts"][0]["capability"] == "delete_everything"

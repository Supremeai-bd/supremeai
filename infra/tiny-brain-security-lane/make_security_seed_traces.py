"""Security-Officer seed-trace generator for the Tiny Brain training ladder.

বাংলা: issue #4 ladder ধাপ ৪ (distill)-এর security-officer lane। নিজের codebase-এর
রিয়েল সিকিউরিটি সাবসিস্টেম + টুল ক্যাটালগের ওপর grounded goal→plan traces তৈরি
করে ``traces_seed.jsonl``-এ লেখে (F2-schema)। L2 planner-কে security/anti-hacking
officer হিসেবে ট্রেইন করার জন্য।

প্রতিটি trace:
- ``outcome="success"`` + ``verified=false`` — planning turn (no execution claimed)।
- ``consent_to_learn=true`` — Brain-এর 403 consent gate-এর প্রতিচ্ছবি।
- ``strategy.steps`` = dot-free capability identifiers (``tool_catalog_manifest.json``)।
  Dots are forbidden by ``build_trace_dataset._is_identifier``; the manifest maps
  each step_id back to its real tool name.
- কিছু trace-এ web-research steps (``web_search`` / ``open_url``) থাকে — "both" mode:
  planner proposes internet data collection, Gateway executes (SSRF-safe)।

CLI: ``python infra/tiny-brain-security-lane/make_security_seed_traces.py``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Tool identifiers verified-real in tool_catalog_manifest.json (dot-free step_id).
SYS = "system_parity_audit"
SECRET = "system_secret_inventory"
ERR = "recent_error_logs"
CI = "ci_gate"
CIE = "ci_evidence"
REL = "release_integrity"
PARITY = "schema_parity"
HEALTH = "service_health"
PROV = "provider_health"
DEP = "dependency_health"
RT = "runtime_metadata"
RECALL = "recall_memories"
SEM = "search_semantic"
INGEST = "ingest_document_rag"
STORE = "store_document"
FACTS = "search_learned_facts"
MCP_D = "mcp_discover"
MCP_L = "mcp_list"
ROUTE = "tiny_brain_route"
EXEC = "tiny_brain_exec"
VERIFY = "tiny_brain_verify"
EXP = "tiny_brain_experience"
WEB = "web_search"
OPEN = "open_url"
WEBAI = "web_ai"
SW = "search_web"

# (goal, [steps], source_kind) — grounded in real subsystems / tools.
SCENARIOS: list[tuple[str, list[str], str]] = [
    # --- Authorization / access-control auditing ---
    ("Audit which admin routes require JIT OTP under AutonoGuard SENSITIVE_OPS",
     [SYS, SECRET, ERR], "dynamic_plan"),
    ("List every endpoint that triggers Anti-Hacking enforcement and verify the OTP gate",
     [SYS, SECRET, CI], "dynamic_plan"),
    ("Confirm JWT secret meets the 64-byte floor and the canonical env name is set",
     [SECRET, SYS], "route"),
    ("Find privilege-escalation paths where a read tool can reach a sensitive op",
     [SYS, SECRET, REL], "dynamic_plan"),
    # --- SSRF / web safety ---
    ("Check the Web Learning Policy allow/block list and confirm metadata IPs are blocked",
     [SYS, OPEN, WEB], "dynamic_plan"),
    ("Validate that no internal endpoint can be reached via SSRF from the chat gateway",
     [SYS, HEALTH, OPEN], "dynamic_plan"),
    ("Gather the latest SSRF mitigation guidance from docs.python.org and apply to our policy",
     [WEB, SYS, STORE], "dynamic_plan"),
    # --- Vulnerability / dependency research (internet data) ---
    ("Research current CVEs for our dependencies and summarize which affect us",
     [DEP, WEB, STORE], "dynamic_plan"),
    ("Pull the GitHub advisory feed for our pinned packages and cross-check release integrity",
     [REL, WEB, FACTS], "dynamic_plan"),
    ("Find the OWASP Top-10 2026 update and map it to our Sentinel SSRF guard",
     [WEB, SYS, STORE], "dynamic_plan"),
    # --- Incident / error analysis ---
    ("Summarize recent error logs and flag any security-relevant failures",
     [ERR, SEM, RECALL], "dynamic_plan"),
    ("Trace a failed security scan through the experience store and propose a hardening plan",
     [RECALL, FACTS, ROUTE], "dynamic_plan"),
    ("Detect IP churn anomalies for admin sessions using runtime metadata",
     [RT, ERR, HEALTH], "dynamic_plan"),
    # --- CI / release governance ---
    ("Verify the CI gate passed for the latest security change before release",
     [CI, CIE, REL], "dynamic_plan"),
    ("Run a release-integrity check and confirm schema parity with the public mirror",
     [REL, PARITY, SYS], "dynamic_plan"),
    ("Audit provider health and dependency health before a security rollout",
     [PROV, DEP, HEALTH], "dynamic_plan"),
    # --- Memory / knowledge grounding ---
    ("Recall past security incidents and learned facts to brief the officer",
     [RECALL, FACTS, SEM], "dynamic_plan"),
    ("Ingest this CVE advisory into the RAG store so future plans can cite it",
     [INGEST, STORE, FACTS], "dynamic_plan"),
    # --- MCP / tool-surface hygiene ---
    ("Discover registered MCP servers and confirm none expose a secret-leaking tool",
     [MCP_D, MCP_L, SECRET], "dynamic_plan"),
    ("Inventory all tool capabilities and flag any that bypass the access policy",
     [SYS, SECRET, PARITY], "dynamic_plan"),
    # --- Plan / execute / verify / experience loop (officer operating itself) ---
    ("Plan a read-only security audit, execute the first step, then verify the outcome",
     [ROUTE, EXEC, VERIFY], "dynamic_plan"),
    ("Record a successful hardening experience so the brain learns the strategy",
     [EXP, RECALL, FACTS], "dynamic_plan"),
    # --- Requirement fulfillment via internet research ("both" mode) ---
    ("User wants our API to resist IDOR: research IDOR defenses and produce a checklist",
     [WEB, STORE, SYS], "dynamic_plan"),
    ("Customer asks if we block cloud metadata endpoints: collect evidence and confirm",
     [OPEN, WEB, SYS], "dynamic_plan"),
    ("Stakeholder needs proof our JWT secret is >=64 bytes: gather the policy and report",
     [SECRET, SYS, RECALL], "dynamic_plan"),
    ("Find the current best practice for rate-limiting auth endpoints and adopt it",
     [WEB, SW, STORE], "dynamic_plan"),
    ("We need to know if our web fetch allowlist is sufficient: review and extend it",
     [SYS, OPEN, WEBAI], "dynamic_plan"),
]


def build(out_path: Path) -> dict[str, int]:
    traces: list[dict[str, Any]] = []
    for index, (goal, steps, source_kind) in enumerate(SCENARIOS):
        trace = {
            "trace_id": f"sec:{index:03d}",
            "goal": goal,
            "strategy": {"key": f"sec:{source_kind}:{index:03d}", "steps": steps},
            "outcome": "success",
            "consent_to_learn": True,
            "verified": False,
            "source_kind": source_kind,
            "provenance": f"security_officer_lane:{index:03d}",
            "verification": {"kind": "test", "reference": f"security_officer_lane:{index:03d}"},
        }
        traces.append(trace)

    # Expand with Bangla/Banglish phrasings of the same plans to widen the corpus
    # without inventing new strategies (strategy is reused verbatim — honest).
    bangla_prefixes = [
        "নিরাপত্তা অফিসার হিসেবে: ",
        "অ্যান্টি-হ্যাকিং চেক: ",
        "সিকিউরিটি অডিট: ",
    ]
    extra = 0
    for index, (goal, steps, source_kind) in enumerate(SCENARIOS):
        for prefix in bangla_prefixes:
            extra += 1
            traces.append({
                "trace_id": f"secx:{extra:03d}",
                "goal": prefix + goal,
                "strategy": {"key": f"secx:{source_kind}:{extra:03d}", "steps": steps},
                "outcome": "success",
                "consent_to_learn": True,
                "verified": False,
                "source_kind": source_kind,
                "provenance": f"security_officer_lane_bn:{extra:03d}",
                "verification": {"kind": "test", "reference": f"security_officer_lane_bn:{extra:03d}"},
            })

    traces.sort(key=lambda t: t["trace_id"])
    out_path.write_text(
        "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in traces),
        encoding="utf-8",
    )
    by_kind: dict[str, int] = {}
    for t in traces:
        by_kind[t["source_kind"]] = by_kind.get(t["source_kind"], 0) + 1
    return {"total": len(traces), **by_kind}


def main(argv: list[str] | None = None) -> int:
    out = Path(argv[0]) if argv else (HERE / "traces_seed.jsonl")
    counts = build(out)
    print(f"security seed traces={counts['total']} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

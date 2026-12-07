# SupremeAI — Master Documentation Inventory & Index

This document provides a comprehensive, centralized index of all documentation, specification, and operational markdown (`.md`) files in the SupremeAI repository.

**Total Document Files Tracked:** `225`  
**Generated Date:** `2026-09-12`  

---

## Table of Contents & Category Summary

| Category / Section | File Count |
| :--- | :--- |
| [.agents](#.agents) | 67 |
| [.github](#.github) | 1 |
| [.tmp](#.tmp) | 9 |
| [Root Documents](#root-documents) | 7 |
| [audit-out](#audit-out) | 1 |
| [core](#core) | 5 |
| [docs (Root)](#docs-root) | 26 |
| [docs/agents](#docsagents) | 1 |
| [docs/architecture](#docsarchitecture) | 10 |
| [docs/engineering](#docsengineering) | 10 |
| [docs/operations](#docsoperations) | 5 |
| [docs/reports](#docsreports) | 1 |
| [docs/reviews](#docsreviews) | 3 |
| [docs/runbooks](#docsrunbooks) | 3 |
| [docs/specs](#docsspecs) | 16 |
| [gateway](#gateway) | 4 |
| [infrastructure](#infrastructure) | 8 |
| [outputs](#outputs) | 1 |
| [public-mirror](#public-mirror) | 22 |
| [reports](#reports) | 4 |
| [scripts](#scripts) | 1 |
| [skills](#skills) | 18 |
| [vscode](#vscode) | 2 |

---

## .agents

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 1 | [`.agents/agents/gsd-debugger.md`](../.agents/agents/gsd-debugger.md) | **System Prompt** | Diagnoses one issue with hypothesis-driven debugging on a clean context, applying the 3-strike rule. Invoke from /debug when a polluted context has stopped m... |
| 2 | [`.agents/agents/gsd-executor.md`](../.agents/agents/gsd-executor.md) | **System Prompt** | Executes exactly one GSD PLAN.md with atomic per-task commits, deviation handling, and a SUMMARY.md artifact. Invoke once per plan so every plan execution st... |
| 3 | [`.agents/agents/gsd-planner.md`](../.agents/agents/gsd-planner.md) | **System Prompt** | Decomposes one roadmap phase into atomic PLAN.md files with wave assignments and verification criteria. Invoke from /plan so plan authoring does not consume ... |
| 4 | [`.agents/agents/gsd-researcher.md`](../.agents/agents/gsd-researcher.md) | **System Prompt** | Runs discovery — codebase mapping or technical research for a phase — and writes the findings to disk. Invoke from /map, /plan, and /research-phase so explor... |
| 5 | [`.agents/agents/gsd-verifier.md`](../.agents/agents/gsd-verifier.md) | **System Prompt** | Independently validates a completed phase against its must-haves using empirical evidence from the codebase. Invoke from /verify so verification runs on a co... |
| 6 | [`.agents/prompts/MASTER_KICKOFF_PROMPT.md`](../.agents/prompts/MASTER_KICKOFF_PROMPT.md) | **SupremeAI — Universal Agent Master Directive (Timeless & Zero-Waste)** | You are the authoritative autonomous engineering agent for Supremeai-bd/supremeai. |
| 7 | [`.agents/rules/minimal-elegance.md`](../.agents/rules/minimal-elegance.md) | **SupremeAI — The Law of Minimal Elegance (সব এজেন্টের সার্বজনীন মূলমন্ত্র)** | যেকোনো আর্কিটেকচার, কোড বা প্ল্যানিংয়ের ক্ষেত্রে অপ্রয়োজনীয় জটিলতা বা টেক্সট তৈরি করা সম্পূর্ণ নিষিদ্ধ। |
| 8 | [`.agents/scratch/pr_body.md`](../.agents/scratch/pr_body.md) | **Summary** | Persists remaining in-memory stores to SQLite with user isolation, unifies authentication identity resolution across gateway endpoints, hardens admin control... |
| 9 | [`.agents/skills/browser-automation/SKILL.md`](../.agents/skills/browser-automation/SKILL.md) | **Browser Automation** | Browser automation powers web testing, scraping, and AI agent |
| 10 | [`.agents/skills/browser-automation/THIRD_PARTY_NOTICES.md`](../.agents/skills/browser-automation/THIRD_PARTY_NOTICES.md) | **THIRD_PARTY_NOTICES — browser-automation** | Provenance and license attribution for the vendored `browser-automation` |
| 11 | [`.agents/skills/build-dashboard/SKILL.md`](../.agents/skills/build-dashboard/SKILL.md) | **/build-dashboard - Build Interactive Dashboards** | Build an interactive HTML dashboard with charts, filters, and tables. Use when creating an executive overview with KPI cards, turning query results into a sh... |
| 12 | [`.agents/skills/codebase-mapper/SKILL.md`](../.agents/skills/codebase-mapper/SKILL.md) | **GSD Codebase Mapper Agent** | Analyzes existing codebases to understand structure, patterns, and technical debt |
| 13 | [`.agents/skills/concise-planning/SKILL.md`](../.agents/skills/concise-planning/SKILL.md) | **Concise Planning** | Use when a user asks for a plan for a coding task, to generate a clear, actionable, and atomic checklist. |
| 14 | [`.agents/skills/context-compressor/SKILL.md`](../.agents/skills/context-compressor/SKILL.md) | **Context Compressor Skill** | Strategies for compressing context to maximize token efficiency |
| 15 | [`.agents/skills/context-fetch/SKILL.md`](../.agents/skills/context-fetch/SKILL.md) | **Context Fetch Skill** | Search-first skill to reduce unnecessary file reads by searching before loading |
| 16 | [`.agents/skills/context-health-monitor/SKILL.md`](../.agents/skills/context-health-monitor/SKILL.md) | **Context Health Monitor** | Monitors context complexity and triggers state dumps before quality degrades |
| 17 | [`.agents/skills/css-animation-fx/SKILL.md`](../.agents/skills/css-animation-fx/SKILL.md) | **Pure CSS & Tailwind Animation FX (Zero-Login / Zero-Dependency)** | Create zero-dependency pure CSS and Tailwind micro-animations, loading states, shimmer skeletons, particle effects, holographic glows, and interactive hover ... |
| 18 | [`.agents/skills/debugger/SKILL.md`](../.agents/skills/debugger/SKILL.md) | **GSD Debugger Agent** | Systematic debugging with persistent state and fresh context advantages |
| 19 | [`.agents/skills/deployment-release-verification/SKILL.md`](../.agents/skills/deployment-release-verification/SKILL.md) | **Deployment & Release Verification Skill** | Verify production deployment provenance, commit alignment, Redis parity, and Supabase schema parity using immutable ReleaseCandidate evidence envelopes. |
| 20 | [`.agents/skills/developing-genkit-js/SKILL.md`](../.agents/skills/developing-genkit-js/SKILL.md) | **Genkit JS** | Develop AI-powered applications using Genkit in Node.js/TypeScript. Use when the user asks about Genkit, AI agents, flows, or tools in JavaScript/TypeScript,... |
| 21 | [`.agents/skills/devtools-audit/SKILL.md`](../.agents/skills/devtools-audit/SKILL.md) | **DevTools Audit** | Chrome DevTools-style audit of any frontend (SupremeAI's own or a customer's) - console errors, uncaught exceptions, network/API failures (404/5xx/CORS/slow)... |
| 22 | [`.agents/skills/diagnosing-bugs/SKILL.md`](../.agents/skills/diagnosing-bugs/SKILL.md) | **Diagnosing Bugs** | Diagnosis loop for hard bugs and performance regressions. Use when the user says "diagnose"/"debug this", or reports something broken/throwing/failing/slow. |
| 23 | [`.agents/skills/dispatching-parallel-agents/SKILL.md`](../.agents/skills/dispatching-parallel-agents/SKILL.md) | **Dispatching Parallel Agents** | Use when facing 2+ independent tasks that can be worked on without shared state or sequential dependencies |
| 24 | [`.agents/skills/ecosystem-scout/SKILL.md`](../.agents/skills/ecosystem-scout/SKILL.md) | **Ecosystem Scout** | Find and validate external tools, libraries, platform capabilities, and technical innovations that may measurably improve SupremeAI. Use whenever the loop di... |
| 25 | [`.agents/skills/empirical-validation/SKILL.md`](../.agents/skills/empirical-validation/SKILL.md) | **Empirical Validation** | Requires proof before marking work complete — no "trust me, it works |
| 26 | [`.agents/skills/environment-health/SKILL.md`](../.agents/skills/environment-health/SKILL.md) | **Environment Health Check** | Check the operational status of SupremeAI environments and external dependencies (Render, Supabase, Infisical, Cloudflare, GitHub, etc.). |
| 27 | [`.agents/skills/executor/SKILL.md`](../.agents/skills/executor/SKILL.md) | **GSD Executor Agent** | Executes GSD plans with atomic commits, deviation handling, checkpoint protocols, and state management |
| 28 | [`.agents/skills/fastapi-pro/SKILL.md`](../.agents/skills/fastapi-pro/SKILL.md) | **Use this skill when** | Build high-performance async APIs with FastAPI, SQLAlchemy 2.0, and Pydantic V2. Master microservices, WebSockets, and modern Python async patterns. |
| 29 | [`.agents/skills/github-actions-debugger/SKILL.md`](../.agents/skills/github-actions-debugger/SKILL.md) | **GitHub Actions Pipeline Debugger** | Specialized skill for diagnosing, analyzing, and fixing failing GitHub Actions workflows by parsing run logs and pipeline definitions. |
| 30 | [`.agents/skills/human-eye/SKILL.md`](../.agents/skills/human-eye/SKILL.md) | **Human Eye — User Experience Guard** | Audit SupremeAI user journeys for usability, accessibility, responsive behavior, visual quality, and user-visible performance. Use whenever the continuous lo... |
| 31 | [`.agents/skills/hybrid-search-implementation/SKILL.md`](../.agents/skills/hybrid-search-implementation/SKILL.md) | **Hybrid Search Implementation** | Combine vector and keyword search for improved retrieval. Use when implementing RAG systems, building search engines, or when neither approach alone provides... |
| 32 | [`.agents/skills/impeccable-taste-ui/SKILL.md`](../.agents/skills/impeccable-taste-ui/SKILL.md) | **💎 Impeccable Taste — Modern Web Design Guidelines** | Impeccable taste web design guidelines and aesthetic standards for crafting awe-inspiring, high-polish modern websites and web applications. Focuses on typog... |
| 33 | [`.agents/skills/incident-analysis/SKILL.md`](../.agents/skills/incident-analysis/SKILL.md) | **Incident Analysis** | Combined skill for incident analysis reports with specs and Mermaid diagrams. Use for incident reports, topology docs, and ADRs. |
| 34 | [`.agents/skills/markdown-mermaid-writing/SKILL.md`](../.agents/skills/markdown-mermaid-writing/SKILL.md) | **Markdown and Mermaid Writing** | Writes scientific Markdown documentation and Mermaid diagrams for workflows, relationships, timelines, and schemas. Provides syntax references, document temp... |
| 35 | [`.agents/skills/markdown-mermaid-writing/templates/decision_record.md`](../.agents/skills/markdown-mermaid-writing/templates/decision_record.md) | **Decision Record (ADR/RFC) Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 36 | [`.agents/skills/markdown-mermaid-writing/templates/how_to_guide.md`](../.agents/skills/markdown-mermaid-writing/templates/how_to_guide.md) | **How-To / Tutorial Guide Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 37 | [`.agents/skills/markdown-mermaid-writing/templates/issue.md`](../.agents/skills/markdown-mermaid-writing/templates/issue.md) | **Issue Documentation Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 38 | [`.agents/skills/markdown-mermaid-writing/templates/kanban.md`](../.agents/skills/markdown-mermaid-writing/templates/kanban.md) | **Kanban Board Documentation Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 39 | [`.agents/skills/markdown-mermaid-writing/templates/presentation.md`](../.agents/skills/markdown-mermaid-writing/templates/presentation.md) | **Presentation / Briefing Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 40 | [`.agents/skills/markdown-mermaid-writing/templates/project_documentation.md`](../.agents/skills/markdown-mermaid-writing/templates/project_documentation.md) | **Project Documentation Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 41 | [`.agents/skills/markdown-mermaid-writing/templates/pull_request.md`](../.agents/skills/markdown-mermaid-writing/templates/pull_request.md) | **Pull Request Documentation Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 42 | [`.agents/skills/markdown-mermaid-writing/templates/research_paper.md`](../.agents/skills/markdown-mermaid-writing/templates/research_paper.md) | **Research Paper / Technical Analysis Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 43 | [`.agents/skills/markdown-mermaid-writing/templates/status_report.md`](../.agents/skills/markdown-mermaid-writing/templates/status_report.md) | **Status Report / Executive Briefing Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 44 | [`.agents/skills/mcp-tool-developer/SKILL.md`](../.agents/skills/mcp-tool-developer/SKILL.md) | **MCP Tool Developer** | Build Model Context Protocol (MCP) servers and tools from scratch. Full-stack MCP development with TypeScript/Python, testing, deployment, and registry publi... |
| 45 | [`.agents/skills/mcp-tool-developer/THIRD_PARTY_NOTICES.md`](../.agents/skills/mcp-tool-developer/THIRD_PARTY_NOTICES.md) | **THIRD_PARTY_NOTICES — mcp-tool-developer** | Provenance and license attribution for the vendored `mcp-tool-developer` |
| 46 | [`.agents/skills/memory-management/SKILL.md`](../.agents/skills/memory-management/SKILL.md) | **Memory Management** | Two-tier memory system that makes Claude a true workplace collaborator. Decodes shorthand, acronyms, nicknames, and internal language so Claude understands r... |
| 47 | [`.agents/skills/memory-recall/SKILL.md`](../.agents/skills/memory-recall/SKILL.md) | **Project Collection** | Search and recall relevant memories from past sessions via memsearch. Use when the user's question could benefit from historical context, past decisions, deb... |
| 48 | [`.agents/skills/modern-ui-ux-design/SKILL.md`](../.agents/skills/modern-ui-ux-design/SKILL.md) | **Modern UI/UX Design & Component Crafting Skill** | Design and implement high-aesthetic, production-grade Web and Desktop UIs using Tailwind CSS, React 19, Lucide icons, glassmorphism, fluid typography, dark/l... |
| 49 | [`.agents/skills/performance-optimization/SKILL.md`](../.agents/skills/performance-optimization/SKILL.md) | **Performance Optimization** | Optimizes application performance across frontend, backend, queries, and databases. Use when performance requirements exist, when you suspect performance reg... |
| 50 | [`.agents/skills/plan-checker/SKILL.md`](../.agents/skills/plan-checker/SKILL.md) | **GSD Plan Checker Agent** | Validates plans before execution to catch issues early |
| 51 | [`.agents/skills/planner/SKILL.md`](../.agents/skills/planner/SKILL.md) | **GSD Planner Agent** | Creates executable phase plans with task breakdown, dependency analysis, and goal-backward verification |
| 52 | [`.agents/skills/platform-guardian/SKILL.md`](../.agents/skills/platform-guardian/SKILL.md) | **Platform Guardian — Integration and Reliability Auditor** | Audit SupremeAI's verified third-party platform integrations for health, latency, quota, configuration drift, and operational risk. Use whenever the continuo... |
| 53 | [`.agents/skills/playwright-browser-control/SKILL.md`](../.agents/skills/playwright-browser-control/SKILL.md) | **Playwright Browser Control & Visual Audit Guide** | Autonomous browser automation, visual testing, responsive screenshots, and end-to-end web inspection using Playwright MCP without cloud dependencies or login... |
| 54 | [`.agents/skills/refactor/SKILL.md`](../.agents/skills/refactor/SKILL.md) | **Refactor** | Surgical code refactoring to improve maintainability without changing behavior. Covers extracting functions, renaming variables, breaking down god functions,... |
| 55 | [`.agents/skills/rules-breaker/SKILL.md`](../.agents/skills/rules-breaker/SKILL.md) | **Rules Breaker — Security and Resilience Auditor** | Perform authorized, non-destructive security, technical-debt, and logic-gap reviews of explicitly scoped SupremeAI systems. Use whenever the continuous loop ... |
| 56 | [`.agents/skills/scrapling/README.md`](../.agents/skills/scrapling/README.md) | **Claude Code Skill: Scrapling** | [English](#english) \| [中文](#中文) |
| 57 | [`.agents/skills/scrapling/SKILL.md`](../.agents/skills/scrapling/SKILL.md) | **Scrapling 网页抓取 Skill** | Web scraping and data extraction with Scrapling. Automatically select best Fetcher based on target website features and bypass anti-bot protections. |
| 58 | [`.agents/skills/skill-curator/SKILL.md`](../.agents/skills/skill-curator/SKILL.md) | **Skill Curator — SupremeAI Skill Discovery & Synthesis** | Discover, deduplicate, and synthesize reusable AI/technical skills, prompts, configs, and templates from external sources (GitHub awesome lists, PromptBase, ... |
| 59 | [`.agents/skills/spec-driven-development/SKILL.md`](../.agents/skills/spec-driven-development/SKILL.md) | **Spec-Driven Development** | Creates specs before coding. Use when starting a new project, feature, or significant change and no specification exists yet. Use when drafting a PRD or requ... |
| 60 | [`.agents/skills/subagent-delegation/SKILL.md`](../.agents/skills/subagent-delegation/SKILL.md) | **Subagent Delegation Protocol** | Canonical protocol for delegating GSD work to native Antigravity subagents — when to delegate, how to invoke, workspace isolation modes, and the inline fallb... |
| 61 | [`.agents/skills/supremeai-skill-author/SKILL.md`](../.agents/skills/supremeai-skill-author/SKILL.md) | **SupremeAI Skill Author** | Help users design and package reusable skills for SupremeAI. Use when a user wants to create, refine, validate, or prepare a skill for SupremeAI, including i... |
| 62 | [`.agents/skills/telegram-playbooks/SKILL.md`](../.agents/skills/telegram-playbooks/SKILL.md) | **Telegram Playbooks (Manus for Telegram)** | Use when the user asks what Manus can do with Telegram or needs workflows for chat summaries and drafts, structured extraction, history exports, channel publ... |
| 63 | [`.agents/skills/token-budget/SKILL.md`](../.agents/skills/token-budget/SKILL.md) | **Token Budget Skill** | Manages token budget estimation and tracking to prevent context overflow |
| 64 | [`.agents/skills/verifier/SKILL.md`](../.agents/skills/verifier/SKILL.md) | **GSD Verifier Agent** | Validates implemented work against spec requirements with empirical evidence |
| 65 | [`.agents/skills/web-design-reviewer/SKILL.md`](../.agents/skills/web-design-reviewer/SKILL.md) | **Web Design Reviewer** | This skill enables visual inspection of websites running locally or remotely to identify and fix design issues. Triggers on requests like "review website des... |
| 66 | [`.agents/skills/whatsapp-playbooks/SKILL.md`](../.agents/skills/whatsapp-playbooks/SKILL.md) | **WhatsApp Playbooks (Manus for WhatsApp)** | Use when the user asks what Manus can do with WhatsApp or needs help summarizing and organizing chats, drafting replies, exporting history, creating Status o... |
| 67 | [`.agents/skills/zero-auth-ui-engine/SKILL.md`](../.agents/skills/zero-auth-ui-engine/SKILL.md) | **Zero-Auth Local UI Engine** | Design, prototype, and build production UI components locally without any external accounts, login, or cloud API keys. Covers shadcn/ui patterns, Tailwind CS... |

## .github

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 68 | [`.github/PULL_REQUEST_TEMPLATE.md`](../.github/PULL_REQUEST_TEMPLATE.md) | **Summary · ## Linked Issue (Refs #N) · ## Rollback Path** | <!-- #2912: Fixed Universal PR Template v2 — সব agent ও মানুষের জন্য একই চুক্তি। |

## .tmp

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 69 | [`.tmp/dynamic_system_audit.md`](../.tmp/dynamic_system_audit.md) | **SupremeAI — True Dynamic System Audit & Architecture Blueprint** | System documentation and operational guidance file. |
| 70 | [`.tmp/head_index.md`](../.tmp/head_index.md) | **   s c r i p t s /      S c r i p t   I n d e x   ( A U T O - G E N E R A T E D ) ** |  >   * * A U T O - G E N E R A T E D   b y   ` s c r i p t s / o p s / g e n e r a t e _ s c r i p t _ i n d e x . p y `      D O   N O T   E D I T   B Y   ... |
| 71 | [`.tmp/issue_body.md`](../.tmp/issue_body.md) | **Mission & Problem Statement** | A root-cause audit of the whole repository (`reports/FULL_AUDIT_REPORT_2026-11-17.md`) found that the codebase contained a class of **silent failures**: code... |
| 72 | [`.tmp/issue_body_p2.md`](../.tmp/issue_body_p2.md) | **Mission & Problem Statement** | Tier-1 hygiene from the repository audit (`#650`): three independent guards were red for reasons that had nothing to do with application logic, and each one ... |
| 73 | [`.tmp/issue_idx.md`](../.tmp/issue_idx.md) | **Mission & Problem Statement** | Two suites were red on a stale head: |
| 74 | [`.tmp/pr_body.md`](../.tmp/pr_body.md) | **Summary** | এই PR-এ ২টি স্বতন্ত্র **intelligence-reliability** ফিক্স — সিস্টেমের "যাচাইকৃত উত্তর" ও "রাউটিং" আসলে সত্য হোক, ভান নয়। |
| 75 | [`.tmp/pr_body_idx.md`](../.tmp/pr_body_idx.md) | **Summary** | That left two suites red on a stale head: the #1630 freshness gate (`--check` exits 1) and the #1812 coverage pin. A stale index is a discovery failure — the... |
| 76 | [`.tmp/pr_body_p2.md`](../.tmp/pr_body_p2.md) | **Summary** | Tier-1 hygiene from the audit in #650. Three independent guards were red for reasons unrelated to application logic, and each had a root cause that a symptom... |
| 77 | [`.tmp/training_issue_body.md`](../.tmp/training_issue_body.md) | **SupremeAI training seed — decision quality (2026-11-29)** | Training records teaching better decision-making, execution, and user response. |

## Root Documents

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 78 | [`AGENTS.md`](../AGENTS.md) | **SupremeAI — AGENTS.md (Universal Operating Constitution & Agent Bootstrap — Unified v3.1)** | <!-- GENERATED FILE — DO NOT EDIT BY HAND --> |
| 79 | [`CHANGELOG.md`](../CHANGELOG.md) | **Changelog** | All notable changes to this project will be documented in this file. |
| 80 | [`CONTRIBUTING.md`](../CONTRIBUTING.md) | **Contributing to SupremeAI Open** | Welcome, contributor — human or autonomous agent. This repository is the **public |
| 81 | [`ECOSYSTEM_MAP.md`](../ECOSYSTEM_MAP.md) | **🗺️ SupremeAI Federation Ecosystem Map** | If you are an AI agent (ChatGPT, Claude, Mistral, Cursor, or an open-source contributor), **this repository is your starting point and operational workspace**. |
| 82 | [`README.md`](../README.md) | **SupremeAI — Single Door Monorepo SSOT** | This repository (`Supremeai-bd/supremeai`) is the **Single Door Monorepo SSOT** for Core, Gateway, Browser relay, and the MCP Control Plane. The former `stud... |
| 83 | [`SECURITY.md`](../SECURITY.md) | **Security Policy** | আমরা সিকিউরিটিকে সর্বোচ্চ গুরুত্ব দিই। কোনো নিরাপত্তা ত্রুটি বা ভালনারেবিলিটি শনাক্ত হলে অনুগ্রহ করে পাবলিক GitHub Issue না খুলে সরাসরি আমাদের সিকিউরিটি টিমক... |
| 84 | [`_tracker_freshness_remote.md`](../_tracker_freshness_remote.md) | **SupremeAI Public — `supremeai-public` (ফ্রন্টএন্ড) কাজ তালিকা** | 1. `src/server/authRouter.ts` তৈরি (প্যাটার্ন: `controlPlaneRouter.ts`) |

## audit-out

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 85 | [`audit-out/report.md`](../audit-out/report.md) | **Frontend Audit Report: SupremeAI Studio Frontend** | System documentation and operational guidance file. |

## core

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 86 | [`core/AGENTS.md`](../core/AGENTS.md) | **SupremeAI `core/` — Canonical Constitution Pointer** | <!-- GENERATED POINTER — DO NOT EDIT BY HAND --> |
| 87 | [`core/README.md`](../core/README.md) | **SupremeAI Core — Proprietary Decision Moat** | Deterministic task DAG planner, agent finite state machine (FSM), role arbiter, and context budget synthesizer. |
| 88 | [`core/RETRY_HANDLER_DOCS.md`](../core/RETRY_HANDLER_DOCS.md) | **রিট্রাই হ্যান্ডলার ডকুমেন্টেশন (Retry Handler Documentation)** | রিট্রাই হ্যান্ডলার হল একটি পাওয়ারফুল ডেকোরেটর যা অস্থায়ী ব্যর্থতা থেকে সুষ্ঠুভাবে রিকভার করতে সাহায্য করে। এটি এক্সপোনেনশিয়াল ব্যাকঅফ, জিটার, এবং রিট্রাই ... |
| 89 | [`core/_INDEX.md`](../core/_INDEX.md) | **backend/core/ — File Index** | System documentation and operational guidance file. |
| 90 | [`core/cache/README.md`](../core/cache/README.md) | **Cache Management** | This directory provides the core caching infrastructure for the SupremeAI project, designed to significantly optimize performance, reduce operational costs, ... |

## docs (Root)

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 91 | [`docs/AGENT_LOOP_SPEC.md`](../docs/AGENT_LOOP_SPEC.md) | **AGENT LOOP SPEC — Single Deterministic Task Envelope (task-envelope-v1)** | Before #63 the loop runner produced **4 disparate output formats** that external |
| 92 | [`docs/AGENT_OPERATING_SYSTEM.md`](../docs/AGENT_OPERATING_SYSTEM.md) | **Agent Operating System — Freedom × Safety × Self-Healing** | This document does not replace any SSOT — it maps and connects them: |
| 93 | [`docs/AUTONOMY_LOOP_CONTRACT.md`](../docs/AUTONOMY_LOOP_CONTRACT.md) | **Autonomy Loop Integration Contract** | id: autonomy-loop-contract |
| 94 | [`docs/CAPABILITY_REALITY_MATRIX.md`](../docs/CAPABILITY_REALITY_MATRIX.md) | **Capability Reality Matrix** | This document exists because three surfaces describe capabilities differently: |
| 95 | [`docs/CODEBASE_AUDIT_CHECKLIST.md`](../docs/CODEBASE_AUDIT_CHECKLIST.md) | **SupremeAI — Static Codebase Checking Checklist** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 96 | [`docs/CONSUMERS.md`](../docs/CONSUMERS.md) | **API Consumers** | This document tracks known consumers of the SupremeAI API surface. |
| 97 | [`docs/DATABASE_AUDIT_CHECKLIST.md`](../docs/DATABASE_AUDIT_CHECKLIST.md) | **SupremeAI — Database Audit Checklist** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 98 | [`docs/DEEP_AUDIT_2026-11-28.md`](../docs/DEEP_AUDIT_2026-11-28.md) | **Deep System Audit — 2026-11-28** | app.py:551-554) — সব active import path-এ। |
| 99 | [`docs/DISASTER_RECOVERY_RUNBOOK.md`](../docs/DISASTER_RECOVERY_RUNBOOK.md) | **Disaster Recovery & Supabase Point-in-Time Recovery (PITR) Runbook** | Supabase প্রোডাকশনে দুই ধরনের ব্যাকআপ মেকানিজম প্রদান করে: |
| 100 | [`docs/DOCUMENTATION_MASTER_INDEX.md`](../docs/DOCUMENTATION_MASTER_INDEX.md) | **SupremeAI — Master Documentation Inventory & Index** | This document provides a comprehensive, centralized index of all documentation, specification, and operational markdown (`.md`) files in the SupremeAI reposi... |
| 101 | [`docs/ENVIRONMENT_SECRETS_RUNBOOK.md`](../docs/ENVIRONMENT_SECRETS_RUNBOOK.md) | **SupremeAI Master Environment Variables & Secrets Runbook** | SupremeAI operates on a **Local-First, Cloud-Optional** and **Zero-Trust Federation** architecture: |
| 102 | [`docs/INDEX.md`](../docs/INDEX.md) | **SupremeAI Documentation Index & Archive SSOT** | This repository (`Supremeai-bd/supremeai`) maintains an ultra-light, active documentation footprint. Historical planning documents, legacy audits, satellite ... |
| 103 | [`docs/LOOP_ALIGNMENT.md`](../docs/LOOP_ALIGNMENT.md) | **📋 SupremeAI: Core Alignment Tracker** | System documentation and operational guidance file. |
| 104 | [`docs/MAINTAINABILITY_AUDIT_2026-11-20.md`](../docs/MAINTAINABILITY_AUDIT_2026-11-20.md) | **Maintainability Audit & Token-Efficiency Plan** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 105 | [`docs/MASTER_SIMPLIFICATION_PLAN.md`](../docs/MASTER_SIMPLIFICATION_PLAN.md) | **SupremeAI Master Simplification & Quality Plan** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 106 | [`docs/MCP_TOWER_ROLE_INTEGRATION.md`](../docs/MCP_TOWER_ROLE_INTEGRATION.md) | **MCP Tower integration contract for the four role skills** | This is an integration design, not a deployed change. At review time the SupremeAI MCP Tower exposed no skill-registration or MCP prompt-management tool in t... |
| 107 | [`docs/MULTI_AGENT_PR_PIPELINE_ARCHITECTURE.md`](../docs/MULTI_AGENT_PR_PIPELINE_ARCHITECTURE.md) | **মাল্টি-এজেন্ট অটোমেটেড PR পাইপলাইন আর্কিটেকচার ও অপারেশনাল গাইড (SupremeAI)** | যখন একাধিক AI এজেন্ট (`arena/*`, `agent/*`, `bridge/*`, `claude/*`) একই সময়ে `Supremeai-bd/supremeai` এবং `Supremeai-bd/supremeai-public` রিপোজিটরিতে সমান্তর... |
| 108 | [`docs/PIPELINE_ARCHITECTURE_AND_EXECUTION_SSOT.md`](../docs/PIPELINE_ARCHITECTURE_AND_EXECUTION_SSOT.md) | **SupremeAI Pipeline Architecture & Execution SSOT** | This document preserves the earlier architecture proposal. For the current PR, |
| 109 | [`docs/PRODUCTION_READINESS_CHECKLIST.md`](../docs/PRODUCTION_READINESS_CHECKLIST.md) | **SupremeAI — Production Readiness Checklist** | System documentation and operational guidance file. |
| 110 | [`docs/PROJECT_SIMPLIFICATION_MASTER_PLAN.md`](../docs/PROJECT_SIMPLIFICATION_MASTER_PLAN.md) | **SupremeAI — সরলীকরণের মাস্টার প্ল্যান** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 111 | [`docs/PR_TO_PRODUCTION_LIFECYCLE.md`](../docs/PR_TO_PRODUCTION_LIFECYCLE.md) | **SupremeAI Universal CI/CD, Lowest-Runtime & Production Deployment Architecture (Single Door SSOT)** | Current release policy for this monorepo. PRs run on GitHub-hosted runners; |
| 112 | [`docs/SCOUT_RADAR_INDEX.md`](../docs/SCOUT_RADAR_INDEX.md) | **Scout Radar Index — R-Number SSOT** | System documentation and operational guidance file. |
| 113 | [`docs/SECURITY.md`](../docs/SECURITY.md) | **SECURITY Policy — SupremeAI** | Every outbound URL — scraper fetches, browser automation navigation, recipe |
| 114 | [`docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md`](../docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md) | **Stateful Actions Plan — Tool-Calling, Disambiguation Gate & Universal Inbox (মাঠ-যাচাই, 2026-11-28)** | ReAct tool-calling loop ইতিমধ্যে চলে** — |
| 115 | [`docs/SUPREMEAI_UNIFIED_CHAT_PIPELINE_SSOT.md`](../docs/SUPREMEAI_UNIFIED_CHAT_PIPELINE_SSOT.md) | **SupremeAI — Unified Chat & Stealth Webhook Pipeline SSOT** | All chat, agentic reasoning, code assistance, and conversational operations across the entire SupremeAI federation (Studio Web, Kilo Code, Roo Code, Antigrav... |
| 116 | [`docs/SYSTEM_WIRING_ATLAS.md`](../docs/SYSTEM_WIRING_ATLAS.md) | **SupremeAI Master System Wiring & Impact Atlas** | ├── supremeai-studio.pages.dev / Cloudflare Pages Edge (0 MB RAM) |

## docs/agents

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 117 | [`docs/agents/BRIDGE_WAF_SIGNATURES.md`](../docs/agents/BRIDGE_WAF_SIGNATURES.md) | **Bridge WAF signatures — why some files can't be pushed by agents** | Cloudflare's managed WAF sits in front of the MCP Tower and inspects every request |

## docs/architecture

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 118 | [`docs/architecture/BROWSER_AUTOMATION_SUBSYSTEM.md`](../docs/architecture/BROWSER_AUTOMATION_SUBSYSTEM.md) | **Browser Automation** | This document explains the SupremeAI Browser Automation service, focusing on headless browser architecture, session management, stealth capabilities, cookie ... |
| 119 | [`docs/architecture/CACHE_MODULE_OWNERSHIP.md`](../docs/architecture/CACHE_MODULE_OWNERSHIP.md) | **Cache Module Ownership & Reuse-Benefit Graph (#1487)** | 1. **IntelligentCache.stats** = একমাত্র জেনারেল-ফেসাড হিসাব (exact hit/miss/TTL-eviction, semantic hit-ও এখানে; `get_stats()`/`hit_rate` পাবলিক সারফেস)। |
| 120 | [`docs/architecture/COMPONENT_ARCHITECTURE_AND_BOUNDARIES.md`](../docs/architecture/COMPONENT_ARCHITECTURE_AND_BOUNDARIES.md) | **Component Architecture & Boundaries** | This document explains SupremeAI’s component architecture and service boundaries across the Core engine, API Gateway, Browser automation, and Client applicat... |
| 121 | [`docs/architecture/DYNAMIC_SYSTEM_BLUEPRINT_V2.md`](../docs/architecture/DYNAMIC_SYSTEM_BLUEPRINT_V2.md) | **SupremeAI — Dynamic System Blueprint v2** | v1-এ ৮৫টা নতুন টেবিলের প্রস্তাব ছিল। v2 সেটাকে নামিয়ে এনেছে: |
| 122 | [`docs/architecture/FREE_TIER_SAFEGUARD_AND_PARITY_SPEC.md`](../docs/architecture/FREE_TIER_SAFEGUARD_AND_PARITY_SPEC.md) | **SupremeAI Free-Tier Safeguards & Real-Data Parity Architecture Specification** | SupremeAI-এর অপারেশনাল দর্শনের একটি প্রধান ভিত্তি হলো **Zero-Cost Sustainability** (সম্পূর্ণ বিনামূল্যে সর্বোচ্চ মানের সার্ভিস নিশ্চিত করা)। আমাদের ইকোসিস্টে... |
| 123 | [`docs/architecture/HEALTH_OWNERSHIP_1087.md`](../docs/architecture/HEALTH_OWNERSHIP_1087.md) | **HEALTH Cluster Ownership & Bounded Convergence Order (#1087)** | 1. **`is_ready()` unconditional True** — degraded-এও True (`health_monitor.py:139-144`; বিদ্যমান `test_is_ready_degraded`-ও পিন করে)। K8s readiness-অর্থ বদলা... |
| 124 | [`docs/architecture/MCP_BRIDGE_SYSTEM.md`](../docs/architecture/MCP_BRIDGE_SYSTEM.md) | **Bridge System** | This document explains the MCP bridge system that enables external agent communication with SupremeAI’s internal orchestration and work queue. It covers: |
| 125 | [`docs/architecture/MEMORY_OWNERSHIP_1093.md`](../docs/architecture/MEMORY_OWNERSHIP_1093.md) | **MEMORY Cluster Ownership & Write-Path Map (#1093)** | System documentation and operational guidance file. |
| 126 | [`docs/architecture/REST_API_ENDPOINTS_CATALOG.md`](../docs/architecture/REST_API_ENDPOINTS_CATALOG.md) | **REST API Endpoints** | This document provides comprehensive REST API documentation for the gateway endpoints exposed by the SupremeAI system. It covers authentication, rate limitin... |
| 127 | [`docs/architecture/UNIVERSAL_PIPELINE_AND_GUARDS_CATALOG.md`](../docs/architecture/UNIVERSAL_PIPELINE_AND_GUARDS_CATALOG.md) | **SupremeAI Universal CI/CD Pipeline & Guard Architecture (SSOT)** | To prevent GitHub Action runner timeouts and eliminate Render build-minute exhaustion (avoiding the 450+ minute threshold), all CI/CD checks are partitioned ... |

## docs/engineering

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 128 | [`docs/engineering/api-key-revocation-review.md`](../docs/engineering/api-key-revocation-review.md) | **API-key revocation: স্থানীয় নিরাপত্তা সংশোধন ও rollout সীমা** | Core API-key middleware আগে Redis-এ পাওয়া সক্রিয় key row-কে সর্বোচ্চ পাঁচ মিনিট authentication-এর ভিত্তি হিসেবে ব্যবহার করত। Revoke/delete/rotate-এর পরে cach... |
| 129 | [`docs/engineering/ci-warning-summaries.md`](../docs/engineering/ci-warning-summaries.md) | **CI annotation summaries** | read permissions and code from the default branch. It reports warning/failure |
| 130 | [`docs/engineering/dast-mcp-maintenance.md`](../docs/engineering/dast-mcp-maintenance.md) | **DAST স্থগিত ও MCP Tower failure handling** | System documentation and operational guidance file. |
| 131 | [`docs/engineering/landing-risk-decisions.md`](../docs/engineering/landing-risk-decisions.md) | **Landing decisions and their limits** | The trusted-base `tiny_brain_pr_guard.py` is the existing landing authority; this |
| 132 | [`docs/engineering/legacy-knowledge-safety.md`](../docs/engineering/legacy-knowledge-safety.md) | **Legacy shared-knowledge পথের fail-closed পরিবর্তন** | সম্পর্কিত পরিকল্পনা: [zero-cost-learning-plan.md](zero-cost-learning-plan.md)। |
| 133 | [`docs/engineering/nightly-hitl-review.md`](../docs/engineering/nightly-hitl-review.md) | **Nightly Actions ও HITL fail-closed পর্যালোচনা** | Gateway `frontend_compat`-এর `/api/admin/control-plane/hitl/{hid}/resolve` এখন JSON object-এ explicit `approved`/`rejected` ছাড়া কিছু গ্রহণ করে না। অজানা, পু... |
| 134 | [`docs/engineering/production-zap-passive.md`](../docs/engineering/production-zap-passive.md) | **Production ZAP: সীমিত passive পরীক্ষা** | ব্যবহারকারীর অনুমোদনে `run_dast` manual dispatch-এর একটি **branch-only** পরীক্ষামূলক job `PRODUCTION_URL`-এর একক HTTPS origin-এর `/`-এ দুটি unauthenticated G... |
| 135 | [`docs/engineering/source-discovery.md`](../docs/engineering/source-discovery.md) | **Consent-based source discovery (preview, default off)** | This is a **source discovery**, not an autonomous research or verified-answer feature. |
| 136 | [`docs/engineering/sse-safety-review.md`](../docs/engineering/sse-safety-review.md) | **Core SSE: ব্যর্থতা ও memory boundary** | এই branch-এর পরিবর্তন deploy বা security approval নয়। প্রাথমিক `GET/POST /api/v1/stream/chat`-এ `core/api/routes/stream_chat_sse.py` ব্যবহৃত হয়। একই ফাইল leg... |
| 137 | [`docs/engineering/zero-cost-learning-plan.md`](../docs/engineering/zero-cost-learning-plan.md) | **SupremeAI: নিরাপদ শেখা, মানুষ বোঝা ও শূন্য-অতিরিক্ত-খরচ পরিকল্পনা** | প্রাধান্য: (১) ব্যক্তিগত তথ্য ও নিরাপত্তা, (২) সত্যতা ও পরিমাপযোগ্য quality, (৩) ছোট ও নিয়ন্ত্রিত latency, (৪) **অতিরিক্ত নগদ খরচের লক্ষ্য $0**। খরচ অস্পষ্ট ... |

## docs/operations

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 138 | [`docs/operations/2026-11-19-provider-core-hardening.md`](../docs/operations/2026-11-19-provider-core-hardening.md) | **Provider Core Hardening — 2026-11-19** | (`.github/workflows/unified-pipeline.yml`), and the guards that keep both |
| 139 | [`docs/operations/RENDER_BANDWIDTH_ANALYSIS.md`](../docs/operations/RENDER_BANDWIDTH_ANALYSIS.md) | **Render Free Tier Quota & Bandwidth Exhaustion Analysis** | On November 18, 2026, the `supremeai-mcp-tower` service hosted on Render entered a suspended state, returning `HTTP 503: Service Unavailable` to incoming req... |
| 140 | [`docs/operations/manual-rollout-checklist.md`](../docs/operations/manual-rollout-checklist.md) | **Automated verification and owner-only setup** | Baseline: `53b8612` (`main`). A local test or a green merge check is not proof of a live rollout. The jobs below emit evidence when the audited revision actu... |
| 141 | [`docs/operations/root-release-gate.md`](../docs/operations/root-release-gate.md) | **Root release gate** | The root release gate is open only when all of the following are true: |
| 142 | [`docs/operations/zero-cost-capacity.md`](../docs/operations/zero-cost-capacity.md) | **শূন্য-খরচ সক্ষমতা: এক অ্যাকাউন্ট থেকে কতটা, আর কোথায় থামতে হয়** | "একটি Google অ্যাকাউন্ট = ১টি API key, কিন্তু web session দিয়ে আরও ~২.৫ key-এর সমান" — হিসাবটা গঠনগতভাবে ঠিক, কারণ কোটা **surface** ধরে গোনা হয়: |

## docs/reports

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 143 | [`docs/reports/RENDER_BANDWIDTH_ANALYSIS.md`](../docs/reports/RENDER_BANDWIDTH_ANALYSIS.md) | **Render Free Tier Quota & Bandwidth Exhaustion Analysis** | On November 18, 2026, the `supremeai-mcp-tower` service hosted on Render entered a suspended state, returning `HTTP 503: Service Unavailable` to incoming req... |

## docs/reviews

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 144 | [`docs/reviews/2026-11-19-provider-readiness-review.md`](../docs/reviews/2026-11-19-provider-readiness-review.md) | **SupremeAI Provider Stack — Production Readiness Review** | The project has an unusually strong *operational shell* (work-order pipeline, contract guards, deployment attestation) wrapped around a **provider core that ... |
| 145 | [`docs/reviews/2026-12-03-issue-1029-sync-endpoints-verification.md`](../docs/reviews/2026-12-03-issue-1029-sync-endpoints-verification.md) | **Verification Receipt — Issue #1029 (P0) — /api/v1/sync/stream ও /api/v1/sync/state লাইভ-ভেরিফায়েড** | ইস্যুর প্রতিকার **ক** (এই রেপোতে `/api/v1/sync/stream` (SSE) + `/api/v1/sync/state` (POST) বাস্তবায়ন) |
| 146 | [`docs/reviews/2026-12-03-issue-1189-correction-receipt.md`](../docs/reviews/2026-12-03-issue-1189-correction-receipt.md) | **Correction Receipt — Issue #1189 (P1) — #1057/#1058 সংশোধন ও ইস্যু-লাইফসাইকেল ফাঁক বন্ধ** | এই রিসিট সেই লুপটি ভাঙার প্রথম লাইভ-প্রদর্শন: **`github_comment_issue` দিয়ে পুরোনো ইস্যুতে সংশোধন পোস্ট করা গেল** — নতুন ইস্যু-ভাঙন ছাড়াই। |

## docs/runbooks

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 147 | [`docs/runbooks/rollback.md`](../docs/runbooks/rollback.md) | **Rollback Runbook (Render application rollback)** | (`gateway/Dockerfile`), `supremeai-browser` (`browser/Dockerfile`), and |
| 148 | [`docs/runbooks/tenant_dogfood_runbook.md`](../docs/runbooks/tenant_dogfood_runbook.md) | **Tenant Dogfood Runbook (#1343)** | tested invariant before the first real customer touches it. |
| 149 | [`docs/runbooks/web_surfaces.md`](../docs/runbooks/web_surfaces.md) | **Web Surfaces Operations Runbook (H4)** | Web-engine surfaces (`duck`, `gemini-web`) are **fallback-only** lanes routed through the browser relay (`browser/server.py`) and governed by `config/web_sur... |

## docs/specs

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 150 | [`docs/specs/001-dynamic-production-configuration/checklists/configuration.md`](../docs/specs/001-dynamic-production-configuration/checklists/configuration.md) | **Configuration Governance Requirements Checklist: 001-dynamic-production-configuration** | System documentation and operational guidance file. |
| 151 | [`docs/specs/001-dynamic-production-configuration/contracts/config-contract.md`](../docs/specs/001-dynamic-production-configuration/contracts/config-contract.md) | **Interface Contract — Canonical Configuration Keys** | Feature: 001-dynamic-production-configuration · Date: 2026-08-29 |
| 152 | [`docs/specs/001-dynamic-production-configuration/data-model.md`](../docs/specs/001-dynamic-production-configuration/data-model.md) | **Phase 1 — Data Model (configuration domain)** | Feature: 001-dynamic-production-configuration · Date: 2026-08-29 |
| 153 | [`docs/specs/001-dynamic-production-configuration/plan.md`](../docs/specs/001-dynamic-production-configuration/plan.md) | **Implementation Plan: Production Configuration & Dynamic Endpoint Hardening** | Make SupremeAI's production configuration deployment-agnostic by establishing one |
| 154 | [`docs/specs/001-dynamic-production-configuration/quickstart.md`](../docs/specs/001-dynamic-production-configuration/quickstart.md) | **Quickstart — Validation Drills** | Feature: 001-dynamic-production-configuration · Date: 2026-08-29 |
| 155 | [`docs/specs/001-dynamic-production-configuration/research.md`](../docs/specs/001-dynamic-production-configuration/research.md) | **Phase 0 — Research & Decisions** | Feature: 001-dynamic-production-configuration · Date: 2026-08-29 |
| 156 | [`docs/specs/001-dynamic-production-configuration/spec.md`](../docs/specs/001-dynamic-production-configuration/spec.md) | **Feature Specification: Production Configuration & Dynamic Endpoint Hardening** | Make SupremeAI production configuration deployment-agnostic. Users and admins must be able to use the correct backend without hardcoded deployment URLs in ap... |
| 157 | [`docs/specs/001-dynamic-production-configuration/tasks.md`](../docs/specs/001-dynamic-production-configuration/tasks.md) | **Tasks: 001-dynamic-production-configuration** | System documentation and operational guidance file. |
| 158 | [`docs/specs/001-dynamic-production-configuration/verification.md`](../docs/specs/001-dynamic-production-configuration/verification.md) | **Verification Evidence: 001-dynamic-production-configuration** | python scripts/ci/check_hardcoded_deployment_config.py |
| 159 | [`docs/specs/002-policy-driven-web-crawler/contracts/python-interface.md`](../docs/specs/002-policy-driven-web-crawler/contracts/python-interface.md) | **Python Interface Contracts: `backend/scout/`** | class CrawlRequest(BaseModel): |
| 160 | [`docs/specs/002-policy-driven-web-crawler/data-model.md`](../docs/specs/002-policy-driven-web-crawler/data-model.md) | **Data Model: Policy-Driven Web Crawler Upgrade** | Defines the boundary, limits, and pacing rules for all crawling within a tenant workspace. |
| 161 | [`docs/specs/002-policy-driven-web-crawler/plan.md`](../docs/specs/002-policy-driven-web-crawler/plan.md) | **Implementation Plan: Policy-Driven Web Crawler Upgrade** | Upgrade `backend/scout/` from a minimal 14-line stub and single-page fetcher into a robust, policy-driven web crawler: |
| 162 | [`docs/specs/002-policy-driven-web-crawler/quickstart.md`](../docs/specs/002-policy-driven-web-crawler/quickstart.md) | **Quickstart Validation Guide: Policy-Driven Web Crawler** | Run the dedicated test suite for the crawler components: |
| 163 | [`docs/specs/002-policy-driven-web-crawler/research.md`](../docs/specs/002-policy-driven-web-crawler/research.md) | **Research & Architecture Decisions: Policy-Driven Web Crawler Upgrade** | Store `CrawlPolicy`, `DomainRule`, and `CrawlHistory` using PostgreSQL (via the existing SQLAlchemy 2.0 async session and tenant models in `backend/database/... |
| 164 | [`docs/specs/002-policy-driven-web-crawler/spec.md`](../docs/specs/002-policy-driven-web-crawler/spec.md) | **Feature Specification: Policy-Driven Web Crawler Upgrade** | Upgrade the existing web-crawling capability (currently a minimal stub plus a single-page fetcher) into a policy-driven crawler: operator-configurable crawl ... |
| 165 | [`docs/specs/002-policy-driven-web-crawler/tasks.md`](../docs/specs/002-policy-driven-web-crawler/tasks.md) | **Tasks: Policy-Driven Web Crawler Upgrade** | System documentation and operational guidance file. |

## gateway

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 166 | [`gateway/ARCHITECTURE.md`](../gateway/ARCHITECTURE.md) | **ARCHITECTURE — Plan v1.0 বিশ্লেষণ ও v1.1 বাস্তবায়ন-স্থাপত্য** | CLIENT (Cursor/Aider/agent/GitHub-automation) |
| 167 | [`gateway/README.md`](../gateway/README.md) | **SupremeAI Gateway** | The [Gateway Dockerfile](Dockerfile) runs `gateway.service.app:app`. Use the same app for local development and chat contract tests. |
| 168 | [`gateway/SECRETS_MODEL.md`](../gateway/SECRETS_MODEL.md) | **SECRETS_MODEL — supremeai-api** | 1. **Provider credential client-কে কখনো ফেরত যায় না** — `SUPREMEAI_API_KEY` হলো gateway-র |
| 169 | [`gateway/SYSTEM_CHAT_AND_DEPLOYMENT_ARCHITECTURE.md`](../gateway/SYSTEM_CHAT_AND_DEPLOYMENT_ARCHITECTURE.md) | **SupremeAI 24/7 Guest Chat, Webshare Residential Relay & Autonomous Deployment Architecture** | পুরো সিস্টেমটি এমনভাবে আর্কিটেক্ট করা হয়েছে যাতে লোকাল পিসি বা কোনো ক্ষণস্থায়ী টানেলের ওপর কোনো নির্ভরতা না থাকে। ব্যবহারকারী যখন চ্যাটবক্সে মেসেজ পাঠান, তখ... |

## infrastructure

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 170 | [`infrastructure/cloudflare-kaggle-shadow/README.md`](../infrastructure/cloudflare-kaggle-shadow/README.md) | **SupremeAI Kaggle 24/7 Shadow Node (Cloudflare Worker)** | This Cloudflare Worker automates 24/7 rotation across up to 6 Kaggle accounts using Kaggle's REST API and acts as a permanent reverse-proxy URL for the activ... |
| 171 | [`infrastructure/hf-tiny-brain-space/README.md`](../infrastructure/hf-tiny-brain-space/README.md) | **SupremeAI Tiny Brain + Hybrid Top AI Detector** | title: SupremeAI Tiny Brain |
| 172 | [`infrastructure/mcp-control-plane/PROVIDER_NEUTRAL_CONNECTIONS.md`](../infrastructure/mcp-control-plane/PROVIDER_NEUTRAL_CONNECTIONS.md) | **Provider-neutral MCP connections** | SupremeAI exposes one provider-neutral MCP endpoint. Customers may connect any MCP-compatible AI client; the server does not assume Claude, Cursor, or a spec... |
| 173 | [`infrastructure/mcp-control-plane/docs/BRIDGE_INTAKE.md`](../infrastructure/mcp-control-plane/docs/BRIDGE_INTAKE.md) | **Event-Driven Bridge Intake (#69)** | Webhook → workflow-dispatch wake-up path that replaces high-frequency **polling** |
| 174 | [`infrastructure/mcp-control-plane/docs/FEDERATION.md`](../infrastructure/mcp-control-plane/docs/FEDERATION.md) | **MCP Federation Contract** | The control tower federates tenant-approved MCP servers without exposing their credentials to callers. |
| 175 | [`infrastructure/mcp-control-plane/docs/REDIS_QUOTA_PREEMPTIVE_ROTATION.md`](../infrastructure/mcp-control-plane/docs/REDIS_QUOTA_PREEMPTIVE_ROTATION.md) | **Redis Quota — Preemptive Rotation & Command-Burn Reduction (#646)** | monthly command ceiling. Reactive-only rotation (#26/#2613) still let the one |
| 176 | [`infrastructure/mcp-control-plane/docs/TOOL-EXPOSURE.md`](../infrastructure/mcp-control-plane/docs/TOOL-EXPOSURE.md) | **Tool Exposure Policy — Capability Registry vs Client-Visible Tool Surface** | The tower registers ~90 internal tools, and the MCP SDK's default `tools/list` |
| 177 | [`infrastructure/monitoring/prometheus/secrets/README.md`](../infrastructure/monitoring/prometheus/secrets/README.md) | **Prometheus scrape token for the admin-gated metrics endpoint** | The backend exposes Prometheus metrics at `GET /api/admin/metrics`, which is |

## outputs

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 178 | [`outputs/task_2026-11-10_repo_audit_bn/duplicate_report.md`](../outputs/task_2026-11-10_repo_audit_bn/duplicate_report.md) | **Source Duplicate Report (exact SHA-256, generated/vendor excluded)** | System documentation and operational guidance file. |

## public-mirror

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 179 | [`public-mirror/.github/pull_request_template.md`](../public-mirror/.github/pull_request_template.md) | **What changed** | <!-- One or two sentences. Link the issue if there is one. --> |
| 180 | [`public-mirror/ADMIN_DASHBOARD.md`](../public-mirror/ADMIN_DASHBOARD.md) | **SupremeAI Desktop Admin Console** | The desktop console is currently **platform-owner-only and read-only**. It displays the existing service health map and tenant usage overview. There are no c... |
| 181 | [`public-mirror/AGENTS.md`](../public-mirror/AGENTS.md) | **SupremeAI — AGENTS.md (Universal Operating Constitution & Agent Bootstrap — Unified v3.1)** | <!-- GENERATED FILE — DO NOT EDIT BY HAND --> |
| 182 | [`public-mirror/CI-REVIEW-2026-11-23-bn.md`](../public-mirror/CI-REVIEW-2026-11-23-bn.md) | **🔍 SupremeAI — দুই রেপোর GitHub Actions অডিট রিপোর্ট** | System documentation and operational guidance file. |
| 183 | [`public-mirror/CONTRIBUTING.md`](../public-mirror/CONTRIBUTING.md) | **Contributing to SupremeAI Studio** | স্বাগতম! SupremeAI ওপেন সোর্স প্রজেক্টে অবদান রাখার জন্য আপনাকে ধন্যবাদ। |
| 184 | [`public-mirror/MONOREPO_ARCHITECTURE.md`](../public-mirror/MONOREPO_ARCHITECTURE.md) | **SupremeAI Studio — Unified Single-Source Architecture (Web + Desktop + Android + VS Code)** | All four SupremeAI surfaces (**Web**, **Windows Desktop**, **Android APK**, and **VS Code Extension**) share one repository and release pipeline (`packages/c... |
| 185 | [`public-mirror/README.md`](../public-mirror/README.md) | **SupremeAI Studio** | SupremeAI Studio shares a React and TypeScript frontend across the web app, Tauri desktop app, and Tauri Android app. The local web server uses Express and V... |
| 186 | [`public-mirror/SECURITY.md`](../public-mirror/SECURITY.md) | **Security Policy** | আমরা সিকিউরিটিকে সর্বোচ্চ গুরুত্ব দিই। কোনো নিরাপত্তা ত্রুটি বা ভালনারেবিলিটি শনাক্ত হলে অনুগ্রহ করে পাবলিক GitHub Issue না খুলে সরাসরি আমাদের সিকিউরিটি টিমক... |
| 187 | [`public-mirror/TASK_LIST_SUPREMEAI_PUBLIC.md`](../public-mirror/TASK_LIST_SUPREMEAI_PUBLIC.md) | **SupremeAI Public — `supremeai-public` (ফ্রন্টএন্ড) কাজ তালিকা** | System documentation and operational guidance file. |
| 188 | [`public-mirror/docs/ADMIN-DATA-HONESTY.md`](../public-mirror/docs/ADMIN-DATA-HONESTY.md) | **Admin কনসোল — ডেটা-উৎসের সত্যতা (Audit + Fix)** | প্ল্যান ছিল "admin ভিউতে DEMO ব্যাজ বসানো"। কিন্তু অডিট করতে গিয়ে দেখা গেল |
| 189 | [`public-mirror/docs/ANDROID-RELEASE-SIGNING.md`](../public-mirror/docs/ANDROID-RELEASE-SIGNING.md) | **Android Release Signing (APK)** | keytool -genkeypair -v -keystore supremeai-release.keystore -alias supremeai \ |
| 190 | [`public-mirror/docs/CORRECTION-TOWER-AND-FREE-TIER.md`](../public-mirror/docs/CORRECTION-TOWER-AND-FREE-TIER.md) | **সংশোধনী — Tower push সক্ষমতা ও Render free-tier গণিত** | আপনি দুটি নির্দিষ্ট দাবি দিয়ে আমার দুটি সিদ্ধান্ত চ্যালেঞ্জ করেছিলেন। **দুটোই যাচাই করেছি। |
| 191 | [`public-mirror/docs/CROSS-REPO-VERIFICATION.md`](../public-mirror/docs/CROSS-REPO-VERIFICATION.md) | **Cross-Repo Contract & Schema Verification** | Automated schema and contract verification between **`Supremeai-bd/supremeai-public`** (`packages/contracts/`) and **`Supremeai-bd/supremeai`** (`api-schemas... |
| 192 | [`public-mirror/docs/DEPENDABOT-STRATEGY.md`](../public-mirror/docs/DEPENDABOT-STRATEGY.md) | **Dependabot — কীভাবে "smarter" হলো (ও কেন)** | GitHub-এর অফিসিয়াল ডকুমেন্টেশন যাচাই করে পাওয়া গেল: |
| 193 | [`public-mirror/docs/FREE-TIER-TEXTBOOK-STRATEGY.md`](../public-mirror/docs/FREE-TIER-TEXTBOOK-STRATEGY.md) | **SupremeAI — "Textbook Free-Tier Project" ব্যবস্থাপত্র** | Tower নিজেই বলছে `total: 25 services`। কিন্তু Render free tier-এর নিয়ম: |
| 194 | [`public-mirror/docs/HONO_MIGRATION.md`](../public-mirror/docs/HONO_MIGRATION.md) | **এক ব্যাকএন্ড — Hono মাইগ্রেশন (অডিট-প্ল্যান ২.১, সপ্তাহ ৩–৪)** | একই API দুই জায়গায় আলাদা করে লেখা ছিল: |
| 195 | [`public-mirror/docs/MCP-TOWER-PUSH-CAPABILITY.md`](../public-mirror/docs/MCP-TOWER-PUSH-CAPABILITY.md) | **MCP Tower দিয়ে `supremeai`→`supremeai-public` push করা যায় কি?** | ইচ্ছাকৃতভাবে। কিন্তু এটা ব্যর্থতা নয়: Tower ইতিমধ্যেই আপনার সমস্যার **অর্ধেক** |
| 196 | [`public-mirror/docs/SERVER_TS_SPLIT_PLAN.md`](../public-mirror/docs/SERVER_TS_SPLIT_PLAN.md) | **Splitting `server.ts` — group map, method and current status** | and the Android WebView bridge. Previously **11,782 lines** with **149 inline |
| 197 | [`public-mirror/docs/WIRING_AUDIT_GITDIAGRAM.md`](../public-mirror/docs/WIRING_AUDIT_GITDIAGRAM.md) | **GitDiagram wiring audit — SupremeAI Public (2026-11-21)** | GitDiagram renders `src/**` static imports. It correctly infers the static |
| 198 | [`public-mirror/docs/reviews/2026-12-03-issue-1064-correction-receipt.md`](../public-mirror/docs/reviews/2026-12-03-issue-1064-correction-receipt.md) | **Correction Receipt — Issue #1064 (P1, supremeai-public; #1189-এর মিরর) — #1057/#1058 সংশোধন ও ইস্যু-লাইফসাইকেল ফাঁক বন্ধ** | এই রিসিট সেই লুপটি ভাঙার প্রথম লাইভ-প্রদর্শন: **`github_comment_issue` দিয়ে পুরোনো ইস্যুতে সংশোধন পোস্ট করা গেল** — নতুন ইস্যু-ভাঙন ছাড়াই। |
| 199 | [`public-mirror/examples/webhook-verification/README.md`](../public-mirror/examples/webhook-verification/README.md) | **SupremeAI Webhook Verification & Inbound Stealth Ingest (`K2.1` / `K2.2`)** | Zero-dependency Python 3 reference verifier and producer demo for [`packages/contracts/webhook-ingest.schema.json`](../../packages/contracts/webhook-ingest.s... |
| 200 | [`public-mirror/packages/vscode-extension/README.md`](../public-mirror/packages/vscode-extension/README.md) | **SupremeAI VS Code Extension (`packages/vscode-extension`)** | Unified VS Code `.vsix` extension inside the `Supremeai-bd/supremeai-public` single-source repository. |

## reports

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 201 | [`reports/FULL_AUDIT_REPORT_2026-11-16.md`](../reports/FULL_AUDIT_REPORT_2026-11-16.md) | **SupremeAI — Full Project & Service Audit Report** | System documentation and operational guidance file. |
| 202 | [`reports/FULL_AUDIT_REPORT_2026-11-17.md`](../reports/FULL_AUDIT_REPORT_2026-11-17.md) | **SupremeAI — Hidden & Silent Error Audit** | System documentation and operational guidance file. |
| 203 | [`reports/security/vuln-scan-02913c08a458.md`](../reports/security/vuln-scan-02913c08a458.md) | **🔒 SupremeAI Security Scan Report** | System documentation and operational guidance file. |
| 204 | [`reports/security/vuln-scan-6d1645ef5e41.md`](../reports/security/vuln-scan-6d1645ef5e41.md) | **🔒 SupremeAI Security Scan Report** | System documentation and operational guidance file. |

## scripts

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 205 | [`scripts/ops/_INDEX.md`](../scripts/ops/_INDEX.md) | **scripts/ — Script Index (AUTO-GENERATED)** | Hand-curated sections live inside `<!-- hand:Name -->` … `<!-- /hand:Name -->` blocks |

## skills

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 206 | [`skills/agent-cadence-dispatcher/SKILL.md`](../skills/agent-cadence-dispatcher/SKILL.md) | **Agent Cadence Dispatcher** | Role-based cadence dispatcher for the SupremeAI continuous agent loop. Determines which agent roles are due to run, creates scoped full-project audit issues ... |
| 207 | [`skills/ai-knowledge-acquisition/SKILL.md`](../skills/ai-knowledge-acquisition/SKILL.md) | **AI Knowledge Acquisition, Understanding & Learning** | Collect, compare, verify and store knowledge from other AI models and agents (ChatGPT, Claude, Gemini, DeepSeek, Grok, SupremeAI agents) as structured, prove... |
| 208 | [`skills/ai-knowledge-acquisition/references/conflict-and-trust.md`](../skills/ai-knowledge-acquisition/references/conflict-and-trust.md) | **Comparing sources, resolving conflicts, assigning trust** | Three AIs repeating one unsupported claim is still one unsupported claim. |
| 209 | [`skills/ai-knowledge-acquisition/references/decision-and-human-context.md`](../skills/ai-knowledge-acquisition/references/decision-and-human-context.md) | **Decision reasoning and human context (use only when knowledge will drive an action)** | Scale effort to risk and reversibility. A routine, reversible, low-risk action needs one line of reasoning. Do not invent arguments for both sides when evide... |
| 210 | [`skills/ai-knowledge-acquisition/references/elicitation-protocol.md`](../skills/ai-knowledge-acquisition/references/elicitation-protocol.md) | **Elicitation protocol (asking other AIs)** | Question: {question} |
| 211 | [`skills/ai-knowledge-acquisition/references/storage-routing.md`](../skills/ai-knowledge-acquisition/references/storage-routing.md) | **Storage routing (verify before use)** | Never assume a tool works. Probe with a read-only call first and report the real result. A tool that is listed but returns an error is **unavailable**. |
| 212 | [`skills/autonomous-developer/SKILL.md`](../skills/autonomous-developer/SKILL.md) | **Autonomous Developer** | Implement a narrowly scoped task safely with smallest suitable change, tests, and rollback approach. |
| 213 | [`skills/ci-self-healing/SKILL.md`](../skills/ci-self-healing/SKILL.md) | **CI Failure & Self-Healing** | Diagnose failing builds and tests, search prior incidents, propose or implement a safe fix, and rerun verification. |
| 214 | [`skills/cost-resource-optimizer/SKILL.md`](../skills/cost-resource-optimizer/SKILL.md) | **Cost & Resource Optimizer** | Measure resource consumption, latency, failures, and provider cost; recommend evidence-based simplification. |
| 215 | [`skills/documentation-contract-keeper/SKILL.md`](../skills/documentation-contract-keeper/SKILL.md) | **Documentation & API Contract Keeper** | Update docs, schemas, examples, and integration contracts when implementation changes. |
| 216 | [`skills/examples/echo-greeter/SKILL.md`](../skills/examples/echo-greeter/SKILL.md) | **Echo Greeter** | Reference skill demonstrating the SKILL.md contract with a script entry point. |
| 217 | [`skills/mcp-tower-operator/SKILL.md`](../skills/mcp-tower-operator/SKILL.md) | **MCP Tower Operator** | Discover and operate approved tools and services through capability contracts. |
| 218 | [`skills/provider-pool-failover/SKILL.md`](../skills/provider-pool-failover/SKILL.md) | **Provider Pool & Failover** | Give agents a stable logical capability while infrastructure selects a healthy configured account/provider. |
| 219 | [`skills/repository-auditor/SKILL.md`](../skills/repository-auditor/SKILL.md) | **Repository Auditor & Ecosystem Scout** | Inspect repositories and connected project components, discover actionable risks and opportunities, and create evidence-backed findings. Read-only by default. |
| 220 | [`skills/security-secret-hygiene/SKILL.md`](../skills/security-secret-hygiene/SKILL.md) | **Security & Secret Hygiene** | Detect exposed credentials, unsafe configuration, overbroad permissions, and risky changes. |
| 221 | [`skills/task-planner-scope-manager/SKILL.md`](../skills/task-planner-scope-manager/SKILL.md) | **Task Planner & Scope Manager** | Break a task into small verifiable steps, select skills and tools, define acceptance criteria, and stop when scope is exceeded. |
| 222 | [`skills/universal-ai-web-bridge/SKILL.md`](../skills/universal-ai-web-bridge/SKILL.md) | **Universal AI Web Bridge** | Send prompts to an AI web interface through an authorized browser session and retrieve replies. |
| 223 | [`skills/verification-guardian/SKILL.md`](../skills/verification-guardian/SKILL.md) | **Verification & Release Guardian** | Independently verify changes before merge or release (scope, tests, regression, security, secrets, rollback). |

## vscode

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 224 | [`vscode/AGENTS.md`](../vscode/AGENTS.md) | **SupremeAI `vscode/` — Canonical Constitution Pointer** | <!-- GENERATED POINTER — DO NOT EDIT BY HAND --> |
| 225 | [`vscode/README.md`](../vscode/README.md) | **VS Code client references** | This directory holds client examples and compatibility reference material. The |


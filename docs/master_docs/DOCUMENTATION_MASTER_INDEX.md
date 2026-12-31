# SupremeAI — Master Documentation Inventory & Index

This document provides a comprehensive, centralized index of all documentation, specification, and operational markdown (`.md`) files in the SupremeAI repository.

**Total Document Files Tracked:** `278`  
**Generated Date:** `2026-09-12`  

---

## Table of Contents & Category Summary

| Category / Section | File Count |
| :--- | :--- |
| [.agents](#agents) | 66 |
| [.github](#github) | 1 |
| [Root Documents](#root-documents) | 6 |
| [apps](#apps) | 10 |
| [config](#config) | 2 |
| [docs (Root)](#docs-root) | 32 |
| [docs/agents](#docsagents) | 1 |
| [docs/architecture](#docsarchitecture) | 20 |
| [docs/archive](#docsarchive) | 4 |
| [docs/audit](#docsaudit) | 14 |
| [docs/engineering](#docsengineering) | 10 |
| [docs/features](#docsfeatures) | 1 |
| [docs/generated](#docsgenerated) | 3 |
| [docs/master_docs](#docsmaster_docs) | 1 |
| [docs/operations](#docsoperations) | 5 |
| [docs/reviews](#docsreviews) | 8 |
| [docs/runbooks](#docsrunbooks) | 8 |
| [docs/security](#docssecurity) | 1 |
| [docs/specs](#docsspecs) | 16 |
| [infra](#infra) | 10 |
| [ops](#ops) | 1 |
| [public-mirror](#public-mirror) | 39 |
| [skills](#skills) | 17 |
| [tests](#tests) | 2 |

---

## .agents

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 1 | [`.agents/agents/gsd-debugger.md`](../../.agents/agents/gsd-debugger.md) | **System Prompt** | Diagnoses one issue with hypothesis-driven debugging on a clean context, applying the 3-strike rule. Invoke from /debug when a polluted context has stopped m... |
| 2 | [`.agents/agents/gsd-executor.md`](../../.agents/agents/gsd-executor.md) | **System Prompt** | Executes exactly one GSD PLAN.md with atomic per-task commits, deviation handling, and a SUMMARY.md artifact. Invoke once per plan so every plan execution st... |
| 3 | [`.agents/agents/gsd-planner.md`](../../.agents/agents/gsd-planner.md) | **System Prompt** | Decomposes one roadmap phase into atomic PLAN.md files with wave assignments and verification criteria. Invoke from /plan so plan authoring does not consume ... |
| 4 | [`.agents/agents/gsd-researcher.md`](../../.agents/agents/gsd-researcher.md) | **System Prompt** | Runs discovery — codebase mapping or technical research for a phase — and writes the findings to disk. Invoke from /map, /plan, and /research-phase so explor... |
| 5 | [`.agents/agents/gsd-verifier.md`](../../.agents/agents/gsd-verifier.md) | **System Prompt** | Independently validates a completed phase against its must-haves using empirical evidence from the codebase. Invoke from /verify so verification runs on a co... |
| 6 | [`.agents/prompts/MASTER_KICKOFF_PROMPT.md`](../../.agents/prompts/MASTER_KICKOFF_PROMPT.md) | **SupremeAI — Universal Agent Master Directive (Timeless & Zero-Waste)** | You are the authoritative autonomous engineering agent for Supremeai-bd/supremeai. |
| 7 | [`.agents/rules/minimal-elegance.md`](../../.agents/rules/minimal-elegance.md) | **SupremeAI — The Law of Minimal Elegance (সব এজেন্টের সার্বজনীন মূলমন্ত্র)** | যেকোনো আর্কিটেকচার, কোড বা প্ল্যানিংয়ের ক্ষেত্রে অপ্রয়োজনীয় জটিলতা বা টেক্সট তৈরি করা সম্পূর্ণ নিষিদ্ধ। |
| 8 | [`.agents/skills/browser-automation/SKILL.md`](../../.agents/skills/browser-automation/SKILL.md) | **Browser Automation** | Browser automation powers web testing, scraping, and AI agent |
| 9 | [`.agents/skills/browser-automation/THIRD_PARTY_NOTICES.md`](../../.agents/skills/browser-automation/THIRD_PARTY_NOTICES.md) | **THIRD_PARTY_NOTICES — browser-automation** | Provenance and license attribution for the vendored `browser-automation` |
| 10 | [`.agents/skills/build-dashboard/SKILL.md`](../../.agents/skills/build-dashboard/SKILL.md) | **/build-dashboard - Build Interactive Dashboards** | Build an interactive HTML dashboard with charts, filters, and tables. Use when creating an executive overview with KPI cards, turning query results into a sh... |
| 11 | [`.agents/skills/codebase-mapper/SKILL.md`](../../.agents/skills/codebase-mapper/SKILL.md) | **GSD Codebase Mapper Agent** | Analyzes existing codebases to understand structure, patterns, and technical debt |
| 12 | [`.agents/skills/concise-planning/SKILL.md`](../../.agents/skills/concise-planning/SKILL.md) | **Concise Planning** | Use when a user asks for a plan for a coding task, to generate a clear, actionable, and atomic checklist. |
| 13 | [`.agents/skills/context-compressor/SKILL.md`](../../.agents/skills/context-compressor/SKILL.md) | **Context Compressor Skill** | Strategies for compressing context to maximize token efficiency |
| 14 | [`.agents/skills/context-fetch/SKILL.md`](../../.agents/skills/context-fetch/SKILL.md) | **Context Fetch Skill** | Search-first skill to reduce unnecessary file reads by searching before loading |
| 15 | [`.agents/skills/context-health-monitor/SKILL.md`](../../.agents/skills/context-health-monitor/SKILL.md) | **Context Health Monitor** | Monitors context complexity and triggers state dumps before quality degrades |
| 16 | [`.agents/skills/css-animation-fx/SKILL.md`](../../.agents/skills/css-animation-fx/SKILL.md) | **Pure CSS & Tailwind Animation FX (Zero-Login / Zero-Dependency)** | Create zero-dependency pure CSS and Tailwind micro-animations, loading states, shimmer skeletons, particle effects, holographic glows, and interactive hover ... |
| 17 | [`.agents/skills/debugger/SKILL.md`](../../.agents/skills/debugger/SKILL.md) | **GSD Debugger Agent** | Systematic debugging with persistent state and fresh context advantages |
| 18 | [`.agents/skills/deployment-release-verification/SKILL.md`](../../.agents/skills/deployment-release-verification/SKILL.md) | **Deployment & Release Verification Skill** | Verify production deployment provenance, commit alignment, Redis parity, and Supabase schema parity using immutable ReleaseCandidate evidence envelopes. |
| 19 | [`.agents/skills/developing-genkit-js/SKILL.md`](../../.agents/skills/developing-genkit-js/SKILL.md) | **Genkit JS** | Develop AI-powered applications using Genkit in Node.js/TypeScript. Use when the user asks about Genkit, AI agents, flows, or tools in JavaScript/TypeScript,... |
| 20 | [`.agents/skills/devtools-audit/SKILL.md`](../../.agents/skills/devtools-audit/SKILL.md) | **DevTools Audit** | Chrome DevTools-style audit of any frontend (SupremeAI's own or a customer's) - console errors, uncaught exceptions, network/API failures (404/5xx/CORS/slow)... |
| 21 | [`.agents/skills/diagnosing-bugs/SKILL.md`](../../.agents/skills/diagnosing-bugs/SKILL.md) | **Diagnosing Bugs** | Diagnosis loop for hard bugs and performance regressions. Use when the user says "diagnose"/"debug this", or reports something broken/throwing/failing/slow. |
| 22 | [`.agents/skills/dispatching-parallel-agents/SKILL.md`](../../.agents/skills/dispatching-parallel-agents/SKILL.md) | **Dispatching Parallel Agents** | Use when facing 2+ independent tasks that can be worked on without shared state or sequential dependencies |
| 23 | [`.agents/skills/ecosystem-scout/SKILL.md`](../../.agents/skills/ecosystem-scout/SKILL.md) | **Ecosystem Scout** | Find and validate external tools, libraries, platform capabilities, and technical innovations that may measurably improve SupremeAI. Use whenever the loop di... |
| 24 | [`.agents/skills/empirical-validation/SKILL.md`](../../.agents/skills/empirical-validation/SKILL.md) | **Empirical Validation** | Requires proof before marking work complete — no "trust me, it works |
| 25 | [`.agents/skills/environment-health/SKILL.md`](../../.agents/skills/environment-health/SKILL.md) | **Environment Health Check** | Check the operational status of SupremeAI environments and external dependencies (Render, Supabase, Infisical, Cloudflare, GitHub, etc.). |
| 26 | [`.agents/skills/executor/SKILL.md`](../../.agents/skills/executor/SKILL.md) | **GSD Executor Agent** | Executes GSD plans with atomic commits, deviation handling, checkpoint protocols, and state management |
| 27 | [`.agents/skills/fastapi-pro/SKILL.md`](../../.agents/skills/fastapi-pro/SKILL.md) | **Use this skill when** | Build high-performance async APIs with FastAPI, SQLAlchemy 2.0, and Pydantic V2. Master microservices, WebSockets, and modern Python async patterns. |
| 28 | [`.agents/skills/github-actions-debugger/SKILL.md`](../../.agents/skills/github-actions-debugger/SKILL.md) | **GitHub Actions Pipeline Debugger** | Specialized skill for diagnosing, analyzing, and fixing failing GitHub Actions workflows by parsing run logs and pipeline definitions. |
| 29 | [`.agents/skills/human-eye/SKILL.md`](../../.agents/skills/human-eye/SKILL.md) | **Human Eye — User Experience Guard** | Audit SupremeAI user journeys for usability, accessibility, responsive behavior, visual quality, and user-visible performance. Use whenever the continuous lo... |
| 30 | [`.agents/skills/hybrid-search-implementation/SKILL.md`](../../.agents/skills/hybrid-search-implementation/SKILL.md) | **Hybrid Search Implementation** | Combine vector and keyword search for improved retrieval. Use when implementing RAG systems, building search engines, or when neither approach alone provides... |
| 31 | [`.agents/skills/impeccable-taste-ui/SKILL.md`](../../.agents/skills/impeccable-taste-ui/SKILL.md) | **💎 Impeccable Taste — Modern Web Design Guidelines** | Impeccable taste web design guidelines and aesthetic standards for crafting awe-inspiring, high-polish modern websites and web applications. Focuses on typog... |
| 32 | [`.agents/skills/incident-analysis/SKILL.md`](../../.agents/skills/incident-analysis/SKILL.md) | **Incident Analysis** | Combined skill for incident analysis reports with specs and Mermaid diagrams. Use for incident reports, topology docs, and ADRs. |
| 33 | [`.agents/skills/markdown-mermaid-writing/SKILL.md`](../../.agents/skills/markdown-mermaid-writing/SKILL.md) | **Markdown and Mermaid Writing** | Writes scientific Markdown documentation and Mermaid diagrams for workflows, relationships, timelines, and schemas. Provides syntax references, document temp... |
| 34 | [`.agents/skills/markdown-mermaid-writing/templates/decision_record.md`](../../.agents/skills/markdown-mermaid-writing/templates/decision_record.md) | **Decision Record (ADR/RFC) Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 35 | [`.agents/skills/markdown-mermaid-writing/templates/how_to_guide.md`](../../.agents/skills/markdown-mermaid-writing/templates/how_to_guide.md) | **How-To / Tutorial Guide Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 36 | [`.agents/skills/markdown-mermaid-writing/templates/issue.md`](../../.agents/skills/markdown-mermaid-writing/templates/issue.md) | **Issue Documentation Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 37 | [`.agents/skills/markdown-mermaid-writing/templates/kanban.md`](../../.agents/skills/markdown-mermaid-writing/templates/kanban.md) | **Kanban Board Documentation Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 38 | [`.agents/skills/markdown-mermaid-writing/templates/presentation.md`](../../.agents/skills/markdown-mermaid-writing/templates/presentation.md) | **Presentation / Briefing Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 39 | [`.agents/skills/markdown-mermaid-writing/templates/project_documentation.md`](../../.agents/skills/markdown-mermaid-writing/templates/project_documentation.md) | **Project Documentation Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 40 | [`.agents/skills/markdown-mermaid-writing/templates/pull_request.md`](../../.agents/skills/markdown-mermaid-writing/templates/pull_request.md) | **Pull Request Documentation Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 41 | [`.agents/skills/markdown-mermaid-writing/templates/research_paper.md`](../../.agents/skills/markdown-mermaid-writing/templates/research_paper.md) | **Research Paper / Technical Analysis Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 42 | [`.agents/skills/markdown-mermaid-writing/templates/status_report.md`](../../.agents/skills/markdown-mermaid-writing/templates/status_report.md) | **Status Report / Executive Briefing Template** | <!-- Source: https://github.com/SuperiorByteWorks-LLC/agent-project \| License: Apache-2.0 \| Author: Clayton Young / Superior Byte Works, LLC (Boreal Bytes) --> |
| 43 | [`.agents/skills/mcp-tool-developer/SKILL.md`](../../.agents/skills/mcp-tool-developer/SKILL.md) | **MCP Tool Developer** | Build Model Context Protocol (MCP) servers and tools from scratch. Full-stack MCP development with TypeScript/Python, testing, deployment, and registry publi... |
| 44 | [`.agents/skills/mcp-tool-developer/THIRD_PARTY_NOTICES.md`](../../.agents/skills/mcp-tool-developer/THIRD_PARTY_NOTICES.md) | **THIRD_PARTY_NOTICES — mcp-tool-developer** | Provenance and license attribution for the vendored `mcp-tool-developer` |
| 45 | [`.agents/skills/memory-management/SKILL.md`](../../.agents/skills/memory-management/SKILL.md) | **Memory Management** | Two-tier memory system that makes Claude a true workplace collaborator. Decodes shorthand, acronyms, nicknames, and internal language so Claude understands r... |
| 46 | [`.agents/skills/memory-recall/SKILL.md`](../../.agents/skills/memory-recall/SKILL.md) | **Project Collection** | Search and recall relevant memories from past sessions via memsearch. Use when the user's question could benefit from historical context, past decisions, deb... |
| 47 | [`.agents/skills/modern-ui-ux-design/SKILL.md`](../../.agents/skills/modern-ui-ux-design/SKILL.md) | **Modern UI/UX Design & Component Crafting Skill** | Design and implement high-aesthetic, production-grade Web and Desktop UIs using Tailwind CSS, React 19, Lucide icons, glassmorphism, fluid typography, dark/l... |
| 48 | [`.agents/skills/performance-optimization/SKILL.md`](../../.agents/skills/performance-optimization/SKILL.md) | **Performance Optimization** | Optimizes application performance across frontend, backend, queries, and databases. Use when performance requirements exist, when you suspect performance reg... |
| 49 | [`.agents/skills/plan-checker/SKILL.md`](../../.agents/skills/plan-checker/SKILL.md) | **GSD Plan Checker Agent** | Validates plans before execution to catch issues early |
| 50 | [`.agents/skills/planner/SKILL.md`](../../.agents/skills/planner/SKILL.md) | **GSD Planner Agent** | Creates executable phase plans with task breakdown, dependency analysis, and goal-backward verification |
| 51 | [`.agents/skills/platform-guardian/SKILL.md`](../../.agents/skills/platform-guardian/SKILL.md) | **Platform Guardian — Integration and Reliability Auditor** | Audit SupremeAI's verified third-party platform integrations for health, latency, quota, configuration drift, and operational risk. Use whenever the continuo... |
| 52 | [`.agents/skills/playwright-browser-control/SKILL.md`](../../.agents/skills/playwright-browser-control/SKILL.md) | **Playwright Browser Control & Visual Audit Guide** | Autonomous browser automation, visual testing, responsive screenshots, and end-to-end web inspection using Playwright MCP without cloud dependencies or login... |
| 53 | [`.agents/skills/refactor/SKILL.md`](../../.agents/skills/refactor/SKILL.md) | **Refactor** | Surgical code refactoring to improve maintainability without changing behavior. Covers extracting functions, renaming variables, breaking down god functions,... |
| 54 | [`.agents/skills/rules-breaker/SKILL.md`](../../.agents/skills/rules-breaker/SKILL.md) | **Rules Breaker — Security and Resilience Auditor** | Perform authorized, non-destructive security, technical-debt, and logic-gap reviews of explicitly scoped SupremeAI systems. Use whenever the continuous loop ... |
| 55 | [`.agents/skills/scrapling/README.md`](../../.agents/skills/scrapling/README.md) | **Claude Code Skill: Scrapling** | English \| 中文 |
| 56 | [`.agents/skills/scrapling/SKILL.md`](../../.agents/skills/scrapling/SKILL.md) | **Scrapling 网页抓取 Skill** | Web scraping and data extraction with Scrapling. Automatically select best Fetcher based on target website features and bypass anti-bot protections. |
| 57 | [`.agents/skills/skill-curator/SKILL.md`](../../.agents/skills/skill-curator/SKILL.md) | **Skill Curator — SupremeAI Skill Discovery & Synthesis** | Discover, deduplicate, and synthesize reusable AI/technical skills, prompts, configs, and templates from external sources (GitHub awesome lists, PromptBase, ... |
| 58 | [`.agents/skills/spec-driven-development/SKILL.md`](../../.agents/skills/spec-driven-development/SKILL.md) | **Spec-Driven Development** | Creates specs before coding. Use when starting a new project, feature, or significant change and no specification exists yet. Use when drafting a PRD or requ... |
| 59 | [`.agents/skills/subagent-delegation/SKILL.md`](../../.agents/skills/subagent-delegation/SKILL.md) | **Subagent Delegation Protocol** | Canonical protocol for delegating GSD work to native Antigravity subagents — when to delegate, how to invoke, workspace isolation modes, and the inline fallb... |
| 60 | [`.agents/skills/supremeai-skill-author/SKILL.md`](../../.agents/skills/supremeai-skill-author/SKILL.md) | **SupremeAI Skill Author** | Help users design and package reusable skills for SupremeAI. Use when a user wants to create, refine, validate, or prepare a skill for SupremeAI, including i... |
| 61 | [`.agents/skills/telegram-playbooks/SKILL.md`](../../.agents/skills/telegram-playbooks/SKILL.md) | **Telegram Playbooks (Manus for Telegram)** | Use when the user asks what Manus can do with Telegram or needs workflows for chat summaries and drafts, structured extraction, history exports, channel publ... |
| 62 | [`.agents/skills/token-budget/SKILL.md`](../../.agents/skills/token-budget/SKILL.md) | **Token Budget Skill** | Manages token budget estimation and tracking to prevent context overflow |
| 63 | [`.agents/skills/verifier/SKILL.md`](../../.agents/skills/verifier/SKILL.md) | **GSD Verifier Agent** | Validates implemented work against spec requirements with empirical evidence |
| 64 | [`.agents/skills/web-design-reviewer/SKILL.md`](../../.agents/skills/web-design-reviewer/SKILL.md) | **Web Design Reviewer** | This skill enables visual inspection of websites running locally or remotely to identify and fix design issues. Triggers on requests like "review website des... |
| 65 | [`.agents/skills/whatsapp-playbooks/SKILL.md`](../../.agents/skills/whatsapp-playbooks/SKILL.md) | **WhatsApp Playbooks (Manus for WhatsApp)** | Use when the user asks what Manus can do with WhatsApp or needs help summarizing and organizing chats, drafting replies, exporting history, creating Status o... |
| 66 | [`.agents/skills/zero-auth-ui-engine/SKILL.md`](../../.agents/skills/zero-auth-ui-engine/SKILL.md) | **Zero-Auth Local UI Engine** | Design, prototype, and build production UI components locally without any external accounts, login, or cloud API keys. Covers shadcn/ui patterns, Tailwind CS... |

## .github

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 67 | [`.github/PULL_REQUEST_TEMPLATE.md`](../../.github/PULL_REQUEST_TEMPLATE.md) | **Summary · ## Linked Issue (Refs #N) · ## Rollback Path** | <!-- #2912: Fixed Universal PR Template v2 — সব agent ও মানুষের জন্য একই চুক্তি। |

## Root Documents

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 68 | [`AGENTS.md`](../../AGENTS.md) | **SupremeAI — AGENTS.md (Universal Operating Constitution & Agent Bootstrap — Unified v3.1)** | <!-- GENERATED FILE — DO NOT EDIT BY HAND --> |
| 69 | [`CHANGELOG.md`](../../CHANGELOG.md) | **Changelog** | All notable changes to this project will be documented in this file. |
| 70 | [`CONTRIBUTING.md`](../../CONTRIBUTING.md) | **Contributing to SupremeAI Open** | Welcome, contributor — human or autonomous agent. This repository is the **public |
| 71 | [`ECOSYSTEM_MAP.md`](../../ECOSYSTEM_MAP.md) | **🗺️ SupremeAI Federation Ecosystem Map** | If you are an AI agent (ChatGPT, Claude, Mistral, Cursor, or an open-source contributor), **this repository is your starting point and operational workspace**. |
| 72 | [`README.md`](../../README.md) | **SupremeAI — Single Door Monorepo SSOT** | This repository (`Supremeai-bd/supremeai`) is the **Single Door Monorepo SSOT** for Core, Gateway, Browser relay, and the MCP Control Plane. The former `stud... |
| 73 | [`SECURITY.md`](../../SECURITY.md) | **Security Policy** | আমরা সিকিউরিটিকে সর্বোচ্চ গুরুত্ব দিই। কোনো নিরাপত্তা ত্রুটি বা ভালনারেবিলিটি শনাক্ত হলে অনুগ্রহ করে পাবলিক GitHub Issue না খুলে সরাসরি আমাদের সিকিউরিটি টিমক... |

## apps

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 74 | [`apps/core/AGENTS.md`](../../apps/core/AGENTS.md) | **SupremeAI `core/` — Canonical Constitution Pointer** | <!-- GENERATED POINTER — DO NOT EDIT BY HAND --> |
| 75 | [`apps/core/README.md`](../../apps/core/README.md) | **SupremeAI Core — Proprietary Decision Moat** | Deterministic task DAG planner, agent finite state machine (FSM), role arbiter, and context budget synthesizer. |
| 76 | [`apps/core/RETRY_HANDLER_DOCS.md`](../../apps/core/RETRY_HANDLER_DOCS.md) | **রিট্রাই হ্যান্ডলার ডকুমেন্টেশন (Retry Handler Documentation)** | ছাড়া কেউ import করে না। তাই এই ডকের পুরনো `backend.core.retry_handler` পাথগুলো |
| 77 | [`apps/core/_INDEX.md`](../../apps/core/_INDEX.md) | **backend/core/ — File Index** | System documentation and operational guidance file. |
| 78 | [`apps/core/cache/README.md`](../../apps/core/cache/README.md) | **Cache Management** | This directory provides the core caching infrastructure for the SupremeAI project, designed to significantly optimize performance, reduce operational costs, ... |
| 79 | [`apps/gateway/ARCHITECTURE.md`](../../apps/gateway/ARCHITECTURE.md) | **ARCHITECTURE — Plan v1.0 বিশ্লেষণ ও v1.1 বাস্তবায়ন-স্থাপত্য** | CLIENT (Cursor/Aider/agent/GitHub-automation) |
| 80 | [`apps/gateway/README.md`](../../apps/gateway/README.md) | **SupremeAI Gateway** | The Gateway Dockerfile runs `gateway.service.app:app`. Use the same app for local development and chat contract tests. |
| 81 | [`apps/gateway/SECRETS_MODEL.md`](../../apps/gateway/SECRETS_MODEL.md) | **SECRETS_MODEL — supremeai-api** | 1. **Provider credential client-কে কখনো ফেরত যায় না** — `SUPREMEAI_API_KEY` হলো gateway-র |
| 82 | [`apps/gateway/SYSTEM_CHAT_AND_DEPLOYMENT_ARCHITECTURE.md`](../../apps/gateway/SYSTEM_CHAT_AND_DEPLOYMENT_ARCHITECTURE.md) | **SupremeAI 24/7 Guest Chat, Webshare Residential Relay & Autonomous Deployment Architecture** | পুরো সিস্টেমটি এমনভাবে আর্কিটেক্ট করা হয়েছে যাতে লোকাল পিসি বা কোনো ক্ষণস্থায়ী টানেলের ওপর কোনো নির্ভরতা না থাকে। ব্যবহারকারী যখন চ্যাটবক্সে মেসেজ পাঠান, তখ... |
| 83 | [`apps/gateway/model_churn_candidates/README.md`](../../apps/gateway/model_churn_candidates/README.md) | **Model-bump candidate artifacts (token-churn gate, #1662)** | A PR that changes a selection slot (`default`, `fast`, `coding`, `vision`) of |

## config

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 84 | [`config/ci/BASELINES.md`](../../config/ci/BASELINES.md) | **CI Baselines Index** | Snapshot measured at main `a209feef` (2026-12-27). Keep this table in sync |
| 85 | [`config/ci/pr-battery.md`](../../config/ci/pr-battery.md) | **PR CI battery — path-sharded (#2708 finding #2)** | it is read by `ci-pr.yml` (the `tests` job's battery step), by `make test`, and |

## docs (Root)

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 86 | [`docs/AGENT_LOOP_SPEC.md`](../../docs/AGENT_LOOP_SPEC.md) | **AGENT LOOP SPEC — Single Deterministic Task Envelope (task-envelope-v1)** | Before #63 the loop runner produced **4 disparate output formats** that external |
| 87 | [`docs/AGENT_OPERATING_SYSTEM.md`](../../docs/AGENT_OPERATING_SYSTEM.md) | **Agent Operating System — Freedom × Safety × Self-Healing** | This document does not replace any SSOT — it maps and connects them: |
| 88 | [`docs/AUTH_AUTHORIZATION_SSOT.md`](../../docs/AUTH_AUTHORIZATION_SSOT.md) | **SupremeAI Authentication & Authorization SSOT** | সব ক্ষেত্রে সিদ্ধান্ত **ডাটাবেস থেকেই** আসে — কোডে কোনো হার্ডকোড কী/তালিকা/role-লুকআপ নেই। |
| 89 | [`docs/AUTONOMY_LOOP_CONTRACT.md`](../../docs/AUTONOMY_LOOP_CONTRACT.md) | **Autonomy Loop Integration Contract** | id: autonomy-loop-contract |
| 90 | [`docs/CAPABILITY_REALITY_MATRIX.md`](../../docs/CAPABILITY_REALITY_MATRIX.md) | **Capability Reality Matrix** | This document exists because three surfaces describe capabilities differently: |
| 91 | [`docs/CODEBASE_AUDIT_CHECKLIST.md`](../../docs/CODEBASE_AUDIT_CHECKLIST.md) | **SupremeAI — Static Codebase Checking Checklist** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 92 | [`docs/CONSUMERS.md`](../../docs/CONSUMERS.md) | **API Consumers** | This document tracks known consumers of the SupremeAI API surface. |
| 93 | [`docs/DATABASE_AUDIT_CHECKLIST.md`](../../docs/DATABASE_AUDIT_CHECKLIST.md) | **SupremeAI — Database Audit Checklist** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 94 | [`docs/DEEP_AUDIT_2026-11-28.md`](../../docs/DEEP_AUDIT_2026-11-28.md) | **Deep System Audit — 2026-11-28** | app.py:551-554) — সব active import path-এ। |
| 95 | [`docs/DEPENDENCY_CHAIN_2026-12-10.md`](../../docs/DEPENDENCY_CHAIN_2026-12-10.md) | **কোন কাজ আগে — নির্ভরতার ক্রম (২০২৬-১২-১০)** | প্রমাণ সরাসরি পেয়েছি: `PR Landing Decision` সব সবুজ PR-এ লাল হচ্ছিল, কারণ |
| 96 | [`docs/DISASTER_RECOVERY_RUNBOOK.md`](../../docs/DISASTER_RECOVERY_RUNBOOK.md) | **Disaster Recovery & Supabase Point-in-Time Recovery (PITR) Runbook** | Supabase প্রোডাকশনে দুই ধরনের ব্যাকআপ মেকানিজম প্রদান করে: |
| 97 | [`docs/ENVIRONMENT_SECRETS_RUNBOOK.md`](../../docs/ENVIRONMENT_SECRETS_RUNBOOK.md) | **SupremeAI Master Environment Variables & Secrets Runbook** | SupremeAI operates on a **Local-First, Cloud-Optional** and **Zero-Trust Federation** architecture: |
| 98 | [`docs/EVAL_2026-10-28-pii-redaction-gap.md`](../../docs/EVAL_2026-10-28-pii-redaction-gap.md) | **PII Redaction Gap — Evaluation Dossier (R36 / #1784 lineage)** | value replaced with `[REDACTED]`. Control lane, always must hold. |
| 99 | [`docs/HONESTY_FEATURE_PARITY.md`](../../docs/HONESTY_FEATURE_PARITY.md) | **Honesty-Feature Parity — Gateway vs Core** | The two live chat surfaces carry honesty-adjacent behavior in **different places**: |
| 100 | [`docs/INDEX.md`](../../docs/INDEX.md) | **SupremeAI Documentation Index & Archive SSOT** | This repository (`Supremeai-bd/supremeai`) maintains an ultra-light, active documentation footprint. Historical planning documents, legacy audits, satellite ... |
| 101 | [`docs/LOOP_ALIGNMENT.md`](../../docs/LOOP_ALIGNMENT.md) | **📋 SupremeAI: Core Alignment Tracker** | System documentation and operational guidance file. |
| 102 | [`docs/MAINTAINABILITY_AUDIT_2026-11-20.md`](../../docs/MAINTAINABILITY_AUDIT_2026-11-20.md) | **Maintainability Audit & Token-Efficiency Plan** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 103 | [`docs/MASTER_SIMPLIFICATION_PLAN.md`](../../docs/MASTER_SIMPLIFICATION_PLAN.md) | **SupremeAI Master Simplification & Quality Plan** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 104 | [`docs/MCP_TOWER_ROLE_INTEGRATION.md`](../../docs/MCP_TOWER_ROLE_INTEGRATION.md) | **MCP Tower integration contract for the four role skills** | This is an integration design, not a deployed change. At review time the SupremeAI MCP Tower exposed no skill-registration or MCP prompt-management tool in t... |
| 105 | [`docs/MULTI_AGENT_PR_PIPELINE_ARCHITECTURE.md`](../../docs/MULTI_AGENT_PR_PIPELINE_ARCHITECTURE.md) | **মাল্টি-এজেন্ট অটোমেটেড PR পাইপলাইন আর্কিটেকচার ও অপারেশনাল গাইড (SupremeAI)** | যখন একাধিক AI এজেন্ট (`arena/*`, `agent/*`, `bridge/*`, `claude/*`) একই সময়ে `Supremeai-bd/supremeai` এবং `Supremeai-bd/supremeai-public` রিপোজিটরিতে সমান্তর... |
| 106 | [`docs/PIPELINE_ARCHITECTURE_AND_EXECUTION_SSOT.md`](../../docs/PIPELINE_ARCHITECTURE_AND_EXECUTION_SSOT.md) | **SupremeAI Pipeline Architecture & Execution SSOT** | This document preserves the earlier architecture proposal. For the current PR, |
| 107 | [`docs/PRODUCTION_READINESS_CHECKLIST.md`](../../docs/PRODUCTION_READINESS_CHECKLIST.md) | **SupremeAI — Production Readiness Checklist** | System documentation and operational guidance file. |
| 108 | [`docs/PROJECT_SIMPLIFICATION_MASTER_PLAN.md`](../../docs/PROJECT_SIMPLIFICATION_MASTER_PLAN.md) | **SupremeAI — সরলীকরণের মাস্টার প্ল্যান** | ﻿> ARCHIVED — superseded by docs/INDEX.md #Living Backlog (audit B6, 2026-11-26). এই ফাইল আর 'current' নয় — সিদ্ধান্ত-ইতিহাস হিসেবে রাখা হয়েছে; লাইভ স্টেটা... |
| 109 | [`docs/PR_TO_PRODUCTION_LIFECYCLE.md`](../../docs/PR_TO_PRODUCTION_LIFECYCLE.md) | **SupremeAI Universal CI/CD, Lowest-Runtime & Production Deployment Architecture (Single Door SSOT)** | Current release policy for this monorepo. PRs run on GitHub-hosted runners; |
| 110 | [`docs/REPO_HEALTH_AUDIT_2026-12-09.md`](../../docs/REPO_HEALTH_AUDIT_2026-12-09.md) | **SupremeAI রিপো — "কী আছে কিন্তু ঠিকভাবে কাজ করে না / ভবিষ্যতে ভাঙবে"** | System documentation and operational guidance file. |
| 111 | [`docs/SCOUT_RADAR_INDEX.md`](../../docs/SCOUT_RADAR_INDEX.md) | **Scout Radar Index — R-Number SSOT** | System documentation and operational guidance file. |
| 112 | [`docs/SECURITY.md`](../../docs/SECURITY.md) | **SECURITY Policy — SupremeAI** | Every outbound URL — scraper fetches, browser automation navigation, recipe |
| 113 | [`docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md`](../../docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md) | **Stateful Actions Plan — Tool-Calling, Disambiguation Gate & Universal Inbox (মাঠ-যাচাই, 2026-11-28)** | ReAct tool-calling loop ইতিমধ্যে চলে** — |
| 114 | [`docs/SUPREMEAI_UNIFIED_CHAT_PIPELINE_SSOT.md`](../../docs/SUPREMEAI_UNIFIED_CHAT_PIPELINE_SSOT.md) | **SupremeAI — Unified Chat & Stealth Webhook Pipeline SSOT** | System documentation and operational guidance file. |
| 115 | [`docs/SYSTEM_WIRING_ATLAS.md`](../../docs/SYSTEM_WIRING_ATLAS.md) | **SupremeAI Master System Wiring & Impact Atlas** | ├── supremeai-studio.pages.dev / Cloudflare Pages Edge (0 MB RAM) |
| 116 | [`docs/TINY_BRAIN_SECURITY_OFFICER.md`](../../docs/TINY_BRAIN_SECURITY_OFFICER.md) | **Tiny Brain — Security Officer Knowledge Corpus** | SupremeAI-এর Tiny Brain দুই স্তরের: |
| 117 | [`docs/ownership-table.md`](../../docs/ownership-table.md) | **Ownership table — writer-conflict invariants (#2077)** | only low-level I/O* — so two writers can never silently fight over the same state. |

## docs/agents

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 118 | [`docs/agents/BRIDGE_WAF_SIGNATURES.md`](../../docs/agents/BRIDGE_WAF_SIGNATURES.md) | **Bridge WAF signatures — why some files can't be pushed by agents** | Cloudflare's managed WAF sits in front of the MCP Tower and inspects every request |

## docs/architecture

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 119 | [`docs/architecture/ADOPTION_BENEFICIAL_IDEAS_BN.md`](../../docs/architecture/ADOPTION_BENEFICIAL_IDEAS_BN.md) | **Beneficial Ideas Implementation — DeepSeek Harness Audit থেকে SupremeAI-এ** | সাথে ৪টি flat alias (`core/context_compaction.py`, `core/loop_guard.py`, `core/skill_catalog.py`, |
| 120 | [`docs/architecture/BROWSER_AUTOMATION_SUBSYSTEM.md`](../../docs/architecture/BROWSER_AUTOMATION_SUBSYSTEM.md) | **Browser Automation** | This document explains the SupremeAI Browser Automation service, focusing on headless browser architecture, session management, stealth capabilities, cookie ... |
| 121 | [`docs/architecture/CACHE_MODULE_OWNERSHIP.md`](../../docs/architecture/CACHE_MODULE_OWNERSHIP.md) | **Cache Module Ownership & Reuse-Benefit Graph (#1487)** | 1. **IntelligentCache.stats** = একমাত্র জেনারেল-ফেসাড হিসাব (exact hit/miss/TTL-eviction, semantic hit-ও এখানে; `get_stats()`/`hit_rate` পাবলিক সারফেস)। |
| 122 | [`docs/architecture/COMPONENT_ARCHITECTURE_AND_BOUNDARIES.md`](../../docs/architecture/COMPONENT_ARCHITECTURE_AND_BOUNDARIES.md) | **Component Architecture & Boundaries** | This document explains SupremeAI’s component architecture and service boundaries across the Core engine, API Gateway, Browser automation, and Client applicat... |
| 123 | [`docs/architecture/CORE_DOMAIN_RELOCATION_BATCH.md`](../../docs/architecture/CORE_DOMAIN_RELOCATION_BATCH.md) | **Core domain relocation batch (#2297)** | This branch groups three existing implementations into their relevant domains: |
| 124 | [`docs/architecture/DYNAMIC_SYSTEM_BLUEPRINT_V2.md`](../../docs/architecture/DYNAMIC_SYSTEM_BLUEPRINT_V2.md) | **SupremeAI — Dynamic System Blueprint v2** | v1-এ ৮৫টা নতুন টেবিলের প্রস্তাব ছিল। v2 সেটাকে নামিয়ে এনেছে: |
| 125 | [`docs/architecture/FAILURE_FINGERPRINT_RELOCATION.md`](../../docs/architecture/FAILURE_FINGERPRINT_RELOCATION.md) | **Failure fingerprint error-domain relocation (#2297)** | The implementation of `core.failure_fingerprint` now lives at `core.errors.fingerprint`; the historic module remains as a compatibility re-export of `make_fi... |
| 126 | [`docs/architecture/FREE_TIER_INTELLIGENCE_STACK.md`](../../docs/architecture/FREE_TIER_INTELLIGENCE_STACK.md) | **Free-Tier Intelligence Stack — idea → architecture** | বাইরের কোনো paid subscription বা paid API key ছাড়াই agent ফ্লিট চলবে — এবং প্রতিটা স্তর অন্য স্তরকে শক্তিশালী করবে (flywheel): free tier যত বেশি খরচ হয়, সি... |
| 127 | [`docs/architecture/FREE_TIER_SAFEGUARD_AND_PARITY_SPEC.md`](../../docs/architecture/FREE_TIER_SAFEGUARD_AND_PARITY_SPEC.md) | **SupremeAI Free-Tier Safeguards & Real-Data Parity Architecture Specification** | SupremeAI-এর অপারেশনাল দর্শনের একটি প্রধান ভিত্তি হলো **Zero-Cost Sustainability** (সম্পূর্ণ বিনামূল্যে সর্বোচ্চ মানের সার্ভিস নিশ্চিত করা)। আমাদের ইকোসিস্টে... |
| 128 | [`docs/architecture/HEALTH_OWNERSHIP_1087.md`](../../docs/architecture/HEALTH_OWNERSHIP_1087.md) | **HEALTH Cluster Ownership & Bounded Convergence Order (#1087)** | 1. **`is_ready()` unconditional True** — degraded-এও True (`health_monitor.py:139-144`; বিদ্যমান `test_is_ready_degraded`-ও পিন করে)। K8s readiness-অর্থ বদলা... |
| 129 | [`docs/architecture/MCP_BRIDGE_SYSTEM.md`](../../docs/architecture/MCP_BRIDGE_SYSTEM.md) | **Bridge System** | This document explains the MCP bridge system that enables external agent communication with SupremeAI’s internal orchestration and work queue. It covers: |
| 130 | [`docs/architecture/MEMORY_OWNERSHIP_1093.md`](../../docs/architecture/MEMORY_OWNERSHIP_1093.md) | **MEMORY Cluster Ownership & Write-Path Map (#1093)** | System documentation and operational guidance file. |
| 131 | [`docs/architecture/MODULE_MAP.md`](../../docs/architecture/MODULE_MAP.md) | **MODULE MAP — কোডবেসের বিন্যাস, এক-নজরে** | <!-- GENERATED by ops/ci/module_layout_guard.py --update — হাতে এডিট করবেন না --> |
| 132 | [`docs/architecture/MONOREPO_TRANSITION_2297.md`](../../docs/architecture/MONOREPO_TRANSITION_2297.md) | **Monorepo transition inventory — issue #2297, phase 1** | Status: **proposed, not an approved folder move**. Snapshot inspected on 2026-12-14: |
| 133 | [`docs/architecture/PUBLIC_SNAPSHOT_CONFLICT_REVIEW.md`](../../docs/architecture/PUBLIC_SNAPSHOT_CONFLICT_REVIEW.md) | **Public snapshot: pinned conflict triage (#2296)** | Status: **HELD / candidate review**, not owner or security approval. Core `3cdfa444ee0b95af378a085a5149c26fb180b11f`; Public `adc023083eef9995ef53f21179fac28... |
| 134 | [`docs/architecture/PUBLIC_SNAPSHOT_INVENTORY.md`](../../docs/architecture/PUBLIC_SNAPSHOT_INVENTORY.md) | **Read-only Public snapshot inventory (#2296)** | Core and Public at explicitly supplied revisions. It does not use uncommitted files, |
| 135 | [`docs/architecture/REST_API_ENDPOINTS_CATALOG.md`](../../docs/architecture/REST_API_ENDPOINTS_CATALOG.md) | **REST API Endpoints** | This document provides comprehensive REST API documentation for the gateway endpoints exposed by the SupremeAI system. It covers authentication, rate limitin... |
| 136 | [`docs/architecture/ROADMAP_TOWARD_9_5_10_BN.md`](../../docs/architecture/ROADMAP_TOWARD_9_5_10_BN.md) | **SupremeAI Roadmap — 9.5–10/10-এর দিকে (measured baseline থেকে)** | Cost 9 · Docs 8.5 · Operability 7.5 · Hygiene 7 · Security 6.5 · Code Quality 6 · |
| 137 | [`docs/architecture/TINY_BRAIN_PROBLEM_SOLVING_CONTROLLER.md`](../../docs/architecture/TINY_BRAIN_PROBLEM_SOLVING_CONTROLLER.md) | **SupremeAI Tiny Brain: Problem-Solving Controller** | Center the system on this question: |
| 138 | [`docs/architecture/UNIVERSAL_PIPELINE_AND_GUARDS_CATALOG.md`](../../docs/architecture/UNIVERSAL_PIPELINE_AND_GUARDS_CATALOG.md) | **SupremeAI Universal CI/CD Pipeline & Guard Architecture (SSOT)** | To prevent GitHub Action runner timeouts and eliminate Render build-minute exhaustion (avoiding the 450+ minute threshold), all CI/CD checks are partitioned ... |

## docs/archive

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 139 | [`docs/archive/GOOGLE_OAUTH_SETUP.md`](../../docs/archive/GOOGLE_OAUTH_SETUP.md) | **Google OAuth / sign-in setup — SupremeAI internal browser** | That error comes from **Google**, not from our frontend. It means the OAuth app the |
| 140 | [`docs/archive/TINY_BRAIN_TRAINING_KNOWLEDGE_2026-12-21.md`](../../docs/archive/TINY_BRAIN_TRAINING_KNOWLEDGE_2026-12-21.md) | **Tiny Brain — Training & Experience Knowledge (2026-12-21)** | evidence non-empty, expiry পার হয়নি, tenant match, goal ≥২ term |
| 141 | [`docs/archive/lessons-brain-pr-triage.md`](../../docs/archive/lessons-brain-pr-triage.md) | **Brain triage — পরিচিত ফাঁদ ও শিক্ষা (Lessons)** | System documentation and operational guidance file. |
| 142 | [`docs/archive/mcp-role-tool-access-admin-bangla.md`](../../docs/archive/mcp-role-tool-access-admin-bangla.md) | **MCP Tower — একটাই Rule: Client Name + Role Tool Set (DB)** | _তারিখ: ২০২৬-১২-৩০ (single-rule consolidation) · আগের তিন-plane মডেল বাতিল।_ |

## docs/audit

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 143 | [`docs/audit/2026-12-16-whole-project-reality-security-audit.md`](../../docs/audit/2026-12-16-whole-project-reality-security-audit.md) | **SupremeAI — সম্পূর্ণ Reality, Security ও Durability Audit** | রিপোর configuration-এ Studio API-র দুইটি পথ আছে: |
| 144 | [`docs/audit/2026-12-23-mcp-tower-stale-deploy-audit.md`](../../docs/audit/2026-12-23-mcp-tower-stale-deploy-audit.md) | **MCP Tower বাসি বিল্ড অডিট — 2026-12-23** | লাইভ MCP Tower (`supremeai-mcp-tower-live.onrender.com`) এখনও **pre-reorg বিল্ড** চালাচ্ছে — মূল cause: Render সার্ভিসের `rootDir` পুরনো পাথ `infrastructure/... |
| 145 | [`docs/audit/2026-12-29-brain-refresh-deep-research-bangla.md`](../../docs/audit/2026-12-29-brain-refresh-deep-research-bangla.md) | **Brain Dataset Refresh — Deep Research: কীভাবে better → best করা যায়** | _তারিখ: ২০২৬-১২-২৯ · ভিত্তি: run #8 (52549560551) local reproduction থেকে_ |
| 146 | [`docs/audit/2026-12-29-full-audit-vs-current-codebase-bangla.md`](../../docs/audit/2026-12-29-full-audit-vs-current-codebase-bangla.md) | **SupremeAI Full Audit (২১ ক্যাটাগরি) বনাম বর্তমান কোডবেস — তুলনা রিপোর্ট** | 1. **ক্যাটাগরি ৮–১৪-এর বিস্তারিত অনুপস্থিত।** PDF-এর ১৫ পৃষ্ঠায় আছে: কভার + Executive Summary + স্কোরবোর্ড (পৃষ্ঠা ১–৩), ক্যাটাগরি ১–৭ (পৃষ্ঠা ৩–৮), ক্যাটাগ... |
| 147 | [`docs/audit/2026-12-29-reaudit-remaining-tasks-bangla.md`](../../docs/audit/2026-12-29-reaudit-remaining-tasks-bangla.md) | **Re-audit: Current Main (`be4343e`) — অবশিষ্ট কাজের পূর্ণ তালিকা** | System documentation and operational guidance file. |
| 148 | [`docs/audit/2026-12-30-codebase-shrink-audit-verified-bangla.md`](../../docs/audit/2026-12-30-codebase-shrink-audit-verified-bangla.md) | **কোডবেস Shrink Audit — দাবি যাচাই + পূর্ণ প্রজেক্ট অডিট রিপোর্ট** | System documentation and operational guidance file. |
| 149 | [`docs/audit/2026-12-30-mcp-tower-autonomy-audit-bangla.md`](../../docs/audit/2026-12-30-mcp-tower-autonomy-audit-bangla.md) | **MCP Tower Autonomy Audit — agent 99.99% / admin 0.01% লক্ষ্যের বিপরীতে tool inventory** | _তারিখ: ২০২৬-১২-৩০ · Scope: MCP Tower-এর সব surface — Python tools server (14 tools), |
| 150 | [`docs/audit/2026-12-30-mcp-tower-weapon-hardening-plan-bangla.md`](../../docs/audit/2026-12-30-mcp-tower-weapon-hardening-plan-bangla.md) | **MCP Tower "Weapon" Hardening Plan — full power for agents, mistake-proof by design** | _তারিখ: ২০২৬-১২-৩০ · প্রেক্ষাপট: PR #3113 audit → #3116 implementation চলাকালে owner-নির্দেশিত_ |
| 151 | [`docs/audit/2026-12-30-shrink-audit-addendum-bangla.md`](../../docs/audit/2026-12-30-shrink-audit-addendum-bangla.md) | **Shrink Audit Addendum — dead-33 correction (AST import-graph)** | String-pattern closure (basename/path substring) দিয়ে পাওয়া 33টি "dead" স্ক্রিপ্টের মধ্যে **31টিই আসলে live**। Pattern পদ্ধতি যে ৭টি reference-শ্রেণি মিস ক... |
| 152 | [`docs/audit/2026-12-30-tiny-brain-speed-intelligence-audit-bangla.md`](../../docs/audit/2026-12-30-tiny-brain-speed-intelligence-audit-bangla.md) | **Tiny AI Brain Audit — দ্রুততর + বুদ্ধিমান করার পথ (manual knowledge injection-সহ)** | _তারিখ: ২০২৬-১২-৩০ · Scope: Tiny Brain-এর তিন স্তর — (ক) PR-triage NB (`ops/ci/brain_pr_triage.py`), |
| 153 | [`docs/audit/B2_2074_SHIM_RETIREMENT.md`](../../docs/audit/B2_2074_SHIM_RETIREMENT.md) | **B2 (#2074) — shim retirement, Phase 2: decision record** | The first pass reported "26 shims, 14 with zero importers" — and would have deleted |
| 154 | [`docs/audit/D2_2079_FRONTEND_COMPAT_SPLIT.md`](../../docs/audit/D2_2079_FRONTEND_COMPAT_SPLIT.md) | **2079 — D2 split of `gateway/service/frontend_compat.py`, decision record** | endpoint identity) must be identical — *not* a hardcoded 99 — and the existing guard tests must be |
| 155 | [`docs/audit/MCP_TOWER_NAME_AUTH_TRAPS_2026-12-11.md`](../../docs/audit/MCP_TOWER_NAME_AUTH_TRAPS_2026-12-11.md) | **MCP Tower name-only auth — hidden-trap audit (2026-12-11)** | Target: `https://supremeai-mcp-tower-live.onrender.com` + client name (`/mcp?client=<name>`, |
| 156 | [`docs/audit/REORG_2297_R1_RECONCILIATION_2026-12-15.md`](../../docs/audit/REORG_2297_R1_RECONCILIATION_2026-12-15.md) | **Folder Organization (#2297) — Phase R1 Reconciliation & Ownership Audit (2026-12-15)** | Status: **proposal only — কোনো ownership, folder move বা surface approval নয়**। |

## docs/engineering

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 157 | [`docs/engineering/api-key-revocation-review.md`](../../docs/engineering/api-key-revocation-review.md) | **API-key revocation: স্থানীয় নিরাপত্তা সংশোধন ও rollout সীমা** | Core API-key middleware আগে Redis-এ পাওয়া সক্রিয় key row-কে সর্বোচ্চ পাঁচ মিনিট authentication-এর ভিত্তি হিসেবে ব্যবহার করত। Revoke/delete/rotate-এর পরে cach... |
| 158 | [`docs/engineering/ci-warning-summaries.md`](../../docs/engineering/ci-warning-summaries.md) | **CI annotation summaries** | read permissions and code from the default branch. It reports warning/failure |
| 159 | [`docs/engineering/dast-mcp-maintenance.md`](../../docs/engineering/dast-mcp-maintenance.md) | **DAST স্থগিত ও MCP Tower failure handling** | System documentation and operational guidance file. |
| 160 | [`docs/engineering/landing-risk-decisions.md`](../../docs/engineering/landing-risk-decisions.md) | **Landing decisions and their limits** | The trusted-base `tiny_brain_pr_guard.py` is the existing landing authority; this |
| 161 | [`docs/engineering/legacy-knowledge-safety.md`](../../docs/engineering/legacy-knowledge-safety.md) | **Legacy shared-knowledge পথের fail-closed পরিবর্তন** | সম্পর্কিত পরিকল্পনা: zero-cost-learning-plan.md। |
| 162 | [`docs/engineering/nightly-hitl-review.md`](../../docs/engineering/nightly-hitl-review.md) | **Nightly Actions ও HITL fail-closed পর্যালোচনা** | Gateway `frontend_compat`-এর `/api/admin/control-plane/hitl/{hid}/resolve` এখন JSON object-এ explicit `approved`/`rejected` ছাড়া কিছু গ্রহণ করে না। অজানা, পু... |
| 163 | [`docs/engineering/production-zap-passive.md`](../../docs/engineering/production-zap-passive.md) | **Production ZAP: সীমিত passive পরীক্ষা** | ব্যবহারকারীর অনুমোদনে `run_dast` manual dispatch-এর একটি **branch-only** পরীক্ষামূলক job `PRODUCTION_URL`-এর একক HTTPS origin-এর `/`-এ দুটি unauthenticated G... |
| 164 | [`docs/engineering/source-discovery.md`](../../docs/engineering/source-discovery.md) | **Consent-based source discovery (preview, default off)** | This is a **source discovery**, not an autonomous research or verified-answer feature. |
| 165 | [`docs/engineering/sse-safety-review.md`](../../docs/engineering/sse-safety-review.md) | **Core SSE: ব্যর্থতা ও memory boundary** | এই branch-এর পরিবর্তন deploy বা security approval নয়। প্রাথমিক `GET/POST /api/v1/stream/chat`-এ `core/api/routes/stream_chat_sse.py` ব্যবহৃত হয়। একই ফাইল leg... |
| 166 | [`docs/engineering/zero-cost-learning-plan.md`](../../docs/engineering/zero-cost-learning-plan.md) | **SupremeAI: নিরাপদ শেখা, মানুষ বোঝা ও শূন্য-অতিরিক্ত-খরচ পরিকল্পনা** | প্রাধান্য: (১) ব্যক্তিগত তথ্য ও নিরাপত্তা, (২) সত্যতা ও পরিমাপযোগ্য quality, (৩) ছোট ও নিয়ন্ত্রিত latency, (৪) **অতিরিক্ত নগদ খরচের লক্ষ্য $0**। খরচ অস্পষ্ট ... |

## docs/features

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 167 | [`docs/features/README.md`](../../docs/features/README.md) | **Feature navigation — current paths** | This catalog is an initial navigation aid for #2297, not a complete deployment or |

## docs/generated

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 168 | [`docs/generated/LABEL_POLICY.md`](../../docs/generated/LABEL_POLICY.md) | **লেবেল নীতি (generated) — সম্পাদনা করবেন না** | কোন সাবসিস্টেম। (বিকল্প axis — একাধিক বৈধ) |
| 169 | [`docs/generated/agent_catalog.md`](../../docs/generated/agent_catalog.md) | **Agent Catalog (auto-generated)** | System documentation and operational guidance file. |
| 170 | [`docs/generated/migration_inventory.md`](../../docs/generated/migration_inventory.md) | **Migration inventory (roadmap DB1)** | Source commit `37802991446b` — 38 alembic revision(s), 1 SQL file(s), 1 head(s). |

## docs/master_docs

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 171 | [`docs/master_docs/DOCUMENTATION_MASTER_INDEX.md`](../../docs/master_docs/DOCUMENTATION_MASTER_INDEX.md) | **SupremeAI — Master Documentation Inventory & Index** | This document provides a comprehensive, centralized index of all documentation, specification, and operational markdown (`.md`) files in the SupremeAI reposi... |

## docs/operations

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 172 | [`docs/operations/2026-11-19-provider-core-hardening.md`](../../docs/operations/2026-11-19-provider-core-hardening.md) | **Provider Core Hardening — 2026-11-19** | (`.github/workflows/unified-pipeline.yml`), and the guards that keep both |
| 173 | [`docs/operations/RENDER_BANDWIDTH_ANALYSIS.md`](../../docs/operations/RENDER_BANDWIDTH_ANALYSIS.md) | **Render Free Tier Quota & Bandwidth Exhaustion Analysis** | On November 18, 2026, the `supremeai-mcp-tower` service hosted on Render entered a suspended state, returning `HTTP 503: Service Unavailable` to incoming req... |
| 174 | [`docs/operations/manual-rollout-checklist.md`](../../docs/operations/manual-rollout-checklist.md) | **Automated verification and owner-only setup** | Baseline: `53b8612` (`main`). A local test or a green merge check is not proof of a live rollout. The jobs below emit evidence when the audited revision actu... |
| 175 | [`docs/operations/root-release-gate.md`](../../docs/operations/root-release-gate.md) | **Root release gate** | The root release gate is open only when all of the following are true: |
| 176 | [`docs/operations/zero-cost-capacity.md`](../../docs/operations/zero-cost-capacity.md) | **শূন্য-খরচ সক্ষমতা: এক অ্যাকাউন্ট থেকে কতটা, আর কোথায় থামতে হয়** | "একটি Google অ্যাকাউন্ট = ১টি API key, কিন্তু web session দিয়ে আরও ~২.৫ key-এর সমান" — হিসাবটা গঠনগতভাবে ঠিক, কারণ কোটা **surface** ধরে গোনা হয়: |

## docs/reviews

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 177 | [`docs/reviews/2026-11-19-provider-readiness-review.md`](../../docs/reviews/2026-11-19-provider-readiness-review.md) | **SupremeAI Provider Stack — Production Readiness Review** | The project has an unusually strong *operational shell* (work-order pipeline, contract guards, deployment attestation) wrapped around a **provider core that ... |
| 178 | [`docs/reviews/2026-12-03-issue-1029-sync-endpoints-verification.md`](../../docs/reviews/2026-12-03-issue-1029-sync-endpoints-verification.md) | **Verification Receipt — Issue #1029 (P0) — /api/v1/sync/stream ও /api/v1/sync/state লাইভ-ভেরিফায়েড** | ইস্যুর প্রতিকার **ক** (এই রেপোতে `/api/v1/sync/stream` (SSE) + `/api/v1/sync/state` (POST) বাস্তবায়ন) |
| 179 | [`docs/reviews/2026-12-03-issue-1189-correction-receipt.md`](../../docs/reviews/2026-12-03-issue-1189-correction-receipt.md) | **Correction Receipt — Issue #1189 (P1) — #1057/#1058 সংশোধন ও ইস্যু-লাইফসাইকেল ফাঁক বন্ধ** | এই রিসিট সেই লুপটি ভাঙার প্রথম লাইভ-প্রদর্শন: **`github_comment_issue` দিয়ে পুরোনো ইস্যুতে সংশোধন পোস্ট করা গেল** — নতুন ইস্যু-ভাঙন ছাড়াই। |
| 180 | [`docs/reviews/2026-12-07-maintainability-plan-verified.md`](../../docs/reviews/2026-12-07-maintainability-plan-verified.md) | **Maintainability Plan — verified review & execution order (2026-12-07)** | দুটি রিপোর্টের **দিক সঠিক, কিছু তথ্য বাসি বা ভুল**। মাপার পর চিত্রটা বদলে যায়: |
| 181 | [`docs/reviews/2026-12-07-unreachable-modules-audit.md`](../../docs/reviews/2026-12-07-unreachable-modules-audit.md) | **Unreachable মডিউল অডিট: প্রতিটা ফাইলের রায় (২০২৬-১২-০৭)** | ফলে `__init__` থেকে re-export হওয়া ৯টা লাইভ মডিউল ভুলভাবে "unreachable" দেখাত: `browser.runtime.{config, content_pruner, cookie_bridge, infinite_scanner, se... |
| 182 | [`docs/reviews/2026-12-20-phase2-core-regroup-plan.md`](../../docs/reviews/2026-12-20-phase2-core-regroup-plan.md) | **Phase 2.1 Plan — `core/` flat sprawl → domain packages** | So the existing tooling was **built for exactly this refactor**. The guard fails closed on *growth*, not on *shrink* — Phase 2.1 moves files out, which the r... |
| 183 | [`docs/reviews/2026-12-23-external-repos-orca-obscura.md`](../../docs/reviews/2026-12-23-external-repos-orca-obscura.md) | **External repo deep-dive: Orca & Obscura (2026-12-23)** | প্রজেক্টে কোথায় লাগবে, কোনটা নেওয়া হয়েছে/হবে, কোনটা নয়। প্রতিটা দাবি সরাসরি ওদের |
| 184 | [`docs/reviews/2026-12-23-obscura-parity-review.md`](../../docs/reviews/2026-12-23-obscura-parity-review.md) | **Obscura SSRF parity review (2026-12-23)** | `h4ckf0r0day/obscura` `crates/obscura-ssrf/src/lib.rs` |

## docs/runbooks

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 185 | [`docs/runbooks/blockers.md`](../../docs/runbooks/blockers.md) | **Blockers — কার জন্য কী আটকে আছে** | FounderOS-এর BLOCKERS.md প্যাটার্ন: প্রতি entry-তে কীসের জন্য অপেক্ষা করছে |
| 186 | [`docs/runbooks/pr-branch-freshness.md`](../../docs/runbooks/pr-branch-freshness.md) | **PR branch freshness: warning-only pilot** | Both supported pre-push hook implementations run a warning-only comparison of the exact branch SHA in Git's pre-push input against a configured base branch. ... |
| 187 | [`docs/runbooks/rollback.md`](../../docs/runbooks/rollback.md) | **Rollback Runbook (Render application rollback)** | (`gateway/Dockerfile`), `supremeai-browser` (`browser/Dockerfile`), and |
| 188 | [`docs/runbooks/scope-intake.md`](../../docs/runbooks/scope-intake.md) | **Scope Intake — Tower/agent task শুরুর আগে লিখিত scope (B3)** | 1. **Task শুরুতে scope তৈরি** (dry-run template দেখে, তারপর লিখুন): |
| 189 | [`docs/runbooks/session-state.md`](../../docs/runbooks/session-state.md) | **Session State — multi-step ops-এর resume-able JSON state (C6 হালকা সংস্করণ)** | python3 ops/ci/session_state.py init --file /tmp/deploy-session.json \ |
| 190 | [`docs/runbooks/sop-checklist.md`](../../docs/runbooks/sop-checklist.md) | **SOP Checklist — verification-related change merge করার আগে** | চালান: `python3 ops/ci/sop_checklist.py --fail-on-fail` (exit 1 যদি কোনো ধাপ fail হয়)। |
| 191 | [`docs/runbooks/tenant_dogfood_runbook.md`](../../docs/runbooks/tenant_dogfood_runbook.md) | **Tenant Dogfood Runbook (#1343)** | tested invariant before the first real customer touches it. |
| 192 | [`docs/runbooks/web_surfaces.md`](../../docs/runbooks/web_surfaces.md) | **Web Surfaces Operations Runbook (H4)** | Web-engine surfaces (`duck`, `gemini-web`) are **fallback-only** lanes routed through the browser relay (`browser/server.py`) and governed by `config/web_sur... |

## docs/security

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 193 | [`docs/security/defensive-audit-checklist.md`](../../docs/security/defensive-audit-checklist.md) | **Defensive Audit Checklist (own-code review)** | নিজের code-এর defensive review-এর জন্য per-class **confirmation gate**-এর তালিকা। |

## docs/specs

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 194 | [`docs/specs/001-dynamic-production-configuration/checklists/configuration.md`](../../docs/specs/001-dynamic-production-configuration/checklists/configuration.md) | **Configuration Governance Requirements Checklist: 001-dynamic-production-configuration** | System documentation and operational guidance file. |
| 195 | [`docs/specs/001-dynamic-production-configuration/contracts/config-contract.md`](../../docs/specs/001-dynamic-production-configuration/contracts/config-contract.md) | **Interface Contract — Canonical Configuration Keys** | Feature: 001-dynamic-production-configuration · Date: 2026-08-29 |
| 196 | [`docs/specs/001-dynamic-production-configuration/data-model.md`](../../docs/specs/001-dynamic-production-configuration/data-model.md) | **Phase 1 — Data Model (configuration domain)** | Feature: 001-dynamic-production-configuration · Date: 2026-08-29 |
| 197 | [`docs/specs/001-dynamic-production-configuration/plan.md`](../../docs/specs/001-dynamic-production-configuration/plan.md) | **Implementation Plan: Production Configuration & Dynamic Endpoint Hardening** | Make SupremeAI's production configuration deployment-agnostic by establishing one |
| 198 | [`docs/specs/001-dynamic-production-configuration/quickstart.md`](../../docs/specs/001-dynamic-production-configuration/quickstart.md) | **Quickstart — Validation Drills** | Feature: 001-dynamic-production-configuration · Date: 2026-08-29 |
| 199 | [`docs/specs/001-dynamic-production-configuration/research.md`](../../docs/specs/001-dynamic-production-configuration/research.md) | **Phase 0 — Research & Decisions** | Feature: 001-dynamic-production-configuration · Date: 2026-08-29 |
| 200 | [`docs/specs/001-dynamic-production-configuration/spec.md`](../../docs/specs/001-dynamic-production-configuration/spec.md) | **Feature Specification: Production Configuration & Dynamic Endpoint Hardening** | Make SupremeAI production configuration deployment-agnostic. Users and admins must be able to use the correct backend without hardcoded deployment URLs in ap... |
| 201 | [`docs/specs/001-dynamic-production-configuration/tasks.md`](../../docs/specs/001-dynamic-production-configuration/tasks.md) | **Tasks: 001-dynamic-production-configuration** | System documentation and operational guidance file. |
| 202 | [`docs/specs/001-dynamic-production-configuration/verification.md`](../../docs/specs/001-dynamic-production-configuration/verification.md) | **Verification Evidence: 001-dynamic-production-configuration** | python ops/ci/check_hardcoded_deployment_config.py |
| 203 | [`docs/specs/002-policy-driven-web-crawler/contracts/python-interface.md`](../../docs/specs/002-policy-driven-web-crawler/contracts/python-interface.md) | **Python Interface Contracts: `backend/scout/`** | class CrawlRequest(BaseModel): |
| 204 | [`docs/specs/002-policy-driven-web-crawler/data-model.md`](../../docs/specs/002-policy-driven-web-crawler/data-model.md) | **Data Model: Policy-Driven Web Crawler Upgrade** | Defines the boundary, limits, and pacing rules for all crawling within a tenant workspace. |
| 205 | [`docs/specs/002-policy-driven-web-crawler/plan.md`](../../docs/specs/002-policy-driven-web-crawler/plan.md) | **Implementation Plan: Policy-Driven Web Crawler Upgrade** | Upgrade `backend/scout/` from a minimal 14-line stub and single-page fetcher into a robust, policy-driven web crawler: |
| 206 | [`docs/specs/002-policy-driven-web-crawler/quickstart.md`](../../docs/specs/002-policy-driven-web-crawler/quickstart.md) | **Quickstart Validation Guide: Policy-Driven Web Crawler** | Run the dedicated test suite for the crawler components: |
| 207 | [`docs/specs/002-policy-driven-web-crawler/research.md`](../../docs/specs/002-policy-driven-web-crawler/research.md) | **Research & Architecture Decisions: Policy-Driven Web Crawler Upgrade** | Store `CrawlPolicy`, `DomainRule`, and `CrawlHistory` using PostgreSQL (via the existing SQLAlchemy 2.0 async session and tenant models in `backend/database/... |
| 208 | [`docs/specs/002-policy-driven-web-crawler/spec.md`](../../docs/specs/002-policy-driven-web-crawler/spec.md) | **Feature Specification: Policy-Driven Web Crawler Upgrade** | Upgrade the existing web-crawling capability (currently a minimal stub plus a single-page fetcher) into a policy-driven crawler: operator-configurable crawl ... |
| 209 | [`docs/specs/002-policy-driven-web-crawler/tasks.md`](../../docs/specs/002-policy-driven-web-crawler/tasks.md) | **Tasks: Policy-Driven Web Crawler Upgrade** | System documentation and operational guidance file. |

## infra

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 210 | [`infra/cloudflare-kaggle-shadow/README.md`](../../infra/cloudflare-kaggle-shadow/README.md) | **SupremeAI Kaggle 24/7 Shadow Node (Cloudflare Worker)** | This Cloudflare Worker automates 24/7 rotation across up to 6 Kaggle accounts using Kaggle's REST API and acts as a permanent reverse-proxy URL for the activ... |
| 211 | [`infra/hf-tiny-brain-space/README.md`](../../infra/hf-tiny-brain-space/README.md) | **SupremeAI Tiny Brain + Hybrid Top AI Detector** | title: SupremeAI Tiny Brain |
| 212 | [`infra/mcp-control-plane/PROVIDER_NEUTRAL_CONNECTIONS.md`](../../infra/mcp-control-plane/PROVIDER_NEUTRAL_CONNECTIONS.md) | **Provider-neutral MCP connections** | SupremeAI exposes one provider-neutral MCP endpoint. Customers may connect any MCP-compatible AI client; the server does not assume Claude, Cursor, or a spec... |
| 213 | [`infra/mcp-control-plane/docs/BRIDGE_INTAKE.md`](../../infra/mcp-control-plane/docs/BRIDGE_INTAKE.md) | **Event-Driven Bridge Intake (#69)** | Webhook → workflow-dispatch wake-up path that replaces high-frequency **polling** |
| 214 | [`infra/mcp-control-plane/docs/FEDERATION.md`](../../infra/mcp-control-plane/docs/FEDERATION.md) | **MCP Federation Contract** | The control tower federates tenant-approved MCP servers without exposing their credentials to callers. |
| 215 | [`infra/mcp-control-plane/docs/REDIS_QUOTA_PREEMPTIVE_ROTATION.md`](../../infra/mcp-control-plane/docs/REDIS_QUOTA_PREEMPTIVE_ROTATION.md) | **Redis Quota — Preemptive Rotation & Command-Burn Reduction (#646)** | monthly command ceiling. Reactive-only rotation (#26/#2613) still let the one |
| 216 | [`infra/mcp-control-plane/docs/TOOL-EXPOSURE.md`](../../infra/mcp-control-plane/docs/TOOL-EXPOSURE.md) | **Tool Exposure Policy — Capability Registry vs Client-Visible Tool Surface** | The tower registers ~90 internal tools, and the MCP SDK's default `tools/list` |
| 217 | [`infra/monitoring/prometheus/secrets/README.md`](../../infra/monitoring/prometheus/secrets/README.md) | **Prometheus scrape token for the admin-gated metrics endpoint** | The backend exposes Prometheus metrics at `GET /api/admin/metrics`, which is |
| 218 | [`infra/tiny-brain-distill/README.md`](../../infra/tiny-brain-distill/README.md) | **tiny-brain-distill — Problem-Solving Trace Dataset → SFT/LoRA (issue #4, ladder step 4)** | F2 experience writer (#2530 → #2527 → #2514 F2) যে schema-তে turn outcomes লেখে, |
| 219 | [`infra/tiny-brain-security-lane/README.md`](../../infra/tiny-brain-security-lane/README.md) | **tiny-brain-security-lane — Security / Anti-Hacking Officer training lane** | python infra/tiny-brain-security-lane/make_security_seed_traces.py |

## ops

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 220 | [`ops/ops/_INDEX.md`](../../ops/ops/_INDEX.md) | **ops/ — Script Index (AUTO-GENERATED)** | Hand-curated sections live inside `<!-- hand:Name -->` … `<!-- /hand:Name -->` blocks |

## public-mirror

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 221 | [`public-mirror/.github/pull_request_template.md`](../../public-mirror/.github/pull_request_template.md) | **What changed** | <!-- One or two sentences. Link the issue if there is one. --> |
| 222 | [`public-mirror/ADMIN_DASHBOARD.md`](../../public-mirror/ADMIN_DASHBOARD.md) | **SupremeAI Desktop Admin Console** | The desktop console is currently **platform-owner-only and read-only**. It displays the existing service health map and tenant usage overview. There are no c... |
| 223 | [`public-mirror/AGENTS.md`](../../public-mirror/AGENTS.md) | **SupremeAI — AGENTS.md (Universal Operating Constitution & Agent Bootstrap — Unified v3.1)** | <!-- GENERATED FILE — DO NOT EDIT BY HAND --> |
| 224 | [`public-mirror/CI-REVIEW-2026-11-23-bn.md`](../../public-mirror/CI-REVIEW-2026-11-23-bn.md) | **🔍 SupremeAI — দুই রেপোর GitHub Actions অডিট রিপোর্ট** | System documentation and operational guidance file. |
| 225 | [`public-mirror/CONTRIBUTING.md`](../../public-mirror/CONTRIBUTING.md) | **Contributing to SupremeAI Studio** | স্বাগতম! SupremeAI ওপেন সোর্স প্রজেক্টে অবদান রাখার জন্য আপনাকে ধন্যবাদ। |
| 226 | [`public-mirror/FEATURE_ANALYSIS.md`](../../public-mirror/FEATURE_ANALYSIS.md) | **SupremeAI Studio — Full Feature Analysis (কোড-ভিত্তিক)** | System documentation and operational guidance file. |
| 227 | [`public-mirror/MONOREPO_ARCHITECTURE.md`](../../public-mirror/MONOREPO_ARCHITECTURE.md) | **SupremeAI Studio — Unified Single-Source Architecture (Web + Desktop + Android + VS Code)** | All four SupremeAI surfaces (**Web**, **Windows Desktop**, **Android APK**, and **VS Code Extension**) share one repository and release pipeline (`packages/c... |
| 228 | [`public-mirror/README.md`](../../public-mirror/README.md) | **SupremeAI Studio** | SupremeAI Studio shares a React and TypeScript frontend across the web app, Tauri desktop app, and Tauri Android app. The local web server uses Express and V... |
| 229 | [`public-mirror/SECURITY.md`](../../public-mirror/SECURITY.md) | **Security Policy** | আমরা সিকিউরিটিকে সর্বোচ্চ গুরুত্ব দিই। কোনো নিরাপত্তা ত্রুটি বা ভালনারেবিলিটি শনাক্ত হলে অনুগ্রহ করে পাবলিক GitHub Issue না খুলে সরাসরি আমাদের সিকিউরিটি টিমক... |
| 230 | [`public-mirror/TASK_LIST_SUPREMEAI_PUBLIC.md`](../../public-mirror/TASK_LIST_SUPREMEAI_PUBLIC.md) | **SupremeAI Public — `supremeai-public` (ফ্রন্টএন্ড) কাজ তালিকা** | System documentation and operational guidance file. |
| 231 | [`public-mirror/docs/ADMIN-DATA-HONESTY.md`](../../public-mirror/docs/ADMIN-DATA-HONESTY.md) | **Admin কনসোল — ডেটা-উৎসের সত্যতা (Audit + Fix)** | প্ল্যান ছিল "admin ভিউতে DEMO ব্যাজ বসানো"। কিন্তু অডিট করতে গিয়ে দেখা গেল |
| 232 | [`public-mirror/docs/ANDROID-RELEASE-SIGNING.md`](../../public-mirror/docs/ANDROID-RELEASE-SIGNING.md) | **Android Release Signing (APK)** | keytool -genkeypair -v -keystore supremeai-release.keystore -alias supremeai \ |
| 233 | [`public-mirror/docs/CORRECTION-TOWER-AND-FREE-TIER.md`](../../public-mirror/docs/CORRECTION-TOWER-AND-FREE-TIER.md) | **সংশোধনী — Tower push সক্ষমতা ও Render free-tier গণিত** | আপনি দুটি নির্দিষ্ট দাবি দিয়ে আমার দুটি সিদ্ধান্ত চ্যালেঞ্জ করেছিলেন। **দুটোই যাচাই করেছি। |
| 234 | [`public-mirror/docs/CROSS-REPO-VERIFICATION.md`](../../public-mirror/docs/CROSS-REPO-VERIFICATION.md) | **Cross-Repo Contract & Schema Verification** | Automated schema and contract verification between **`Supremeai-bd/supremeai-public`** (`packages/contracts/`) and **`Supremeai-bd/supremeai`** (`api-schemas... |
| 235 | [`public-mirror/docs/DEPENDABOT-STRATEGY.md`](../../public-mirror/docs/DEPENDABOT-STRATEGY.md) | **Dependabot — কীভাবে "smarter" হলো (ও কেন)** | GitHub-এর অফিসিয়াল ডকুমেন্টেশন যাচাই করে পাওয়া গেল: |
| 236 | [`public-mirror/docs/FREE-TIER-TEXTBOOK-STRATEGY.md`](../../public-mirror/docs/FREE-TIER-TEXTBOOK-STRATEGY.md) | **SupremeAI — "Textbook Free-Tier Project" ব্যবস্থাপত্র** | Tower নিজেই বলছে `total: 25 services`। কিন্তু Render free tier-এর নিয়ম: |
| 237 | [`public-mirror/docs/HONO_MIGRATION.md`](../../public-mirror/docs/HONO_MIGRATION.md) | **এক ব্যাকএন্ড — Hono মাইগ্রেশন (অডিট-প্ল্যান ২.১, সপ্তাহ ৩–৪)** | একই API দুই জায়গায় আলাদা করে লেখা ছিল: |
| 238 | [`public-mirror/docs/LOCAL-DEV-ARCHITECTURE.md`](../../public-mirror/docs/LOCAL-DEV-ARCHITECTURE.md) | **Local Dev & Security Architecture** | This guide maps the moving pieces of **SupremeAI Studio** (`supremeai-public`) so contributors can run, debug, and test every surface locally with parity to ... |
| 239 | [`public-mirror/docs/MCP-TOWER-PUSH-CAPABILITY.md`](../../public-mirror/docs/MCP-TOWER-PUSH-CAPABILITY.md) | **MCP Tower দিয়ে `supremeai`→`supremeai-public` push করা যায় কি?** | ইচ্ছাকৃতভাবে। কিন্তু এটা ব্যর্থতা নয়: Tower ইতিমধ্যেই আপনার সমস্যার **অর্ধেক** |
| 240 | [`public-mirror/docs/PHASE-0-TO-1-PLAN.md`](../../public-mirror/docs/PHASE-0-TO-1-PLAN.md) | **Phase 0 → Phase 1 plan (as of 2026-12-09)** | This document turns the readiness audit (`docs/reviews/2026-12-09-capability-readiness-and-composition-audit.md`) |
| 241 | [`public-mirror/docs/SERVER_TS_SPLIT_PLAN.md`](../../public-mirror/docs/SERVER_TS_SPLIT_PLAN.md) | **Splitting `server.ts` — group map, method and current status** | and the Android WebView bridge. Previously **11,782 lines** with **149 inline |
| 242 | [`public-mirror/docs/WIRING_AUDIT_GITDIAGRAM.md`](../../public-mirror/docs/WIRING_AUDIT_GITDIAGRAM.md) | **GitDiagram wiring audit — SupremeAI Public (2026-11-21)** | GitDiagram renders `src/**` static imports. It correctly infers the static |
| 243 | [`public-mirror/docs/audit/2026-12-12-open-issue-lifecycle-audit.md`](../../public-mirror/docs/audit/2026-12-12-open-issue-lifecycle-audit.md) | **Open-Issue Lifecycle Audit & Verified Closure Queue** | The first authorized close attempt on Core #2197 failed through both supported GitHub paths: |
| 244 | [`public-mirror/docs/audit/2026-12-12-studio-public-canonical-folder-migration-plan.md`](../../public-mirror/docs/audit/2026-12-12-studio-public-canonical-folder-migration-plan.md) | **SupremeAI ↔ supremeai-public: Multi-Client Canonical Folder, Fixed-Branch PR Sync ও Clean-History পরিকল্পনা (v2.2)** | তবে সফলতার সাতটি শর্ত: |
| 245 | [`public-mirror/docs/audit/2026-12-12-universal-team-messenger-design-review.md`](../../public-mirror/docs/audit/2026-12-12-universal-team-messenger-design-review.md) | **Universal Messenger: Team Create, Secure Invite Code ও Mini Games — Plan Validation + Technical Design** | ফিচারটা করা **যুক্তিসঙ্গত ও মূল্যবান**, তবে পূর্বের পরিকল্পনাটি সরাসরি implementation-এর জন্য প্রস্তুত নয়। মূল ভিত্তি (roster + team room + chat RPC + UI) আ... |
| 246 | [`public-mirror/docs/audit/2026-12-12-whole-project-reality-security-audit.md`](../../public-mirror/docs/audit/2026-12-12-whole-project-reality-security-audit.md) | **SupremeAI সম্পূর্ণ প্রকল্পের Reality, Security, Durability ও Verification Audit** | System documentation and operational guidance file. |
| 247 | [`public-mirror/docs/audit/2026-12-13-open-issue-lifecycle-reaudit.md`](../../public-mirror/docs/audit/2026-12-13-open-issue-lifecycle-reaudit.md) | **Open-Issue Lifecycle Re-audit — Current Codebase & Mutation Queue** | Although repository metadata reports `admin: true`, the active Arena integration credential lacks effective issue-write access: |
| 248 | [`public-mirror/docs/audit/2026-12-13-unified-pipeline-runtime-reduction-runbook.md`](../../public-mirror/docs/audit/2026-12-13-unified-pipeline-runtime-reduction-runbook.md) | **SupremeAI `unified-pipeline` Runtime, Runner-Minute ও Private-Billing Reduction Runbook (v1.0)** | 1. **শুধু test দ্রুত করলে Private Actions budget মেটে না।** Frozen 24-hour reconstruction-এ completed GitHub-hosted Linux execution ছিল **1,537.0 actual runn... |
| 249 | [`public-mirror/docs/reviews/2026-12-03-issue-1064-correction-receipt.md`](../../public-mirror/docs/reviews/2026-12-03-issue-1064-correction-receipt.md) | **Correction Receipt — Issue #1064 (P1, supremeai-public; #1189-এর মিরর) — #1057/#1058 সংশোধন ও ইস্যু-লাইফসাইকেল ফাঁক বন্ধ** | এই রিসিট সেই লুপটি ভাঙার প্রথম লাইভ-প্রদর্শন: **`github_comment_issue` দিয়ে পুরোনো ইস্যুতে সংশোধন পোস্ট করা গেল** — নতুন ইস্যু-ভাঙন ছাড়াই। |
| 250 | [`public-mirror/docs/reviews/2026-12-09-capability-readiness-and-composition-audit.md`](../../public-mirror/docs/reviews/2026-12-09-capability-readiness-and-composition-audit.md) | **Capability Readiness & Composition Audit — 2026-12-09** | This document exists to stop the gap between _what the product says it does_ and _what the code actually does_ from being invisible. It was produced after tw... |
| 251 | [`public-mirror/docs/reviews/AUTH_AUTHORIZATION_TENANT_ISOLATION_EVIDENCE.md`](../../public-mirror/docs/reviews/AUTH_AUTHORIZATION_TENANT_ISOLATION_EVIDENCE.md) | **Auth, authorization, and tenant-isolation evidence matrix (#923)** | System documentation and operational guidance file. |
| 252 | [`public-mirror/examples/webhook-verification/README.md`](../../public-mirror/examples/webhook-verification/README.md) | **SupremeAI Webhook Verification & Inbound Stealth Ingest (`K2.1` / `K2.2`)** | Zero-dependency Python 3 reference verifier and producer demo for [`packages/contracts/webhook-ingest.schema.json`](../../packages/contracts/webhook-ingest.s... |
| 253 | [`public-mirror/packages/vscode-agent-monitor/AGENTS.md`](../../public-mirror/packages/vscode-agent-monitor/AGENTS.md) | **SupremeAI `vscode/` — Canonical Constitution Pointer** | <!-- GENERATED POINTER — DO NOT EDIT BY HAND --> |
| 254 | [`public-mirror/packages/vscode-agent-monitor/README.md`](../../public-mirror/packages/vscode-agent-monitor/README.md) | **VS Code client references** | This directory holds client examples and compatibility reference material. The |
| 255 | [`public-mirror/packages/vscode-extension/README.md`](../../public-mirror/packages/vscode-extension/README.md) | **SupremeAI VS Code Extension (`packages/vscode-extension`)** | Unified VS Code `.vsix` extension inside the `Supremeai-bd/supremeai-public` single-source repository. |
| 256 | [`public-mirror/src/evals/answerQuality/README.md`](../../public-mirror/src/evals/answerQuality/README.md) | **Answer-quality evaluation — held-out v1** | This is the first **answer task-success** instrument. It is deliberately separate from |
| 257 | [`public-mirror/src/evals/budget/BUDGET.md`](../../public-mirror/src/evals/budget/BUDGET.md) | **Phase-0 budget sheet** | usage ledger, no invoice, no provider price list, and no spend counter. Any dollar figure for |
| 258 | [`public-mirror/src/evals/data/DATA_READINESS.md`](../../public-mirror/src/evals/data/DATA_READINESS.md) | **Phase-0 data readiness** | Verified by reading this repository on 2026-12-09. Every claim below is a command you can |
| 259 | [`public-mirror/src/evals/routing/BASELINE.md`](../../public-mirror/src/evals/routing/BASELINE.md) | **Phase-0 routing baseline — what is measured, and what it is worth** | Two independent sets. `held-out-v7` was run once and never tuned against — it still reads 66.7% |

## skills

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 260 | [`skills/ai-knowledge-acquisition/SKILL.md`](../../skills/ai-knowledge-acquisition/SKILL.md) | **AI Knowledge Acquisition, Understanding & Learning** | Collect, compare, verify and store knowledge from other AI models and agents (ChatGPT, Claude, Gemini, DeepSeek, Grok, SupremeAI agents) as structured, prove... |
| 261 | [`skills/ai-knowledge-acquisition/references/conflict-and-trust.md`](../../skills/ai-knowledge-acquisition/references/conflict-and-trust.md) | **Comparing sources, resolving conflicts, assigning trust** | Three AIs repeating one unsupported claim is still one unsupported claim. |
| 262 | [`skills/ai-knowledge-acquisition/references/decision-and-human-context.md`](../../skills/ai-knowledge-acquisition/references/decision-and-human-context.md) | **Decision reasoning and human context (use only when knowledge will drive an action)** | Scale effort to risk and reversibility. A routine, reversible, low-risk action needs one line of reasoning. Do not invent arguments for both sides when evide... |
| 263 | [`skills/ai-knowledge-acquisition/references/elicitation-protocol.md`](../../skills/ai-knowledge-acquisition/references/elicitation-protocol.md) | **Elicitation protocol (asking other AIs)** | Question: {question} |
| 264 | [`skills/ai-knowledge-acquisition/references/storage-routing.md`](../../skills/ai-knowledge-acquisition/references/storage-routing.md) | **Storage routing (verify before use)** | Never assume a tool works. Probe with a read-only call first and report the real result. A tool that is listed but returns an error is **unavailable**. |
| 265 | [`skills/autonomous-developer/SKILL.md`](../../skills/autonomous-developer/SKILL.md) | **Autonomous Developer** | Implement a narrowly scoped task safely with smallest suitable change, tests, and rollback approach. |
| 266 | [`skills/ci-self-healing/SKILL.md`](../../skills/ci-self-healing/SKILL.md) | **CI Failure & Self-Healing** | Diagnose failing builds and tests, search prior incidents, propose or implement a safe fix, and rerun verification. |
| 267 | [`skills/cost-resource-optimizer/SKILL.md`](../../skills/cost-resource-optimizer/SKILL.md) | **Cost & Resource Optimizer** | Measure resource consumption, latency, failures, and provider cost; recommend evidence-based simplification. |
| 268 | [`skills/documentation-contract-keeper/SKILL.md`](../../skills/documentation-contract-keeper/SKILL.md) | **Documentation & API Contract Keeper** | Update docs, schemas, examples, and integration contracts when implementation changes. |
| 269 | [`skills/mcp-tower-operator/SKILL.md`](../../skills/mcp-tower-operator/SKILL.md) | **MCP Tower Operator** | Discover and operate approved tools and services through capability contracts. |
| 270 | [`skills/provider-pool-failover/SKILL.md`](../../skills/provider-pool-failover/SKILL.md) | **Provider Pool & Failover** | Give agents a stable logical capability while infrastructure selects a healthy configured account/provider. |
| 271 | [`skills/repository-auditor/SKILL.md`](../../skills/repository-auditor/SKILL.md) | **Repository Auditor & Ecosystem Scout** | Inspect repositories and connected project components, discover actionable risks and opportunities, and create evidence-backed findings. Read-only by default. |
| 272 | [`skills/security-secret-hygiene/SKILL.md`](../../skills/security-secret-hygiene/SKILL.md) | **Security & Secret Hygiene** | Detect exposed credentials, unsafe configuration, overbroad permissions, and risky changes. |
| 273 | [`skills/task-planner-scope-manager/SKILL.md`](../../skills/task-planner-scope-manager/SKILL.md) | **Task Planner & Scope Manager** | Break a task into small verifiable steps, select skills and tools, define acceptance criteria, and stop when scope is exceeded. |
| 274 | [`skills/universal-ai-web-bridge/SKILL.md`](../../skills/universal-ai-web-bridge/SKILL.md) | **Universal AI Web Bridge** | Send prompts to an AI web interface through an authorized browser session and retrieve replies. |
| 275 | [`skills/verification-guardian/SKILL.md`](../../skills/verification-guardian/SKILL.md) | **Verification & Release Guardian** | Independently verify changes before merge or release (scope, tests, regression, security, secrets, rollback). |
| 276 | [`skills/visual-generation/SKILL.md`](../../skills/visual-generation/SKILL.md) | **Visual Generation (Zero-Cost Code-to-Image)** | Convert any user image/visual requirement into a zero-cost JSON Scene Recipe (code-to-image via the Tiny AI Brain) and render it as SVG/HTML/PNG — no paid im... |

## tests

| # | File Path / Name | Title / Header | Purpose & Summary |
| :--- | :--- | :--- | :--- |
| 277 | [`tests/specs/ci/README.md`](../../tests/specs/ci/README.md) | **CI pipeline: Python executable specs** | They moved here from `ops/ci/` in dead-code audit batch 12 (#892) because no workflow, hook or module runs them. The live counterparts are: |
| 278 | [`tests/specs/tower/README.md`](../../tests/specs/tower/README.md) | **MCP Tower: Python executable specs** | These are **test oracles, not production code**. The real implementation is the TypeScript MCP Tower in `infra/mcp-control-plane/`. Each file pins one contra... |


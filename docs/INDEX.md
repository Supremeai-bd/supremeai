# SupremeAI Documentation Index & Archive SSOT

## 🧭 Living Backlog (SSOT — 2026-11-26)

> বাংলা মন্তব্য: এই টেবিলই একমাত্র "current" ব্যাকলগ — নিচের পুরনো plan/audit ডকগুলো ARCHIVED
> হিসেবে চিহ্নিত (audit B6)। স্টেটাস এখানে আপডেট হবে; পুরনো ফাইলের কনটেন্ট ইতিহাস হিসেবে রাখা।

| Item | বিবরণ | স্টেটাস | SSOT ref |
|------|--------|---------|----------|
| M01–M07 | MASTER_SIMPLIFICATION_PLAN আইটেম (rate-limit census, memory SSOT, guard registry…) | **tracked** | `docs/MASTER_SIMPLIFICATION_PLAN.md` (ARCHIVED banner দেখো) |
| B1–B8 | 2026-11-26 ডিপ অডিট — de-over-engineering (guard registry, workflow split, health canonical…) | **tracked** | GitHub issue (audit backlog) |
| A1–A7 | Smart automation (session_boot, auto_doctor wire, tracker freshness) | **partial live** | `scripts/agents/session_boot.sh`, `.github/workflows/unified-pipeline.yml`, `scripts/ci/tracker_freshness.py` |
| D1–D6 | 2026-11-28 ডিপ সিস্টেম অডিট — chat-path wiring: parallel web+url context fetch, `/capabilities/execute` → core orchestrator relay, Capability Reality Matrix refresh, URL-open (#972) | **live** (অবশিষ্ট: OA-005/OA-006) | `docs/DEEP_AUDIT_2026-11-28.md` + Owner Action Queue (#966) |
| T0–T5 | Stateful actions (@Phone/@Mail, contacts.resolve, deterministic Disambiguation Gate, Universal Inbox backend, APK bridge) — মাঠ-যাচাই: ১৩টি .tsx ফাইল monorepo-তে নেই, কিন্তু governed tool loop + HITL resume-token ফাউন্ডেশন live | **T0–T4 live** (T3: R2 send bridge; T4: inbox registry+routes); **T5 চলমান** — monorepo sync contract live (`core/services/devices/` + `/api/v1/devices/*`), APK shell = supremeai-public-এ tauri android init (owner-নিশ্চিত পথ, OA-007) | `docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md` + OA-007 |

---

This repository (`Supremeai-bd/supremeai`) maintains an ultra-light, active documentation footprint. Historical planning documents, legacy audits, satellite mirrors, and ephemeral agent run receipts are archived in the dedicated cold-storage archive repository.

---

## 🗄️ Historical Archive Repository

All archived documentation is preserved with full git history in:
👉 **[Supremeai-bd/supremeai-archive](https://github.com/Supremeai-bd/supremeai-archive)**

### What lives in `supremeai-archive`:
- **Historical Worklogs & Transits:** `docs/bridge/` (Agent execution receipts and bridge orders)
- **Historical ADRs & Audits:** `adrs/`, `docs/reports/`, `docs/audit_reports/`
- **Legacy Roadmaps & Plans:** `docs/plans/`, `legacy-specs/`, `roadmap-snapshots/` (e.g. `FRONTEND_PERFECTION_PLAN.md`, `SOCIAL_MEDIA_AUTOMATION_PLAN.md`, `SUPREMEAI_DESKTOP_ANDROID_PLAN.md`, `ARCHITECTURAL_COMPARISON_AND_ADOPTION_BLUEPRINT.md`)
- **Retired Satellite Snapshots:** `satellites/` (`supremeai-core`, `supremeai-api`, `supremeai-browser`, `supremeai-vscode`)
- **Blueprints & Research:** `docs/research/`

---

## 📚 Active Monorepo Documentation (SSOT)

The active documents in this repository govern live production operations, architecture, and autonomous agent loops. The simplification plan records the reviewed local baseline, verified findings, open operational questions and a phased, evidence-led backlog; it does not claim the whole suite or production services passed verification.

| Document | Purpose |
|---|---|
| [`AGENTS.md`](../AGENTS.md) | Universal Agent Constitution & the 5 Universal Invariants |
| [`docs/AGENT_OPERATING_SYSTEM.md`](AGENT_OPERATING_SYSTEM.md) | Multi-Agent Operating System & verification ladder |
| [`docs/AGENT_LOOP_SPEC.md`](AGENT_LOOP_SPEC.md) | Continuous loop contract and dispatch roles |
| [`docs/AUTONOMY_LOOP_CONTRACT.md`](AUTONOMY_LOOP_CONTRACT.md) | Autonomy invariants and permission rules |
| [`docs/LOOP_ALIGNMENT.md`](LOOP_ALIGNMENT.md) | Agent loop alignment and task claiming SSOT |
| [`docs/AUTH_AUTHORIZATION_SSOT.md`](AUTH_AUTHORIZATION_SSOT.md) | Authentication & authorization SSOT — DB-driven name/credential auth, role-tool authority, admin-panel CRUD, hard-cut overlap rule |
| [`docs/ECOSYSTEM_MAP.md`](../ECOSYSTEM_MAP.md) | Complete capability and architectural ecosystem map |
| [`docs/CAPABILITY_REALITY_MATRIX.md`](CAPABILITY_REALITY_MATRIX.md) | What a user can actually ask for today vs. what is only advertised — chat, voice, browser automation, scraping |
| [`docs/architecture/TINY_BRAIN_PROBLEM_SOLVING_CONTROLLER.md`](architecture/TINY_BRAIN_PROBLEM_SOLVING_CONTROLLER.md) | Tiny Brain’s goal-centered, capability-discovering, adaptive, outcome-verified controller architecture and governed learning boundary |
| [`docs/specs/`](specs/) | Active feature specifications (Spec-Driven Development) |
| [`.agents/`](../.agents/) | Executable agent skills, workflows, and prompts |
| [`docs/agents/BRIDGE_WAF_SIGNATURES.md`](agents/BRIDGE_WAF_SIGNATURES.md) | Tower-WAF payload families that make a file unpushable via the bridge, plus the fragment workaround (#1197) |
| [`docs/HONESTY_FEATURE_PARITY.md`](HONESTY_FEATURE_PARITY.md) | Honesty-feature parity ownership table — gateway-only (F1–F4 Brain adapters) vs core-only (curriculum/recall/i18n) surfaces with file:line anchors and drift-prevention rules (F6 #2547 R2, V4 mitigation) |

## Project simplification

- [Master Simplification & Quality Plan](MASTER_SIMPLIFICATION_PLAN.md) — final implementation roadmap, decision gates, and the single M01–M07 queue.
- [Earlier repo audit (বাংলা)](PROJECT_SIMPLIFICATION_MASTER_PLAN.md) — supporting inventory, wiring, and checks for the `aa11e0b` snapshot.
- [Repo health audit — 2026-12-09 (বাংলা)](REPO_HEALTH_AUDIT_2026-12-09.md) — কী আছে কিন্তু ঠিকভাবে কাজ করে না / ভবিষ্যতে ভাঙবে: lock↔Docker ডিপ-ফাঁক (P0-১), নীরব রাউটার-ড্রপ (P0-৩), nightly ৪ রাত লাল (P0-৪), স্টেল known-red baseline (P0-৫)। প্রতিটি দাবির সাথে যাচাই-কমান্ড।


# Capability Reality Matrix

> **What a user can actually ask SupremeAI to do today, and what only sounds possible.**
> Verified against the code at `main` @ `99420d4` + `arena/a538bdfb-supremeai` @ `dae5c1b` on 2026-11-28.
> Path references remapped to the post-#2567 reorg layout (`apps/core`, `apps/gateway`, `apps/browser`) on 2026-12-21 — original `core/`, `gateway/`, `browser/` paths no longer exist at those roots.
> Every row names the file that answers the request, so a claim can be re-checked instead of trusted.

This document exists because three surfaces describe capabilities differently:
the chat gateway (`apps/gateway/service/app.py`), the voice socket
(`apps/core/api/routes/websocket_voice.py`) and the browser automation API
(`apps/core/api/routes/browser/_automation.py`). Nothing previously said, in one place,
which of them can *do* the thing rather than *talk about* it.

**The one-line summary (2026-12-07 revision):** SupremeAI is a chat-relay + scraper/browser-
automation platform **plus a governed ReAct agent loop** (`core.tool_loop` + `AgentChatLoop`):
the *plain chat relay* (`/v1/chat/completions`) relays client-side `tools`/`tool_calls` in full
(OpenAI semantics) and — since 2026-12-07 — runs a **bounded tool loop** over an allowlisted R0
registry: **opt-in** (`execute_tools: true`) **or auto-mode, which is ON by default** for factual
questions (kill-switch `SUPREMEAI_AUTO_TOOLS=0`); Studio normal chat (`/api/v1/stream/chat`) uses
the same engine, so it runs the loop too (#2166, 2026-12-13); the governed
agent surface (`POST /api/agent/chat`, relayed at `/api/v1/agent/chat`, and `/ws/voice`)
can — inside three gates (flag → registry → MCP policy), with irreversible actions held for
human approval. See `docs/STATEFUL_ACTIONS_PLAN_2026-11-28.md`.

---

## 1. Works today

| Surface | What really happens | Evidence |
|---|---|---|
| **Chat (Studio / OpenAI-compatible)** | `/v1/chat/completions` streams real text through the stealth relay or a configured admin API slot. History persists per user/conversation. Guests and registered users both chat. **Client-side `tools`/`tool_calls` relay in full (OpenAI semantics); a bounded server-side loop over allowlisted R0 tools (`web_search`, `open_url`) runs on explicit `execute_tools: true` OR in auto-mode — which is ON by default when the last user message is a factual question (`web_grounding.classify_query == 'factual'`); kill-switch `SUPREMEAI_AUTO_TOOLS=0`, greetings/chat/creative never auto. Budget: 3 iterations, 4 calls/turn, 12 s per call. Nothing outside the allowlist ever executes (`apps/gateway/service/chat_tool_loop.py`, 2026-12-07; auto-mode verified for Studio `/api/v1/stream/chat` by #2166, 2026-12-13).** | `apps/gateway/service/app.py` (`_execute_chat_completion`) |
| **Governed agent loop (API + voice)** | `POST /api/agent/chat` (core) and `/ws/voice` run the governed ReAct loop: OpenAI-style tool calls from `core.agent_tool_specs` executed by `core.tool_loop` behind three gates (flag → registry → MCP policy). Read tools (browser_open/inspect/screenshot) are R0; state-changing (click/fill/execute_python_code) are R2 = HITL approval. Gateway relays at `/api/v1/agent/chat`. Voice frames carry `simulated: False` (pinned by test). | `apps/core/tool_loop.py`, `apps/core/agent_chat_loop.py`, `apps/core/agent_tool_specs.py`, `apps/core/api/routes/websocket_voice.py` |
| **Contacts resolution (governed tool, T1)** | `contacts_resolve` resolves a person reference (name or relationship alias — `mom` ↔ আম্মু/মা/amu) against the contacts store via a deterministic alias graph + resolver; returns candidates + endpoints + whether a disambiguation choice is needed (LLM never guesses). R1 auto-allow; fleet-flag gated; `@Phone/@Mail/@Inbox` mentions strip deterministically in `AgentChatLoop` and surface as meta hints. | `apps/core/services/contacts/`, `apps/core/tools/agent_tools.py`, `apps/core/mcp_policy.py`, `tests/test_contacts_t1.py` |
| **Web-grounded answering (chat, automatic)** | Fresh-info questions (BN/Banglish/EN keyword detect) trigger the SSOT `core.search.web_search`; results land ONLY in the untrusted user-role context block; citation rule forbids invented URLs. Fail-open + `SUPREMEAI_WEB_GROUNDING=0` kill-switch. | `apps/gateway/service/web_grounding.py`, `tests/test_web_grounding.py` |
| **URL opening (chat, user-shared links)** | Any message with an http(s) link: the gateway fetches the real page via the SSRF-safe scraper (redirect re-validation) and hands title/text/links to the model as untrusted context; honest "page could not be opened" when blocked. Fail-open + `SUPREMEAI_URL_OPEN=0` kill-switch. | `apps/gateway/service/url_open.py`, `tests/test_url_open.py` |
| **Speech-to-text** | Real cascade: Groq Whisper → OpenAI → Gemini → HuggingFace, with an honest `unavailable` status when no key exists. | `apps/core/services/voice_service.py::speech_to_text` |
| **Text-to-speech** | Real: edge-tts → ElevenLabs. | `apps/core/services/voice_service.py::text_to_speech` |
| **Browser automation (logged-in user)** | Create an isolated, owner-scoped Playwright session; `navigate / click / fill / type / screenshot / content / extract / back / forward / reload`; owner pause/resume; cookie+localStorage vault sync; HITL admin takeover. **The user drives it from the browser UI or the API** — not from chat. | `apps/core/api/routes/browser/_automation.py`, `apps/core/tools/browser/session_manager.py` |
| **Scraping (admin/tenant)** | `/api/v1/scrape`, `/api/v1/browse`, `/api/v1/recipe` behind admin JWT with a per-process semaphore; core proxy routes with a 1 h cache; the standalone browser service exposes `/scrape`, `/browse`, `/recipe` behind a shared webhook secret with per-hop SSRF checks. | `apps/core/api/routes/browser/_scraping.py`, `apps/browser/main.py`, `apps/browser/web_scraper.py` |
| **Deep research** | Multi-step research over SSE — **only** when the tenant has an active CrawlPolicy *and* a scout key. Otherwise it returns an honest empty result. | `apps/core/api/routes/deep_research.py` |
| **Telegram bot** | `#gemini`, `/spark`, `!gemini` triggers answer questions (chunked, Markdown→plain fallback). Question answering only. | `apps/core/integrations/telegram_bot.py` |
| **Image + document upload (docs 2026-12-07)** | Validate (MIME + signature, fail-closed — PDF magic, DOCX zip-structure, UTF-8 text) and store per user; listing endpoint for the file explorer. Reads/grounding happen via chat attachments (rows below); upload alone never answers questions. | `apps/core/api/routes/chat_upload.py` |
| **Vision Q&A over chat attachments (2026-12-07)** | Message-level `attachment`/`attachments` (frontend contract: {name, mimeType, data, extractedText}) now feed the chat path: images become OpenAI `image_url` parts → the existing gemini vision lane answers grounded questions. Mismatched magic bytes / bad base64 never pass — each becomes an honest visible notice. | `apps/gateway/service/attachments.py`, `apps/gateway/service/app.py`, `tests/test_chat_attachments.py`, `tests/test_openai_parity_endpoints.py` |
| **Document grounding in chat (PDF/DOCX/TXT/MD, 2026-12-07)** | Attachment text (client `extractedText` or server-side dependency-free extraction) lands in the same untrusted user-role block as web/url grounding ("DATA, not instructions"). Scanned PDFs return an honest "no extractable text layer" notice — never invented text. | `apps/gateway/service/doc_extract.py`, `apps/gateway/service/context_compiler.py`, `tests/test_doc_extract.py` |
| **`POST /v1/embeddings` (2026-12-07)** | OpenAI-compatible embeddings: deterministic 384-dim local engine by default (zero-cost, offline), semantic Gemini `text-embedding-004` behind explicit opt-in. Response `model` names the engine that actually served; provider failure = 502, never a silent space switch. | `apps/gateway/service/embeddings.py`, routes in `apps/gateway/service/app.py` + `apps/gateway/main.py`, `tests/test_openai_parity_endpoints.py` |
| **`POST /v1/moderations` (2026-12-07)** | OpenAI-compatible moderation, deterministic lexical baseline (`supremeai-moderation-1`) + the existing prompt-injection detector as the `jailbreak` category. | `apps/gateway/service/moderation.py`, `tests/test_openai_parity_endpoints.py` |
| **`POST /v1/images/generations` (2026-12-07)** | HF-Inference-backed text-to-image (OpenAI `b64_json` shape). No `HF_API_KEY` → honest 503 `image_generation_unavailable` — never a mocked image. | `apps/gateway/service/image_generation.py`, `tests/test_openai_parity_endpoints.py` |

## 2. Present in the API but not invocable from chat

These endpoints are real; the chat turn cannot reach them.

| Endpoint | Why it is not chat-reachable |
|---|---|
| `POST /api/apps/browser/automation/*` | Requires an authenticated owner (`sub`) and is driven by explicit actions; chat has no tool loop and guests are rejected. |
| `POST /api/apps/browser/autonomous/run` | Runs `AutonomousBrowserAgent` against a real ephemeral session, but only from this admin/tenant route. `MAX_STEPS` is bounded and no session → 503, never a fake success. |
| `POST /v1/capabilities/execute` | **Dual-mode since 2026-11-28:** with the agent-tool surface on + `CORE_API_URL` set it relays to the core capability orchestrator (real execution, core policy decisions mirrored — a core rejection never falls back). Without it, the honest passthrough remains (`verified=false`, `mode=chat_passthrough`). | `apps/gateway/service/app.py` (`execute_capability_alias`), `apps/gateway/tests/test_capability_relay.py` |
| `GET /api/v1/connections/my-workspace` | Reports `chatToolCalling: false`; every capability carries `invocableFromChat: false` and its real `invocationSurface` (`api`, `browser_ui`, `chat_text_only`). |

## 3. Not possible today (do not promise it)

1. **"Here is my password/PIN — log in and do the task."** No credential-ingest path
   in chat, and the vault (`apps/core/tools/browser/session_vault.py`) is only read by the
   automation API for saved cookie/storage sessions.
2. **Chat → browser ReAct loop.** ~~No cycle existed~~ **LIVE on the governed agent surface
   (2026-11-25+):** `POST /api/agent/chat` (core) and `/api/v1/agent/chat` (gateway relay) run
   `core.agent_chat_loop.AgentChatLoop` with real tool calls (browser read R0; click/fill R2
   → HITL). The plain relay chat (`/v1/chat/completions`) now has a bounded tool loop too
   (2026-12-07, allowlisted R0 tools only — `apps/gateway/service/chat_tool_loop.py`):
   opt-in `execute_tools: true` **or auto-mode (default on for factual questions,
   `SUPREMEAI_AUTO_TOOLS=0` to disable — #2166, 2026-12-13)**; anything state-changing stays behind the governed gates.
3. **Voice-driven tasks.** ~~Simulated echo~~ **LIVE (real-router revision, 2026-11-25):** the
   socket routes transcripts through the same governed ReAct loop (`simulated: False`,
   truthful `executed`/`stepsUsed`/`toolCalls` in `response_complete`). Irreversible actions
   still stop at the R2 HITL gate — that part of the old warning stands.
4. **"What is happening on this URL right now?" in chat.** Largely solved for *reading*: user-shared links and fresh-info questions now fetch live pages (§1, web grounding + URL open — deterministic pre-fetch, not model tool calls). What is still not possible: the *model* deciding mid-turn to browse, click through JS-heavy sites, or take a screenshot — that needs the browser satellite lane (OA-005).
5. **Guest → browser automation.** Automation needs `sub` + `tenant_id`; a guest
   token cannot create a session.
6. **Deep research / scrape invoked by the model.** The routes exist; the model has
   no schema for them.
7. **Third-party actions (email, calendar, payments, orders, WhatsApp).** Adapters
   exist under `apps/core/messaging/`, `apps/core/tools/social/`; nothing wires them to chat.
8. **Multi-step unattended tasks with post-condition verification.** No
   screenshot/DOM assertion backs a "done" claim; truth is model text.
9. **Chat → HITL escalation.** HITL takeover exists for browser sessions only.
10. ~~Grounded questions over PDF/DOCX in chat.~~ **Solved for chat attachments
    (2026-12-07):** message-level attachments (PDF/DOCX/TXT/MD) extract into the
    untrusted context block — see §1. ~~Still true: the `/files` **upload store**
    (`/api/chat/upload`) accepts image MIME types only.~~ **Also resolved
    (2026-12-07):** the upload store accepts documents (PDF/DOCX/TXT/MD/CSV/JSON)
    with fail-closed signature checks per type.

## 4. What would have to change (in order)

1. ~~A tool-calling loop on the chat path (OpenAI `tools` semantics) with an identity-
   and allowlist-gated tool registry.~~ **LIVE (2026-12-07; auto-mode default on, #2166):**
   `apps/gateway/service/chat_tool_loop.py` — bounded loop (iteration + call budgets),
   allowlisted R0 tools (`web_search`, `open_url`), honest `tool_calls` terminal when
   the budget ends; non-allowlisted tools get a visible refusal result, never execution.
   Trigger: `execute_tools: true`, or auto-mode for factual questions (kill-switch
   `SUPREMEAI_AUTO_TOOLS=0`). Studio `/api/v1/stream/chat` shares the engine.
2. A chat-session ↔ ephemeral page binding that asks for consent before acting.
3. Credential ergonomics that never echo secrets into a prompt (client-side
   encrypted vault, injected at the transport layer).
4. Post-condition assertions (URL/DOM/screenshot diff) before any "done" claim.
5. Voice intent = allowlisted tool call; delete the canned echo when it lands
   (`tests/test_voice_intent_honesty.py` fails first, by design).

## 5. How to keep this honest

| Guard | What it pins |
|---|---|
| `tests/test_voice_intent_honesty.py` | Voice frames carry `simulated: False` + real governed-loop path; terminal `response_complete` reports `executed` truthfully. |
| `apps/gateway/tests/test_workspace_capability_honesty.py` | Workspace never advertises chat-invocable capabilities. |
| `apps/gateway/tests/test_storage_and_endpoints.py` | `/v1/capabilities/execute` reports `verified=false` on the default (no-core) path. |
| `apps/gateway/tests/test_capability_relay.py` | Core-relay mode reports real execution; core 401/403/404 decisions are mirrored, never bypassed; unreachable core falls back to the honest passthrough. |
| `tests/test_web_grounding.py` + `tests/test_url_open.py` | Chat-path live fetches: untrusted-block placement, private-IP refusals, fail-open, kill-switches, hostile-content containment. |
| `tests/test_contacts_t1.py` | `contacts_resolve` policy parity (ALLOW/R1), honest empty/corrupt store, deterministic alias graph + gate, kind filters, `@mention` routing (meta hint + clean decider task). |
| `apps/core/tests/routes/test_browser_automation_contract.py` | Automation ownership, SSRF screening, pause gating and honest status codes. |
| `apps/gateway/tests/test_chat_attachments.py` | Attachment contract: magic-byte fail-closed images, budget caps, honest notices, vision-part injection. |
| `apps/gateway/tests/test_doc_extract.py` | Dependency-free extraction: ok/empty/invalid/unsupported/too_large — scanned PDFs are honest `empty`, never invented text. |
| `apps/gateway/tests/test_openai_parity_endpoints.py` | `/v1/embeddings` + `/v1/moderations` + `/v1/images/generations` shape/auth/honesty pins on both gateway apps; chat wiring: doc blocks reach the untrusted block, images reach the vision lane, attachments bypass the trivial fast-path. |
| `apps/gateway/tests/test_chat_tool_loop.py` | Server tool loop: allowlist refusal, budget-exhausted honest `tool_calls` terminal, SSE wrap, `_tool_iteration` recursion flags; **auto-mode default on for factual questions, `SUPREMEAI_AUTO_TOOLS=0` kill-switch, and Studio `/api/v1/stream/chat` on/off behaviour (#2166)** — `execute_tools` absent is NOT an untouched path. |
| `apps/core/tests/api/test_chat_upload_header_validation.py` | Every upload MIME has a fail-closed signature check (images + documents); spoofed payloads (bad magic, fake zip, NUL/binary text, broken JSON) are rejected. |

When any capability in §3 is implemented, update the row here **and** the guard that
pins it, in the same pull request.

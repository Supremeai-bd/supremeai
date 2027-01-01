# Remaining Tasks — Verification 2027-01-02

Master tracker (`remaining_tasks.md`, baseline `96ffa5fba`) checked item by
item against current main (`12be245`) + this PR. Status key:
**Done** (in this PR) · **Already done** (merged earlier) · **Partial** ·
**Owner/env** (cannot be done from workspace) · **Deferred** (honest, with reason).

## Already done (tracker stale)

| ID | Evidence |
|---|---|
| 1.2 / 1.3 / 1.4 | PR #3304 (`e27aa93`) — text-mode voice lane, barge-in, persona budget |
| 2.2 | PR #3305 (`d977db3`) — `/v1/brain/embed` + gateway brain provider (recall/RSS metrics still env-blocked) |
| 2.3 | PR #3310 (`12be245`) — scorecard gate + baseline pin (real-model numbers env-blocked) |
| 3.1 (mostly) | unified/remark pipeline + KaTeX + Mermaid in `ChatMessageItem` (see `docs/plan-3x-frontend-audit.md`); react-markdown/shiki migration not needed |
| 3.2 (lazy langs) | `@codemirror/language-data` `.load()` per active language (already shipped) |
| 3.3 (Dialog base) | shared `Dialog` + `useDialogFocusTrap` already used by all 9 raw dialogs |
| 4.1 | PR #3305 — admin providers list/probe/probe-all + config/overview from live pool |
| V.9 (6 of 7 tools) | DB verified: agent grants already present for `colab_call`, `launchdarkly_get_flags`, `misc_kaggle_push_kernel`, `sentry_list_issues`, `supabase_storage_list`, `uptimerobot_get_monitors` |
| C.5 | `_fast-preflight.yml` does not exist in this repo (public repo only) |
| C.7 (root .md) | the 5 named root `.md` files do not exist in this repo |

## Done in this PR

| ID | What |
|---|---|
| V.3 | Render registry drift fixed: `render-primary` displayName/role corrected to core primary-node (`srv-dau7…`); api-green documented as separate `render-account-9` entry (`srv-dcrc…`, key_9). SSOTs (public_endpoints.json, ops render_client) agree srv-dau7 = core — deploy IDs unchanged. |
| V.6 | Groq de-weighted: cascades reordered (kilo/sambanova/openrouter before groq; fallback sequence too) + code-default free limits (groq=100, openrouter=50; env `SUPREMEAI_FREE_LIMIT_*` still wins). llm7 is not a registered provider anywhere — nothing to prioritize until it's added (owner). |
| V.8 | 15 ghost curated tools removed (12× `bridge_*` unregistered in Tower; 3× `ai_*` retired under #643) + curated⊆registered regression guard in `test_tool_visibility.ts`. |
| V.9 (last tool) | `github_app.list_installations` implemented for real (pool `listInstallations()` live-checks GitHub per slot, per-slot honest errors, never PEM) + agent DB grant. `tiny_brain_teach` agent grant also staged (tool lands with open PR #3308 — inert until merge/deploy). |
| B.1 / V.10 (browser part) | `browser.view` (agent read) + `browser.action` (HITL admin-scope write: create/act/pause/resume/close) proxying apps/browser owner-proof API (HMAC headers minted Tower-side). Disabled-honest without secret. Agent grant inserted for `browser_view`; action has no agent row (denied) + handler admin gate. |
| 3.3 (scroll-lock) | `useDialogFocusTrap` now refcounted body scroll-lock + tests. All 9 raw dialogs already use the hook (no migration needed). |
| C.1 | Deleted: `_monitoring_legacy` (fallback removed from facade), `api/server.py` (+ its sole test), `cache/query_cache.py` (+ dead tests), `health_check.py` shim, `logging_config.py` shim. **`configuration/config_validation.py` KEPT** — tracker premise wrong: it's the live implementation imported by `config_routes.py`, not a shim. |
| C.2 | 3 agent bridges deleted; callers/tests retargeted to canonicals; dual-namespace alias moved into canonicals (identity verified); tools/analytics wrappers retargeted. |
| C.3 | `.kilo/` deleted; deprecated `POST /alerts` retired (canonical `/api/v1/admin/alerts`); `POST /payments/webhook` signature-only stub retired (canonical `/api/billing/webhook/stripe`) — tests updated to the new contract. |
| C.4 | Deleted `memory-management`, `telegram-playbooks`, `whatsapp-playbooks`, `developing-genkit-js`; debugging consolidated (`diagnosing-bugs` → `debugger` pointer); master index rows removed + renumbered. UI/Design (5) and Browser/Scraping (3) groups **not** merged: members are distinct tools (automation vs playwright vs scrapling; dashboard vs css-fx vs design-review) — canonical choice needs owner call. |

## Owner / env blocked (not doable from this workspace)

| ID | Blocker |
|---|---|
| V.1, V.2, V.4, V.5 | Infisical secret revocation/consolidation, identity audit, Cloudflare token minting — owner actions in vaults/portals (#3247 tracks the same set) |
| V.7 | TinyASR R2 upload needs R2 credentials + model files (egress-blocked here) |
| V.10 (non-browser tools) | cloudflare_pages_*, neon_branch_*, qstash_*, stripe_read_*, greptile, upstash chain status — each needs its provider account/key wired first; pattern established by browser tools |
| V.11 | QStash/Neon activation needs accounts; no Neon UI surface exists in the mirror to hang a cold-start notice on (verified by grep) |
| V.12 | CF Cron Triggers need Cloudflare deploy credentials |
| V.13, V.14, V.15 | Render account 8 usage, OpenRouter credit purchase, Modal/E2B/Jules/Resend/Firebase wiring — owner accounts/payments |
| B.2 | Share-screen → analyze/control loop needs the browser session + vision plumbing live end-to-end (browser tools now exist Tower-side; client wiring is follow-up) |
| 2.0a merge | PR #3308 still open on agent branch (DB grant pre-staged here) |
| 2.0b, 2.1, 1.5 spike | GPU/HF env, owner consent, audible-audio env respectively |
| 2.2 / 2.3 acceptance numbers | model download + torch env (egress-blocked); gates are in place fail-closed |
| 3.1 virtualization, 3.4 PWA | `@tanstack/react-virtual`/router installs blocked on missing lockfile (#2708 #9); no measured lag evidence |
| C.6 | `firebase` is load-bearing in `gmailOAuthService` (Auth popup flow, not GIS-only) — migration to direct GIS is an auth-flow redesign, not a deletion; applet-config is the env fallback source |
| C.7 (express→hono), C.8 | 62-file / 114-caller consolidations — dedicated refactor efforts, not drive-by edits |

## DB changes made (Supabase `xtvkltzmberxekoamala`, tool_access_policy)

- `github_app_list_installations` — role/agent allow p100 (`admin-automation`)
- `tiny_brain_teach` — role/agent allow p100 (staged for PR #3308)
- `browser_view` — role/agent allow p100
- `browser_action` — deliberately **no** agent row (admin bypass + handler admin-scope gate)

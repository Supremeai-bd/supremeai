# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Security
- **MCP Tower audit fix (2026-12-07, owner-approved 4-tier ladder):** admin/supremeadmin
  roles can now actually be minted, and doing so requires a TOTP step-up. The step-up
  gate was silently OFF in production because `step_up.ts` read only
  `MCP_ADMIN_TOTP_SECRET` while deployments set `SUPREMEAI_ADMIN_TOTP_SECRET`.
- Admin TOTP secret resolution is one SSOT (`SUPREMEAI_ → MCP_ → legacy`) with a LOUD
  boot report; no silent-disable path remains.
- A registry `admin` credential no longer implies **global** admin (cross-tenant scope) —
  global admin now requires the env `MCP_ADMIN_KEY` holder.
- `/clients`, `/tenants`, `/approvals`, `/autonomy/kill` require a live step-up grant
  (env admin key = documented recovery lane); mint/rotate/promote/revoke of privileged
  registry clients is gated and audited (`operation: "admin"`).
- Supabase registry upsert now writes `token_prefix` (NOT NULL on the live table) and
  flush failures are reported instead of silently diverging from the DB.
- Removed hardcoded 2FA backdoor in admin TOTP verification
- Replaced fail-open mock-token auth stubs with fail-closed imports
- Fixed broken token issuance in gateway (keygen import failure)
- Added JWT issuer/audience verification
- Added SSE upstream cleanup on client disconnect

### Fixed
- Gateway `generate_key` import path corrected (`gateway.service.keygen`)
- Token issuance now fails with 503 instead of returning unverifiable tokens
- Core app factory boots from the repository root with deterministic core import precedence
- Duplicate router/model imports no longer break router mount hygiene
- Thread-offloaded route callbacks bind their loop variables
- One HMAC-authenticated comment webhook dispatches GitHub events without route shadowing
- Living Engine no longer imports retired adapters; provider errors and empty completions fail closed
- Living Engine invokes the existing self-reflection loop on success and failure and serializes its feedback

### Added
- Deployment rollback workflow and runbook
- Router mount hygiene guard tests
- Auth stub detection guard test
- Per-app router registration counts and degraded health for recorded mount failures
- Cross-issuer JWT, root-factory, and heavy-CI scope regression coverage
- Isolated MCP mailbox delivery, acknowledgment, subscription, and tenant-boundary coverage
- Gateway added to CI lint scope

### Changed
- CI ruff scope expanded to include `gateway/`
- Removed dead Studio Frontend Smoke Check from CI pipeline
- Local, Ubuntu fallback, and emergency heavy CI jobs discover all four Python test domains and enforce 80% core/gateway coverage
- Heavy CI installs the MCP 1.x SDK required by the core server contract
- Local multi-command verification steps stop on each native command failure
- Brain and swarm worker images use a verified Python 3.12 digest; obsolete FROM baseline entries are removed
- Retired synthetic adapter tests now cover gateway routing, malformed responses, cancellation, and the generated-code default-deny gate

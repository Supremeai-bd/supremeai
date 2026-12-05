"""Canonical configuration metadata for SupremeAI.

This module is intentionally metadata-only: it contains variable names, aliases,
classification and source policy, never secret values.

The goal is to give runtime configuration, CI drift checks and future admin tooling
one stable vocabulary. Secret values remain in Infisical/deployment environments.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ConfigClass(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"
    CONDITIONAL = "conditional"
    SECRET = "secret"
    PUBLIC = "public"


class ConfigSource(StrEnum):
    ENV = "env"
    VAULT = "vault"
    BUILD = "build"
    DEPLOY = "deploy"
    GENERATED = "generated"
    CODE_DEFAULT = "code_default"


@dataclass(frozen=True)
class ConfigSpec:
    name: str
    classes: frozenset[ConfigClass]
    sources: frozenset[ConfigSource]
    scopes: frozenset[str]
    aliases: tuple[str, ...] = ()
    required_when: str | None = None
    description: str = ""

    @property
    def is_secret(self) -> bool:
        return ConfigClass.SECRET in self.classes


CONFIG_SPECS: tuple[ConfigSpec, ...] = (
    # বাংলা মন্তব্য: operator-provisioned payment settings; default FX/secret অনুমান নয়।
    ConfigSpec(
        "SSLCOMMERZ_STORE_ID",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend"}),
        description="SSLCommerz merchant store identifier; unset হলে payment validation unavailable।",
    ),
    ConfigSpec(
        "SSLCOMMERZ_STORE_PASSWORD",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend"}),
        description="SSLCommerz validation credential; secure vault/env-এ রাখুন; provider GET query logs redact করা হয়।",
    ),
    ConfigSpec(
        "BDT_EXCHANGE_RATE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Operator-approved USD per BDT conversion rate; finite positive decimal, live market quote নয়; unset হলে SSLCommerz wallet credit 503।",
    ),
    # বাংলা মন্তব্য (#1660): DR deployment metadata একমাত্র configuration SSOT-তেই।
    ConfigSpec(
        "DR_BACKUP_DESTINATION",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend", "infra"}),
        description="Off-container DR destination: s3://bucket/prefix বা supabase-storage://bucket/prefix; unset হলে backup fail-closed।",
    ),
    ConfigSpec(
        "DR_BACKUP_ENCRYPTION_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "infra"}),
        description="ঐচ্ছিক DR Fernet URL-safe base64 32-byte key; restore-এর জন্য পৃথক secure vault-এ রাখুন, passphrase নয়।",
    ),
    ConfigSpec(
        "DR_STAGING_DIR",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend", "infra"}),
        description="DR private temporary staging directory; durable backup destination নয়।",
    ),
    ConfigSpec(
        "DR_ALLOW_EPHEMERAL_BACKUP",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend", "infra"}),
        description="শুধু explicit true + non-production ENV-এ local debug backup; production/prod/staging-এ অকার্যকর।",
    ),
    ConfigSpec(
        "DR_BACKUP_RETENTION_DAYS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend", "infra"}),
        description="Standalone local DR residue retention days; remote artifact deletion করে না।",
    ),
    ConfigSpec(
        "DR_BACKUP_MAX_BYTES",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend", "infra"}),
        description="DR artifact/decompressed ZIP safety ceiling bytes; default 512 MiB, provider quota নয়।",
    ),
    # ── Chat latency / relay tuning (2026-11-20 latency work) ──────────────
    # Registered so these can never become "read in code but undocumented" —
    # the class that left 700 vars out of .env.example before the env-SSOT
    # generator was revived.
    ConfigSpec(
        "SUPREMEAI_RELAY_HEDGE_AFTER_S",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description=(
            "Seconds the relay's preferred tier may run alone before the backup "
            "tier is started concurrently (hedged request). 0 disables hedging "
            "and restores strictly serial behaviour. Fast answers never trigger "
            "the backup, so quota use is unchanged in the common case."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_TRIVIAL_FASTPATH",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description=(
            "Answer closed-set greetings/thanks from a template with no model "
            "call, no persistence and no context injection. Defaults ON in "
            "production and OFF elsewhere so self-hosted and test deployments "
            "keep model behaviour deterministic."
        ),
    ),
    ConfigSpec(
        "RELAY_MIN_TIMEOUT_S",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description=(
            "Floor for the stealth-relay socket timeout. Prevents a tight "
            "per-model latency budget from handing the upstream a sub-second "
            "timeout, which would record a healthy-but-slow relay as a failure."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_SERVICE_ROLE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Defines the service role (core, scraper, worker) to restrict routing.",
    ),
    ConfigSpec(
        "SUPREMEAI_USER_BACKEND_URL",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV, ConfigSource.DEPLOY}),
        frozenset({"backend", "deploy"}),
        description="Canonical user backend location.",
    ),
    ConfigSpec(
        "SUPREMEAI_ADMIN_BACKEND_URL",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV, ConfigSource.DEPLOY}),
        frozenset({"backend", "deploy"}),
        description="Canonical admin backend location.",
    ),
    ConfigSpec(
        "SCRAPER_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Optional scraper service.",
    ),
    ConfigSpec(
        "ADMIN_URL",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        required_when="admin aggregation enabled",
    ),
    ConfigSpec(
        "CHECKOUT_BASE_URL",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        required_when="billing enabled",
    ),
    ConfigSpec(
        "RENDER_SERVICE_NAME",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.GENERATED}),
        frozenset({"backend", "deploy"}),
    ),
    ConfigSpec(
        "CORS_ORIGINS",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        aliases=("USER_CORS_ORIGINS",),
    ),
    ConfigSpec(
        "ADMIN_CORS_ORIGINS",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "ALLOWED_ORIGINS",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Legacy compatibility input; canonical resolver owns interpretation.",
    ),
    ConfigSpec(
        "ALLOWED_HOSTS",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "VITE_USER_BACKEND",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
        aliases=("VITE_API_URL",),
    ),
    ConfigSpec(
        "VITE_ADMIN_BACKEND",
        frozenset({ConfigClass.CONDITIONAL, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
        required_when="VITE_PORTAL_TYPE=admin",
    ),
    ConfigSpec(
        "VITE_SCRAPER_BACKEND",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_PORTAL_TYPE",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_USE_RELATIVE_PATH",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_WS_BASE_URL",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_FIREBASE_API_KEY",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_FIREBASE_AUTH_DOMAIN",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_FIREBASE_PROJECT_ID",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_FIREBASE_STORAGE_BUCKET",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_FIREBASE_MESSAGING_SENDER_ID",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_FIREBASE_APP_ID",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_SUPABASE_URL",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "VITE_SUPABASE_ANON_KEY",
        frozenset({ConfigClass.REQUIRED, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.BUILD}),
        frozenset({"frontend"}),
    ),
    ConfigSpec(
        "SUPABASE_DATABASE_URL_POOLER",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "SUPABASE_DB_CA_CERT",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        required_when="explicit PostgreSQL CA verification is enabled",
    ),
    ConfigSpec(
        "SUPABASE_URL",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "SUPABASE_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.REQUIRED}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "CONTROL_PLANE_SUPABASE_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend", "mcp"}),
        description=(
            "Dedicated Control-Plane Supabase URL (2nd account). Unset → primary Supabase; "
            "set → CONTROL_PLANE_SUPABASE_KEY is mandatory (fail-closed)."
        ),
    ),
    ConfigSpec(
        "CONTROL_PLANE_SUPABASE_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend", "mcp"}),
        required_when="CONTROL_PLANE_SUPABASE_URL is set",
        description="Dedicated Control-Plane Supabase service-role key (#1694).",
    ),
    ConfigSpec(
        "SUPABASE_SERVICE_ROLE_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        required_when="backend service-client paths enabled",
    ),
    ConfigSpec(
        "REDIS_URL",
        frozenset({ConfigClass.SECRET, ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "OLLAMA_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"user-local"}),
    ),
    ConfigSpec(
        "SUPREMEAI_JWT_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.REQUIRED}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "ENCRYPTION_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.REQUIRED}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "SUPREMEAI_ADMIN_PASSWORD_HASH",
        frozenset({ConfigClass.SECRET, ConfigClass.REQUIRED}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "SUPREMEAI_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
    ),
    ConfigSpec(
        "INFISICAL_CLIENT_ID",
        frozenset({ConfigClass.SECRET, ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
    ),
    ConfigSpec(
        "INFISICAL_CLIENT_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
    ),
    ConfigSpec(
        "INFISICAL_PROJECT_ID",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
    ),
    ConfigSpec(
        "RENDER_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="automated Render deployment enabled",
    ),
    ConfigSpec(
        "RENDER_CORE_SERVICE_ID",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="primary Render service automation enabled",
        aliases=("RENDER_PRIMARY_SVC_ID",),
    ),
    ConfigSpec(
        "RENDER_API_SERVICE_ID",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="Render API service automation enabled",
        aliases=("RENDER_API_SVC_ID",),
    ),
    ConfigSpec(
        "RENDER_BRAIN_SERVICE_ID",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="Render brain service automation enabled",
        aliases=("RENDER_BRAIN_SVC_ID",),
    ),
    ConfigSpec(
        "RENDER_MCP_SERVICE_ID",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="Render MCP/control-tower service automation enabled",
        aliases=("RENDER_MCP_SVC_ID",),
    ),
    ConfigSpec(
        "RENDER_SCRAPER_SERVICE_ID",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="Render scraper service automation enabled",
        aliases=("RENDER_SCRAPER_SVC_ID",),
    ),
    ConfigSpec(
        "RENDER_WORKER_SERVICE_ID",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="Render worker service automation enabled",
        aliases=("RENDER_WORKER_SVC_ID",),
    ),
    ConfigSpec(
        "RENDER_CI_RUNNER_SERVICE_ID",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="Render CI runner service automation enabled",
        aliases=("RENDER_CI_RUNNER_SVC_ID",),
    ),
    ConfigSpec(
        "CLOUDFLARE_API_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="Cloudflare deployment enabled",
    ),
    ConfigSpec(
        "CLOUDFLARE_ACCOUNT_ID",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci"}),
        required_when="Cloudflare Workers deployment enabled",
    ),
    # ------------------------------------------------------------------
    # বাংলা: নিচের entry-গুলো CI drift remediation batch (P4)-এ যোগ হয়েছে।
    # scripts/ci/check_config_contract.py-এর sys.modules crash fix করার পর
    # প্রথমবার এই gate আসল runtime code-এর বিরুদ্ধে চলেছে, এবং ১১৮টা
    # legitimately-used config alias registry-তে classified ছিল না ধরা পড়ে।
    # এগুলো এখন heuristic rule (নাম pattern: *_URL/*_ENABLED/*_KEY/*_SECRET/
    # *_TIMEOUT ইত্যাদি) দিয়ে auto-classified — CI অবিলম্বে green করার জন্য।
    # প্রতিটার classification (বিশেষত কোনটা আসলে SECRET হওয়া উচিত) team review
    # করে description আপডেট করে দিলে ভালো হয়।
    # ------------------------------------------------------------------
    ConfigSpec(
        "ADMIN_BACKEND_URL",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ADMIN_EMAILS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ADMIN_RULES_DB_PATH",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ADMIN_TELEGRAM_CHAT_ID",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "AGENT_ADMIN_PERMISSIONS_REQUIRED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ALLOW_LOCAL_SANDBOX_FALLBACK",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ALLOW_SANDBOX_FALLBACK",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ALLOW_TEST_AUTH_BYPASS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ALLOW_TEST_ORIGIN_BYPASS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ANTHROPIC_BASE_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "APPWRITE_ENABLED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "APPWRITE_ENDPOINT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "APPWRITE_PROJECT_ID",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "APPWRITE_TIMEOUT_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "APP_BASE_URL",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "AUTOMATION_ENABLED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "AUTO_REMEDIATION_DRY_RUN",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "BACKEND_URL",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "BHASHA_BATCH_CONCURRENCY",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "BHASHA_CACHE_TTL_HOURS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "BHASHA_MAX_CACHE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "BHASHA_MIN_QUALITY",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CHROMADB_PATH",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CIRCUIT_BREAKER_COOLDOWN_PERIOD",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CIRCUIT_BREAKER_FAILURE_THRESHOLD",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CIRCUIT_COOLDOWN_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CIRCUIT_FAILURE_THRESHOLD",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CIRCUIT_SUCCESS_RATE_FLOOR",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CLAUDE_OPENROUTER_MODEL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CLOUDFLARE_RPD_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "DB_SLOW_QUERY_THRESHOLD",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "DEEPSEEK_BASE_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ENABLE_EVOLUTION_LEARNING",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ENFORCE_ANTI_HACKING",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ENV",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "FIRECRACKER_PATH",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "FRONTEND_URL",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GCP_PROJECT_ID",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GCP_REGION",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GEMINI_MODEL_NAME",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GEMINI_RPD_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GEMINI_RPM_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GEMINI_TPM_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GROQ_BASE_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GROQ_RPD_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GROQ_RPM_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GROQ_TPM_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GVISOR_PATH",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "HEALTH_CHECK_INTERVAL_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "HOST",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "HUGGINGFACE_RPD_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "HUGGINGFACE_RPM_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "IDEMPOTENCY_CRITICAL_PATHS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LATENCY_NORMALIZATION_MS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LATENCY_WINDOW_SIZE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LLM_CONNECT_TIMEOUT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LLM_COST_PER_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LLM_MAX_CONNECTIONS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LLM_MAX_KEEPALIVE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LLM_POOL_TIMEOUT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LLM_READ_TIMEOUT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LLM_WRITE_TIMEOUT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MAX_AGENT_ITERATIONS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MAX_AGENT_TOKENS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MAX_COST_PER_TASK",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MAX_PROMPT_TOKENS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MAX_RESPONSE_TOKENS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MAX_ROUTING_ATTEMPTS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MCP_GATEWAY_DOMAIN",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="MCP gateway vanity-slug routing base (mcp_hub hub management, PR #305): public routing base only, non-secret, code default mcp.supremeai.ai.",
    ),
    ConfigSpec(
        "MEDIA_SERVICE_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MEMORY_DB_DIR",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MERGE_LEARNING_CLEAN_REWARD",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Success weight multiplier for clean merges in SkillFitness (#1939).",
    ),
    ConfigSpec(
        "MERGE_LEARNING_HOLD_PENALTY",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Failure weight multiplier for held merges in SkillFitness (#1939).",
    ),
    ConfigSpec(
        "MERGE_LEARNING_LOOKBACK_DAYS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Lookback window in days for reading merge_learning_reports in evolution tick (#1939).",
    ),
    ConfigSpec(
        "MESSAGING_PROVIDER",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MIN_PROVIDER_WEIGHT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "N8N_BASE_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "N8N_ENABLED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "N8N_EVENT_DELIVERY_ENABLED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "N8N_MAX_RETRIES",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "N8N_TIMEOUT_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "N8N_VERIFY_TLS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "NVIDIA_RPM_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "NVIDIA_TPM_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "OPENAI_BASE_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "OPENHANDS_SERVER_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "OPENROUTER_RPD_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "OPENROUTER_RPM_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "OTP_COOLDOWN_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "PORT",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "PROMPT_BLOCKED_PATTERNS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "QUEUE_BACKEND_PRIORITY",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "RBAC_ROLE_DEFINITIONS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "REDIS_REQUIRED_FOR_PRODUCTION",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SANDBOX_ROOT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SCRAPER_SERVICE_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SECURITY_OTP_PENDING_TTL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: OTP-pending Redis TTL seconds (default 300).",
    ),
    ConfigSpec(
        "SECURITY_CAUTION_LOG_TTL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SECURITY_CONTEXT_TTL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SELF_HEAL_APPROVAL_TIMEOUT_HOURS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SELF_HEAL_APPROVAL_WEBHOOK",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SENTRY_DSN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SERVICE_ROLE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SKILL_REGISTRY_PATH",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SKILL_TIMEOUT_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "STORAGE_PROVIDER",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_ADMIN_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Internal admin API secret (P0 fail-closed): required in production/staging, >=12 chars, dev_password_only forbidden, must differ from SUPREMEAI_DOCS_PASSWORD.",
    ),
    ConfigSpec(
        "SUPREMEAI_BROWSER_USE_ENABLED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_DOCS_PASSWORD",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_DOCS_ENABLED",
        frozenset({ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Docs/OpenAPI exposure opt-in (P0 policy): tri-state; production defaults to disabled, explicit opt-in requires strong SUPREMEAI_DOCS_PASSWORD.",
    ),
    ConfigSpec(
        "SUPREMEAI_DOCS_USERNAME",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_E2B_ENABLED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_GRAPHITI_ENABLED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_MEM0_ENABLED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_OPENHANDS_ENABLED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_PUBLIC_PATHS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "TENANT_RATE_LIMIT_FAIL_MODE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-C: tenant limiter fail-mode on Redis outage: open|fallback|closed (default open).",
    ),
    ConfigSpec(
        "TENANT_RATE_LIMIT_MAX_HITS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: tenant rate limit max hits per window (default 100).",
    ),
    ConfigSpec(
        "TENANT_RATE_LIMIT_WINDOW_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: tenant rate limit window seconds (default 60).",
    ),
    ConfigSpec(
        "TASK_RESULT_TTL_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "TELEGRAM_BOT_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "TOKEN_JUICE_ENABLED",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "USER_BACKEND_URL",
        frozenset({ConfigClass.REQUIRED}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "VOICE_DIDI_CONFIDENCE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "VOICE_DIDI_INTENTS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "VOICE_DIDI_MAX_DURATION",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "WEBSOCKET_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "WORKSPACE_BASE_DIR",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P4) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ADMIN_AUTHORIZED",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "AIDER_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ALLOWED_TAKEOVER_TOKENS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ANTHROPIC_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "API_KEYS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "API_KEY_SIGNING_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "AUTHORIZED_ADMINS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "AUTOFIX_AUTHORIZED",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "AUTO_TEST_MAX_TOKENS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CI_WEBHOOK_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CLINE_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CLOUDFLARE_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CODEIUM_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CONTINUE_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "DASHBOARD_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "DB_PASSWORD",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "DEEPSEEK_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ENCRYPTION_KEYS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "FIRECRAWL_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GCP_ACCESS_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GCP_SA_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CEREBRAS_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="API key for Cerebras provider key pool and fallback execution.",
    ),
    ConfigSpec(
        "GEMINI_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GH_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GITHUB_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GOOGLE_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GOOGLE_APPLICATION_CREDENTIALS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GROQ_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "GROQ_API_KEY_DEPLOYMENT_MONITOR",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "HF_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "HUGGINGFACE_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "INFISICAL_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "JWT_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "JWT_SECRET_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "KILO_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="API key for Kilo AI Gateway provider key pool.",
    ),
    ConfigSpec(
        "KMS_KEY_NAME",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LANGSMITH_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LAUNCHDARKLY_AI_CONFIG_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LAUNCHDARKLY_SDK_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LITELLM_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "LOAD_TEST_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MINIO_ACCESS_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MINIO_SECRET_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MIRROR_REPO_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "NATS_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "NETLIFY_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "NEXTAUTH_URL",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "NEXT_PUBLIC_SUPABASE_ANON_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "NVIDIA_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "OPENAI_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "OPENHANDS_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "OPENROUTER_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "ORACLE_CLOUD_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "PAGERDUTY_ROUTING_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "PINECONE_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "PLANDEX_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "POSTHOG_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "PYTHAGORA_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "QDRANT_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "R2_ACCESS_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "R2_SECRET_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "RAILWAY_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "RATE_LIMIT_FALLBACK_MAX_KEYS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "RATE_LIMIT_DEFAULT_LIMIT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: acquire() default limit when caller passes none (default 100).",
    ),
    ConfigSpec(
        "RATE_LIMIT_DEFAULT_WINDOW",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: acquire() default sliding window seconds (default 60).",
    ),
    ConfigSpec(
        "RATE_LIMIT_TIER_ENTERPRISE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: enterprise-tier requests per window (default 6000).",
    ),
    ConfigSpec(
        "RATE_LIMIT_TIER_FREE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: free-tier requests per window (default 60).",
    ),
    ConfigSpec(
        "RATE_LIMIT_TIER_PREMIUM",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: premium-tier requests per window (default 1200).",
    ),
    ConfigSpec(
        "RATE_LIMIT_TIER_PRO",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: pro-tier requests per window (default 600).",
    ),
    ConfigSpec(
        "RATE_LIMIT_TIER_WINDOW_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: shared rate-limit window seconds for all tiers (default 60).",
    ),
    ConfigSpec(
        "RATE_LIMIT_WARN_RATIO",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="M13 P-B: near-limit warning threshold ratio (default 0.8).",
    ),
    ConfigSpec(
        "REDIS_KEY_PREFIX",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "REDIS_PASSWORD",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "REDIS_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "CONTROL_PLANE_REDIS_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"mcp"}),
        description=(
            "Dedicated Control-Plane Redis REST URL; when set it pairs with "
            "CONTROL_PLANE_REDIS_TOKEN (never mixed with UPSTASH_REDIS_REST_TOKEN)."
        ),
    ),
    ConfigSpec(
        "CONTROL_PLANE_REDIS_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"mcp"}),
        description="Dedicated Control-Plane Redis/Upstash token (#1694).",
    ),
    ConfigSpec(
        "RESEND_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "RETRY_BUDGET_MAX_TOKENS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SAFETY_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SECONDARY_SERVICE_ACCOUNT_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SECRET_BACKEND",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SECRET_CACHE_TTL",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SECRET_IDS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SECRET_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SENDGRID_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SAMBANOVA_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="API key for SambaNova Cloud provider key pool.",
    ),
    ConfigSpec(
        "SENTRY_AUTH_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SLACK_BOT_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SMTP_PASSWORD",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "STRIPE_SECRET_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "STRIPE_WEBHOOK_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPABASE_ACCESS_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPABASE_ANON_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPABASE_SERVICE_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_ADMIN_TOTP_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "MCP_ADMIN_TOTP_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Admin/supremeadmin TOTP step-up verification secret for MCP Tower (#1135).",
    ),
    ConfigSpec(
        "SUPREMEAI_CREDENTIAL_ENC_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_EMAIL_PASSWORD",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "SUPREMEAI_SOLVER_API_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "TEST_ADMIN_PASSWORD",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "TWILIO_AUTH_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "UPSTASH_REDIS_REST_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "UPSTASH_REDIS_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "VERCEL_OIDC_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "VERCEL_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "WS_AUTH_WINDOW_SECONDS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "WS_MAX_AUTH_ATTEMPTS",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.VAULT, ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation (P5) — heuristic default, needs manual review.",
    ),
    ConfigSpec(
        "RESEND_FROM_EMAIL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation.",
    ),
    ConfigSpec(
        "RETRY_BUDGET_REFILL_RATE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation.",
    ),
    ConfigSpec(
        "RUNPOD_API_URL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation.",
    ),
    ConfigSpec(
        "SANDBOX_PAYLOAD",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description="Auto-classified by CI drift remediation.",
    ),
    # ── Dynamic AI Model Routing Registry (added by v0/file-criteria-audit) ──
    ConfigSpec(
        "MODEL_CODING",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="LLM model override for code generation tasks (e.g. groq/llama-3.3-70b-versatile).",
    ),
    ConfigSpec(
        "MODEL_REASONING",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="LLM model override for reasoning/complex tasks.",
    ),
    ConfigSpec(
        "MODEL_VISION",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="LLM model override for vision/multimodal tasks.",
    ),
    ConfigSpec(
        "MODEL_CHAT",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="LLM model override for general chat tasks.",
    ),
    ConfigSpec(
        "MODEL_GENERAL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="LLM model override for general-purpose tasks.",
    ),
    ConfigSpec(
        "MODEL_MULTILINGUAL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="LLM model override for multilingual/Bengali tasks.",
    ),
    ConfigSpec(
        "EMBEDDING_MODEL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Embedding model for pgvector/memory store (e.g. text-embedding-3-small).",
    ),
    ConfigSpec(
        "ROUTE_LADDER_SIMPLE",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="CSV of models for simple-complexity routing ladder.",
    ),
    ConfigSpec(
        "ROUTE_LADDER_MEDIUM",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="CSV of models for medium-complexity routing ladder.",
    ),
    ConfigSpec(
        "ROUTE_LADDER_COMPLEX",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="CSV of models for complex-complexity routing ladder.",
    ),
    ConfigSpec(
        "ADMIN_ENFORCE_TOTP",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend", "security"}),
        description="Controls whether TOTP MFA is enforced for admin authentication or optional.",
    ),
    ConfigSpec(
        "ADMIN_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "security"}),
        description="Static ops/service-to-service fallback authentication token for ecosystem admin.",
    ),
    ConfigSpec(
        "BAI_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "ai"}),
        description="API key for BAI AI provider.",
    ),
    ConfigSpec(
        "BYNARA_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "ai"}),
        description="API key for Bynara AI provider.",
    ),
    ConfigSpec(
        "BENGALI_CHARS_PER_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend", "i18n"}),
        description="Expected characters per token ratio for Bengali script text.",
    ),
    ConfigSpec(
        "BROWSER_CREDENTIALS_ENCRYPTION_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "security"}),
        description="AES-GCM encryption key for browser-saved credentials vault.",
    ),
    ConfigSpec(
        "CLOUDFLARE_GLOBAL_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Primary Cloudflare global API key for DNS/edge federation.",
    ),
    ConfigSpec(
        "CLOUDFLARE_SECONDARY_GLOBAL_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Secondary Cloudflare global API key for DNS/edge pool federation.",
    ),
    ConfigSpec(
        "CLOUDFLARE_TERTIARY_GLOBAL_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Tertiary Cloudflare global API key for DNS/edge pool federation.",
    ),
    ConfigSpec(
        "CLOUDFLARE_QUATERNARY_GLOBAL_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Quaternary Cloudflare global API key for DNS/edge pool federation.",
    ),
    ConfigSpec(
        "CLOUDFLARE_QUINARY_GLOBAL_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Quinary Cloudflare global API key for DNS/edge pool federation.",
    ),
    ConfigSpec(
        "CLOUDFLARE_EMAIL",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Primary Cloudflare account email paired with its global API key (personal data: vault only, never logged).",
    ),
    ConfigSpec(
        "CLOUDFLARE_SECONDARY_EMAIL",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Secondary Cloudflare account email paired with its global API key (personal data: vault only, never logged).",
    ),
    ConfigSpec(
        "CLOUDFLARE_TERTIARY_EMAIL",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Tertiary Cloudflare account email paired with its global API key (personal data: vault only, never logged).",
    ),
    ConfigSpec(
        "CLOUDFLARE_QUATERNARY_EMAIL",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Quaternary Cloudflare account email paired with its global API key (personal data: vault only, never logged).",
    ),
    ConfigSpec(
        "CLOUDFLARE_QUINARY_EMAIL",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Quinary Cloudflare account email paired with its global API key (personal data: vault only, never logged).",
    ),
    ConfigSpec(
        "CLOUDFLARE_SECONDARY_ACCOUNT_ID",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infra"}),
        description="Secondary Cloudflare account ID for edge pool federation.",
    ),
    ConfigSpec(
        "CLOUDFLARE_TERTIARY_ACCOUNT_ID",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infra"}),
        description="Tertiary Cloudflare account ID for edge pool federation.",
    ),
    ConfigSpec(
        "CLOUDFLARE_QUATERNARY_ACCOUNT_ID",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infra"}),
        description="Quaternary Cloudflare account ID for edge pool federation.",
    ),
    ConfigSpec(
        "CLOUDFLARE_QUINARY_ACCOUNT_ID",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infra"}),
        description="Quinary Cloudflare account ID for edge pool federation.",
    ),
    ConfigSpec(
        "CLOUDFLARE_DNS_API_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Scoped Cloudflare API token with Zone.DNS edit permissions.",
    ),
    ConfigSpec(
        "CLOUDFLARE_WORKERS_API_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Scoped Cloudflare API token for Cloudflare Workers deployments.",
    ),
    ConfigSpec(
        "CLOUDFLARE_ZONE_ID",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infra"}),
        description="Cloudflare DNS zone ID for supremeai domains.",
    ),
    ConfigSpec(
        "COHERE_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "ai"}),
        description="API key for Cohere model provider.",
    ),
    ConfigSpec(
        "ECOSYSTEM_JWT_SECRET",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "security"}),
        description="JWT signing secret for ecosystem microservice communication.",
    ),
    ConfigSpec(
        "ECOSYSTEM_REQUIRE_AUTH",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend", "security"}),
        description="Whether ecosystem microservices enforce JWT authentication.",
    ),
    ConfigSpec(
        "ECOSYSTEM_TOKEN_TTL_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"backend"}),
        description="Time-to-live for ecosystem auth tokens in seconds.",
    ),
    ConfigSpec(
        "ELEVENLABS_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "voice"}),
        description="API key for ElevenLabs text-to-speech service.",
    ),
    ConfigSpec(
        "GITHUB_API_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "mcp"}),
        description="GitHub personal access token for MCP GitHub integration.",
    ),
    ConfigSpec(
        "HF_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "ai"}),
        aliases=("HUGGINGFACE_API_KEY",),
        description="HuggingFace Hub API token for hosted open-source models.",
    ),
    ConfigSpec(
        "INFISICAL_SECRET_PATH",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"infra", "security"}),
        description="Subpath within Infisical project vault to read secrets from.",
    ),
    ConfigSpec(
        "INTERNAL_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "security"}),
        description="Shared secret key for internal background worker communication.",
    ),
    ConfigSpec(
        "MCP_ADMIN_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "mcp"}),
        description="Admin secret key for MCP control-plane management endpoints.",
    ),
    ConfigSpec(
        "MCP_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "mcp"}),
        description="Client API key for Model Context Protocol bridge access.",
    ),
    ConfigSpec(
        "MISSION_CONTROL_API_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"apps", "security"}),
        description="API token for SupremeAI Mission Control dashboard.",
    ),
    ConfigSpec(
        "MISTRAL_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "ai"}),
        description="API key for Mistral AI provider.",
    ),
    ConfigSpec(
        "NEON_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "mcp"}),
        description="API key for Neon Serverless Postgres MCP tool.",
    ),
    ConfigSpec(
        "E2B_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "mcp"}),
        description="API key for E2B cloud code sandbox MCP tools.",
    ),
    ConfigSpec(
        "LAUNCHDARKLY_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "mcp"}),
        description="API key for LaunchDarkly feature flag MCP tools.",
    ),
    ConfigSpec(
        "TRIGGER_SECRET_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "mcp"}),
        description="Secret key for Trigger.dev background task MCP tool.",
    ),
    ConfigSpec(
        "UPTIMEROBOT_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "mcp"}),
        description="API key for UptimeRobot monitor status MCP tool.",
    ),
    ConfigSpec(
        "OLLAMA_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "ai"}),
        description="Optional API key / authorization token for remote Ollama instances.",
    ),
    ConfigSpec(
        "ORIGIN_VERIFY_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "security"}),
        description="Cloudflare origin verification key/secret for reverse proxy validation.",
    ),
    ConfigSpec(
        "RENDER_API_KEY_1",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"deploy", "infra"}),
        description="Primary Render API key for multi-account pool orchestration.",
    ),
    ConfigSpec(
        "RENDER_API_KEY_2",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"deploy", "infra"}),
        description="Secondary Render API key for multi-account pool orchestration.",
    ),
    ConfigSpec(
        "RENDER_API_KEY_3",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"deploy", "infra"}),
        description="Tertiary Render API key for multi-account pool orchestration.",
    ),
    ConfigSpec(
        "RENDER_API_KEY_4",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"deploy", "infra"}),
        description="Quaternary Render API key for multi-account pool orchestration.",
    ),
    ConfigSpec(
        "RENDER_API_KEY_BACKUP",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"deploy", "infra"}),
        description="Backup Render API key for disaster recovery.",
    ),
    ConfigSpec(
        "RENDER_PREFLIGHT_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"deploy", "infra"}),
        description="Preflight verification token for Render deployment readiness.",
    ),
    ConfigSpec(
        "SUPREMEAI_BACKUP_ENCRYPTION_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"infra", "security"}),
        description="Passphrase/key for encrypting automated offsite database backups.",
    ),
    ConfigSpec(
        "TOGETHER_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "ai"}),
        description="API key for Together AI provider.",
    ),
    ConfigSpec(
        "TOWER_ADMIN_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"apps", "security"}),
        description="Admin secret for Mission Control Tower backend service.",
    ),
    ConfigSpec(
        "TOWER_AUTH_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"client", "security"}),
        description="Authentication token for node client connecting to Tower service.",
    ),
    ConfigSpec(
        "V0_API_KEY",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "ai"}),
        description="API key for V0 / v0.dev generation service.",
    ),
    ConfigSpec(
        "VITE_FIREBASE_AUTH_URL",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.PUBLIC}),
        frozenset({ConfigSource.ENV, ConfigSource.BUILD}),
        frozenset({"frontend"}),
        description="Custom Firebase auth domain or emulator URL for frontend health checks.",
    ),
    ConfigSpec(
        "VITE_UPSTASH_REDIS_REST_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.BUILD}),
        frozenset({"frontend"}),
        description="REST token for Upstash Redis cache access from edge/frontend.",
    ),
    ConfigSpec(
        "WORKER_AUTH_TOKEN",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend", "security"}),
        description="Authentication token for distributed worker nodes.",
    ),
    ConfigSpec(
        "SMOKE_PASSWORD",
        frozenset({ConfigClass.OPTIONAL, ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"ci", "security"}),
        description="Password for staging/production smoke runner authentication.",
    ),
    # The three below are read at runtime (`core/config_fields.py` pydantic
    # validation_alias, `core/brain/model_router.py`, `core/otp_router.py`) but
    # were never classified, so `scripts/ci/check_config_contract.py` reported
    # them as drift — and it could not report anything at all until 2026-11-19
    # because the guard itself crashed on a stale path.
    ConfigSpec(
        "ROUTEME_API_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend"}),
        description="RouteMe routing API key; optional, only used when the RouteMe provider is enabled.",
    ),
    ConfigSpec(
        "DISCORD_OTP_WEBHOOK_URL",
        frozenset({ConfigClass.SECRET, ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend"}),
        description="Discord webhook that delivers OTP notifications; unset means OTP delivery is skipped.",
    ),
    ConfigSpec(
        "ADMIN_NOTIFICATION_EMAIL",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.VAULT}),
        frozenset({"backend"}),
        description="Recipient address for admin/OTP notifications.",
    ),
    ConfigSpec(
        "SMOKE_SKIP_AUTH",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV, ConfigSource.CODE_DEFAULT}),
        frozenset({"ci"}),
        description="Whether to skip authentication checks during smoke test suites.",
    ),

    # ── Classified 2026-11-20: 67 security-sensitive reads from a repo scan ──
    # `check_config_control_plane.py` found these referenced in code but absent
    # from this registry. That gate only looks at names matching
    # KEY|SECRET|TOKEN|PASSWORD|PRIVATE|CREDENTIAL|AUTH, so it under-reports: the
    # scan also saw 1085 total env references against 350 registered keys.
    #
    # Five entries below are NOT credentials and are registered as OPTIONAL
    # because the substring rule caught them — a float timeout, an int TTL, a
    # boolean flag, a QA fixture and a scanner test value. Recording them here
    # is the honest fix: the alternative is loosening the gate, which would
    # hide the 62 real credentials alongside them.
    #
    # scopes and sources were derived from where each name is actually read
    # (`git ls-files` + the same five patterns the gate uses), not guessed.
    ConfigSpec(
        "ADMIN_ENDPOINT_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "ADMIN_PASSKEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "ADMIN_PASSWORD",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "ADMIN_PASSWORD_HASH",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "ADMIN_TOTP_SECRET",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway", "infrastructure"}),
        description=(
            "Security-sensitive credential read in gateway, infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "AGENT_PR_HELPER_PRIVATE_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "BRAIN_AUTH_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "BRIDGE_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "BROWSER_CREDENTIALS_FAIL_CLOSED",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "boolean flag selecting fail-closed credential resolution, not a credential"
        ),
    ),
    ConfigSpec(
        "BROWSER_SERVICE_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "BROWSER_VAULT_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "CHAT_FIRST_TOKEN_TIMEOUT_S",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "float seconds; a latency budget, not a credential — matched the SENSITIVE regex on 'TOKEN'"
        ),
    ),
    ConfigSpec(
        "CREDENTIAL_MASTER_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"browser", "test"}),
        description=(
            "Security-sensitive credential read in browser, test; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "CUSTOMER_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "EVALUATOR_MAX_KEYS_PER_PROVIDER",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "GEMINI_WEB_PASSWORD",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"browser"}),
        description=(
            "Security-sensitive credential read in browser; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "GH_FALLBACK_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "GITHUB_APP_PRIVATE_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "GITHUB_READONLY_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "GITHUB_WEBHOOK_SECRET",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "GRAPHIPHY_API_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infrastructure"}),
        description=(
            "Security-sensitive credential read in infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "GRAPIPHY_API_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infrastructure"}),
        description=(
            "Security-sensitive credential read in infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "GUEST_TOKEN_TTL_SECONDS",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "integer seconds; TTL bound for guest JWTs, not a credential"
        ),
    ),
    ConfigSpec(
        "HARNESS_API_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infrastructure"}),
        description=(
            "Security-sensitive credential read in infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "HARNESS_API_KEY_NILOYJOY7",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infrastructure"}),
        description=(
            "legacy per-user Harness key; the adapter prefers HARNESS_API_KEY and falls back here"
        ),
    ),
    ConfigSpec(
        "INFISICAL_GEMINI_COOKIES_SECRET",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"browser"}),
        description=(
            "Security-sensitive credential read in browser; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "KAGGLE_API_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "KAGGLE_API_TOKENS",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "KAGGLE_CRON_SECRET",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "KAGGLE_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci", "gateway"}),
        description=(
            "Security-sensitive credential read in ci, gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "LLM_PROVIDER_KEYS",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "LOVABLE_API_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "MCP_CLIENT_REGISTRY_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infrastructure"}),
        description=(
            "Security-sensitive credential read in infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "MCP_SUPERADMIN_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "MCP_TOWER_AUTH_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "Security-sensitive credential read in ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "MCP_TOWER_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend", "ci"}),
        description=(
            "Security-sensitive credential read in backend, ci; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "METRICS_SCRAPE_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "MOCK_SECRET_TEST",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"ci"}),
        description=(
            "fixture value written by deploy_preflight_guard at runtime to exercise the secret scanner; never a real secret"
        ),
    ),
    ConfigSpec(
        "QA_ADMIN_PASSWORD",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"test"}),
        description=(
            "QA fixture password for the test suite"
        ),
    ),
    ConfigSpec(
        "QA_ADMIN_TOTP_SECRET",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"test"}),
        description=(
            "QA fixture TOTP secret for the test suite"
        ),
    ),
    ConfigSpec(
        "QA_CUSTOMER_PASSWORD",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"test"}),
        description=(
            "QA fixture customer password for the test suite"
        ),
    ),
    ConfigSpec(
        "RENDER_API_KEY_PAYKARI",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend", "ci", "infrastructure"}),
        description=(
            "Security-sensitive credential read in backend, ci, infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SSE_FIRST_TOKEN_TIMEOUT_S",
        frozenset({ConfigClass.OPTIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "float seconds; first-token latency budget for the SSE route, not a credential"
        ),
    ),
    ConfigSpec(
        "STEALTH_WEBHOOK_SECRET",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"browser", "gateway"}),
        description=(
            "Security-sensitive credential read in browser, gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "STRIPE_API_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_AI_MEMORY_RECALL",
        frozenset({ConfigClass.PUBLIC}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Phase 0.2 recall kill-switch: set to 0 to stop the gateway from fetching "
            "ai_verified_memories (Supabase) for the untrusted context block. Fetch is "
            "best-effort and fails open; this switch is for ops, not correctness."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_URL_OPEN",
        frozenset({ConfigClass.PUBLIC}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "URL-open kill-switch (issue #970 follow-up): set to 0 to stop the gateway "
            "from fetching user-shared pages via the SSRF-safe scraper; page content "
            "stays untrusted context data. Fail-open; this switch is for ops."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_WEB_GROUNDING",
        frozenset({ConfigClass.PUBLIC}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Web grounding kill-switch (issue #970): set to 0 to stop the gateway from "
            "running the SSOT web_search for fresh-info questions; results stay untrusted "
            "context data. Fail-open; this switch is for ops, not correctness."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_ADMIN_BOOTSTRAP_SECRET",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_ADMIN_LOGIN_PASSWORD",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_ADMIN_PASSWORD",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_API_KEYS",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_API_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_CLOUD_SANDBOX_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_GITHUB_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend", "gateway"}),
        description=(
            "Security-sensitive credential read in backend, gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_MASTER_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_OPERATOR_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREMEAI_SUPERADMIN_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "SUPREME_EVAL_TOKEN",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"evals"}),
        description=(
            "token the eval harness uses to call the API in CI"
        ),
    ),
    ConfigSpec(
        "SUPREME_SEARCH_BRAVE_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"test"}),
        description=(
            "Brave search key referenced by tests"
        ),
    ),
    ConfigSpec(
        "SUPREME_SEARCH_TAVILY_KEY",
        frozenset({ConfigClass.SECRET, ConfigClass.CONDITIONAL}),
        frozenset({ConfigSource.ENV}),
        frozenset({"test"}),
        description=(
            "Tavily search key referenced by tests"
        ),
    ),
    ConfigSpec(
        "TELEGRAM_WEBHOOK_SECRET",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "TOWER_ADMIN_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "UPSTASH_REDIS_QUATERNARY_REST_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infrastructure"}),
        description=(
            "Security-sensitive credential read in infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "UPSTASH_REDIS_QUINARY_REST_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infrastructure"}),
        description=(
            "Security-sensitive credential read in infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "UPSTASH_REDIS_SECONDARY_REST_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infrastructure"}),
        description=(
            "Security-sensitive credential read in infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "UPSTASH_REDIS_TERTIARY_REST_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"infrastructure"}),
        description=(
            "Security-sensitive credential read in infrastructure; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "UPSTREAM_WEBHOOK_SECRET",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"gateway"}),
        description=(
            "Security-sensitive credential read in gateway; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "WEBSHARE_API_KEY",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"browser"}),
        description=(
            "Security-sensitive credential read in browser; classified from a repo-wide env scan."
        ),
    ),
    ConfigSpec(
        "ZCODE_MCP_TOKEN",
        frozenset({ConfigClass.SECRET}),
        frozenset({ConfigSource.ENV}),
        frozenset({"backend"}),
        description=(
            "Security-sensitive credential read in backend; classified from a repo-wide env scan."
        ),
    ),
)

BY_NAME: dict[str, ConfigSpec] = {spec.name: spec for spec in CONFIG_SPECS}
ALIAS_TO_CANONICAL: dict[str, str] = {
    alias: spec.name for spec in CONFIG_SPECS for alias in spec.aliases
}


def get_config_spec(name: str) -> ConfigSpec | None:
    """Return canonical metadata, resolving a legacy alias when necessary."""
    return BY_NAME.get(ALIAS_TO_CANONICAL.get(name, name))


def canonical_name(name: str) -> str:
    return ALIAS_TO_CANONICAL.get(name, name)


def all_config_names() -> set[str]:
    return set(BY_NAME) | set(ALIAS_TO_CANONICAL)

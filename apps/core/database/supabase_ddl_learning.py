"""Boot-time DDL: persistent learning store / browser credentials / Render account tables.

Split verbatim out of ``supabase_client.py`` (line-budget hotspot). Order matters
(tables before their indexes); ``SupabaseDB.get_bootstrap_statements`` concatenates
the parts in the original order: platform → agents → learning. Data only — no logic.
"""

STATEMENTS: tuple[str, ...] = (
    # =========================================================================
    # Sprint 2 — Persistent Learning Store (Self-Evolution Zero-Cost plan).
    # PRIVACY RULE: none of the learning_* / task_outcomes / feedback_events /
    # fitness_snapshots / provider_metrics / skill_metrics / prompt_candidates /
    # improvement_* tables store raw prompt or response content — ONLY hashes
    # (error_hash, template_hash), coarse categories (error_class, task_type,
    # feedback_type) and numeric metrics. The `feedback` column on
    # learning_events is a categorical tag (e.g. 'thumbs_up'), never user text.
    # Prompt/response bodies MUST NEVER be written to these tables.
    # =========================================================================
    "-- PRIVACY: learning tables store hashes/categories/metrics only — NO raw prompt/response content.\n"
    "CREATE TABLE IF NOT EXISTS learning_events ("
    "id BIGSERIAL PRIMARY KEY,"
    "event_id UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,"
    "ts TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),"
    "tenant_id TEXT,"
    "session_id TEXT,"
    "request_id TEXT,"
    "task_type TEXT,"
    "skill_id TEXT,"
    "provider TEXT,"
    "model TEXT,"
    "success BOOLEAN,"
    "latency_ms INTEGER,"
    "input_tokens INTEGER,"
    "output_tokens INTEGER,"
    "estimated_cost DOUBLE PRECISION,"
    "actual_cost DOUBLE PRECISION,"
    "error_class TEXT,"
    "error_hash TEXT,"
    "cache_hit BOOLEAN,"
    "feedback TEXT,"
    "metadata JSONB NOT NULL DEFAULT '{}'::jsonb"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_learning_events_ts ON learning_events (ts DESC);",
    "CREATE INDEX IF NOT EXISTS idx_learning_events_provider_ts ON learning_events (provider, ts DESC);",
    "CREATE INDEX IF NOT EXISTS idx_learning_events_model_ts ON learning_events (model, ts DESC);",
    "CREATE INDEX IF NOT EXISTS idx_learning_events_task_type_ts ON learning_events (task_type, ts DESC);",
    "CREATE INDEX IF NOT EXISTS idx_learning_events_error_hash ON learning_events (error_hash);",
    "CREATE INDEX IF NOT EXISTS idx_learning_events_request_id ON learning_events (request_id);",
    "CREATE INDEX IF NOT EXISTS idx_learning_events_tenant_ts ON learning_events (tenant_id, ts DESC);",
    "CREATE TABLE IF NOT EXISTS task_outcomes ("
    "id BIGSERIAL PRIMARY KEY,"
    "ts TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "tenant_id TEXT,"
    "task_type TEXT,"
    "skill_id TEXT,"
    "provider TEXT,"
    "model TEXT,"
    "success BOOLEAN,"
    "latency_ms INTEGER,"
    "tokens_total INTEGER,"
    "cost DOUBLE PRECISION,"
    "quality DOUBLE PRECISION,"
    "metadata JSONB DEFAULT '{}'::jsonb"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_task_outcomes_ts ON task_outcomes (ts DESC);",
    "CREATE INDEX IF NOT EXISTS idx_task_outcomes_task_type_ts ON task_outcomes (task_type, ts);",
    "CREATE INDEX IF NOT EXISTS idx_task_outcomes_provider_ts ON task_outcomes (provider, ts);",
    "CREATE TABLE IF NOT EXISTS fitness_snapshots ("
    "id BIGSERIAL PRIMARY KEY,"
    "ts TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "subject_type TEXT NOT NULL,"
    "subject_id TEXT NOT NULL,"
    "composite DOUBLE PRECISION NOT NULL,"
    "components JSONB DEFAULT '{}'::jsonb,"
    "sample_size INTEGER"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_fitness_snapshots_subject_ts ON fitness_snapshots (subject_type, subject_id, ts DESC);",
    "CREATE TABLE IF NOT EXISTS provider_metrics ("
    "id BIGSERIAL PRIMARY KEY,"
    "window_start TIMESTAMP WITH TIME ZONE NOT NULL,"
    "provider TEXT NOT NULL,"
    "model TEXT NOT NULL,"
    "requests INTEGER DEFAULT 0,"
    "successes INTEGER DEFAULT 0,"
    "failures INTEGER DEFAULT 0,"
    "rate_limited INTEGER DEFAULT 0,"
    "latency_p50_ms INTEGER,"
    "latency_p95_ms INTEGER,"
    "estimated_cost DOUBLE PRECISION DEFAULT 0,"
    "actual_cost DOUBLE PRECISION DEFAULT 0,"
    "updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "UNIQUE (window_start, provider, model)"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_provider_metrics_provider_window ON provider_metrics (provider, window_start DESC);",
    "CREATE TABLE IF NOT EXISTS skill_metrics ("
    "id BIGSERIAL PRIMARY KEY,"
    "window_start TIMESTAMP WITH TIME ZONE NOT NULL,"
    "skill_id TEXT NOT NULL,"
    "task_type TEXT,"
    "requests INTEGER DEFAULT 0,"
    "successes INTEGER DEFAULT 0,"
    "failures INTEGER DEFAULT 0,"
    "rate_limited INTEGER DEFAULT 0,"
    "latency_p50_ms INTEGER,"
    "latency_p95_ms INTEGER,"
    "estimated_cost DOUBLE PRECISION DEFAULT 0,"
    "actual_cost DOUBLE PRECISION DEFAULT 0,"
    "updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "UNIQUE (window_start, skill_id)"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_skill_metrics_skill_window ON skill_metrics (skill_id, window_start DESC);",
    "CREATE TABLE IF NOT EXISTS feedback_events ("
    "id BIGSERIAL PRIMARY KEY,"
    "ts TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "tenant_id TEXT,"
    "session_id TEXT,"
    "request_id TEXT,"
    "task_type TEXT,"
    "skill_id TEXT,"
    "provider TEXT,"
    "model TEXT,"
    "feedback_type TEXT NOT NULL CHECK (feedback_type IN ('thumbs_up','thumbs_down','retry','regenerate','follow_up','correction')),"
    "weight DOUBLE PRECISION DEFAULT 1.0,"
    "metadata JSONB DEFAULT '{}'::jsonb"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_feedback_events_ts ON feedback_events (ts DESC);",
    "CREATE INDEX IF NOT EXISTS idx_feedback_events_type_ts ON feedback_events (feedback_type, ts);",
    "CREATE INDEX IF NOT EXISTS idx_feedback_events_skill_ts ON feedback_events (skill_id, ts);",
    "CREATE INDEX IF NOT EXISTS idx_feedback_events_provider_ts ON feedback_events (provider, ts);",
    "CREATE TABLE IF NOT EXISTS prompt_candidates ("
    "id BIGSERIAL PRIMARY KEY,"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "template_id TEXT,"
    "parent_version TEXT,"
    "task_type TEXT,"
    "template_hash TEXT NOT NULL,"
    "status TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (status IN ('PROPOSED','SHADOW','LIMITED','PROMOTED','REJECTED','ROLLED_BACK')),"
    "metrics JSONB DEFAULT '{}'::jsonb,"
    "metadata JSONB DEFAULT '{}'::jsonb"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_prompt_candidates_status ON prompt_candidates (status);",
    "CREATE INDEX IF NOT EXISTS idx_prompt_candidates_task_type_created ON prompt_candidates (task_type, created_at DESC);",
    "CREATE TABLE IF NOT EXISTS improvement_proposals ("
    "id BIGSERIAL PRIMARY KEY,"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "proposal_type TEXT NOT NULL,"
    "target TEXT NOT NULL,"
    "reason TEXT,"
    "expected_benefit TEXT,"
    "risk TEXT,"
    "status TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (status IN ('PROPOSED','STATIC_CHECKED','SECURITY_CHECKED','TESTED','BENCHMARKED','CANARY','PROMOTED','REJECTED','ROLLED_BACK')),"
    "proposal JSONB DEFAULT '{}'::jsonb,"
    "baseline JSONB DEFAULT '{}'::jsonb,"
    "rollback_target JSONB,"
    "created_by TEXT,"
    "reviewed_by TEXT"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_improvement_proposals_status ON improvement_proposals (status);",
    "CREATE INDEX IF NOT EXISTS idx_improvement_proposals_type_target ON improvement_proposals (proposal_type, target);",
    "CREATE INDEX IF NOT EXISTS idx_improvement_proposals_created ON improvement_proposals (created_at DESC);",
    "CREATE TABLE IF NOT EXISTS improvement_runs ("
    "id BIGSERIAL PRIMARY KEY,"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "proposal_id BIGINT REFERENCES improvement_proposals(id) ON DELETE CASCADE,"
    "run_type TEXT NOT NULL CHECK (run_type IN ('BASELINE','SHADOW','CANARY','PROMOTION','ROLLBACK')),"
    "result TEXT,"
    "metrics JSONB DEFAULT '{}'::jsonb,"
    "notes TEXT"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_improvement_runs_proposal_created ON improvement_runs (proposal_id, created_at DESC);",
    # Encrypted browser credentials store (owner-scoped with RLS & audit fields)
    "CREATE TABLE IF NOT EXISTS browser_credentials ("
    "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
    "owner_id TEXT NOT NULL,"
    "provider TEXT NOT NULL,"
    "label TEXT NOT NULL,"
    "encrypted_secret TEXT NOT NULL,"
    "key_ref TEXT,"
    "secret_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,"
    "is_revoked BOOLEAN NOT NULL DEFAULT FALSE,"
    "revoked_at TIMESTAMP WITH TIME ZONE,"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_browser_credentials_owner_id ON browser_credentials (owner_id);",
    "CREATE INDEX IF NOT EXISTS idx_browser_credentials_provider ON browser_credentials (provider);",
    "CREATE INDEX IF NOT EXISTS idx_browser_credentials_is_revoked ON browser_credentials (is_revoked);",
    # Render account states and preflight audit events
    "CREATE TABLE IF NOT EXISTS render_account_states ("
    "id VARCHAR(36) PRIMARY KEY,"
    "account_key VARCHAR(120) NOT NULL UNIQUE,"
    "role VARCHAR(80) NOT NULL,"
    "plan VARCHAR(40) NOT NULL DEFAULT 'unknown',"
    "status VARCHAR(32) NOT NULL DEFAULT 'unknown',"
    "reason VARCHAR(120),"
    "usage_minutes DOUBLE PRECISION,"
    "usage_period_start TIMESTAMP WITH TIME ZONE,"
    "recheck_at TIMESTAMP WITH TIME ZONE,"
    "last_checked_at TIMESTAMP WITH TIME ZONE,"
    "last_error TEXT,"
    "retry_count INTEGER NOT NULL DEFAULT 0,"
    "metadata JSONB DEFAULT '{}'::jsonb,"
    "created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),"
    "updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()"
    ");",
    "CREATE INDEX IF NOT EXISTS ix_render_account_states_status_recheck ON render_account_states (status, recheck_at);",
    "CREATE TABLE IF NOT EXISTS render_preflight_events ("
    "id VARCHAR(36) PRIMARY KEY,"
    "account_key VARCHAR(120) NOT NULL,"
    "status VARCHAR(32) NOT NULL,"
    "reason VARCHAR(120),"
    "usage_minutes DOUBLE PRECISION,"
    "observed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),"
    "metadata JSONB DEFAULT '{}'::jsonb"
    ");",
    "CREATE INDEX IF NOT EXISTS ix_render_preflight_events_account_observed ON render_preflight_events (account_key, observed_at);",
)

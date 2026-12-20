-- Two-stage AI Decision Evidence -> Candidate DB -> Verified Memory
-- Stage 1: Unverified records land in ai_decision_candidates (pending_verification).
-- Stage 2: Only independently verified & approved records promote to ai_verified_memories.

CREATE TABLE IF NOT EXISTS ai_decision_candidates (
    id BIGSERIAL PRIMARY KEY,
    repo TEXT NOT NULL,
    source_kind TEXT NOT NULL CHECK (source_kind IN ('commit', 'issue', 'pr')),
    source_number BIGINT NOT NULL DEFAULT 0,
    commit_sha TEXT,
    agent TEXT NOT NULL,
    task_type TEXT NOT NULL,
    task_ref TEXT NOT NULL,
    decision TEXT NOT NULL,
    reason TEXT NOT NULL,
    record_json JSONB NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_verification'
        CHECK (status IN ('pending_verification', 'approved', 'rejected', 'superseded')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    verified_at TIMESTAMPTZ,
    verified_by TEXT
);

CREATE INDEX IF NOT EXISTS idx_ai_decision_candidates_status
    ON ai_decision_candidates (status, created_at DESC);

CREATE TABLE IF NOT EXISTS ai_verified_memories (
    id BIGSERIAL PRIMARY KEY,
    candidate_id BIGINT NOT NULL UNIQUE REFERENCES ai_decision_candidates(id) ON DELETE CASCADE,
    task_family TEXT,
    decision TEXT NOT NULL,
    reasoning_pattern JSONB,
    promoted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    promoted_by TEXT NOT NULL
);

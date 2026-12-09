"""Boot-time DDL: agent history / evolution / wallet / knowledge / automation tables.

Split verbatim out of ``supabase_client.py`` (line-budget hotspot). Order matters
(tables before their indexes); ``SupabaseDB.get_bootstrap_statements`` concatenates
the parts in the original order: platform → agents → learning. Data only — no logic.
"""

STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS task_history ("
    "id SERIAL PRIMARY KEY,"
    "task TEXT NOT NULL,"
    "approach TEXT NOT NULL,"
    "result TEXT NOT NULL,"
    "success BOOLEAN NOT NULL,"
    "created_at TIMESTAMP WITH TIME ZONE NOT NULL"
    ");",
    "CREATE TABLE IF NOT EXISTS skill_proposals ("
    "id SERIAL PRIMARY KEY,"
    "skill_name TEXT NOT NULL,"
    "source_pattern TEXT,"
    "generated_code TEXT,"
    "status TEXT DEFAULT 'proposed',"
    "created_at TIMESTAMP WITH TIME ZONE NOT NULL,"
    "registered_at TIMESTAMP WITH TIME ZONE"
    ");",
    "CREATE TABLE IF NOT EXISTS feedback_loop ("
    "id SERIAL PRIMARY KEY,"
    "session_id TEXT NOT NULL,"
    "query TEXT,"
    "retrieved_chunks TEXT,"
    "user_rating REAL,"
    "adjusted BOOLEAN DEFAULT FALSE,"
    "created_at TIMESTAMP WITH TIME ZONE NOT NULL"
    ");",
    "CREATE TABLE IF NOT EXISTS evolution_logs (id SERIAL PRIMARY KEY,event JSONB NOT NULL,created_at TIMESTAMP WITH TIME ZONE NOT NULL);",
    # বাংলা মন্তব্য: ডিস্ট্রিবিউটেড এবং সার্ভারলেস ব্যালেন্স ট্র্যাকিং ও অপটিমিস্টিক লক সাপোর্টের জন্য স্কিমা বুটস্ট্র্যাপ
    "CREATE TABLE IF NOT EXISTS user_wallets ("
    "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
    "user_id VARCHAR(255) NOT NULL UNIQUE,"
    "balance_usd NUMERIC(10, 6) NOT NULL DEFAULT 0.000000,"
    "monthly_allowance_usd NUMERIC(10, 6) NOT NULL DEFAULT 0.000000,"
    "version INTEGER NOT NULL DEFAULT 1,"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()"
    ");",
    "CREATE TABLE IF NOT EXISTS transaction_ledger ("
    "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
    "transaction_id VARCHAR(255) NOT NULL UNIQUE,"
    "user_id VARCHAR(255) NOT NULL,"
    "amount_usd NUMERIC(10, 6) NOT NULL,"
    "transaction_type VARCHAR(50) NOT NULL,"
    "description VARCHAR(500),"
    "timestamp TIMESTAMP WITH TIME ZONE DEFAULT NOW()"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_user_time ON transaction_ledger (user_id, timestamp);",
    # বাংলা মন্তব্য: স্বয়ংক্রিয় স্কিল ইভোলিউশন ফিটনেস ট্র্যাকিং ও প্রপোজাল ম্যানেজমেন্ট DDL
    "CREATE TABLE IF NOT EXISTS skill_fitness ("
    "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
    "skill_name VARCHAR(255) NOT NULL UNIQUE,"
    "success_count INTEGER NOT NULL DEFAULT 0,"
    "failure_count INTEGER NOT NULL DEFAULT 0,"
    "fitness_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,"
    "last_run_at TIMESTAMP WITH TIME ZONE,"
    "version INTEGER NOT NULL DEFAULT 1,"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()"
    ");",
    "CREATE TABLE IF NOT EXISTS code_proposals ("
    "id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
    "proposal_id VARCHAR(255) NOT NULL UNIQUE,"
    "skill_name VARCHAR(255) NOT NULL,"
    "generated_code TEXT NOT NULL,"
    "ast_validated BOOLEAN NOT NULL DEFAULT FALSE,"
    "ci_passed BOOLEAN NOT NULL DEFAULT FALSE,"
    "status VARCHAR(50) NOT NULL DEFAULT 'proposed',"
    "metadata_json JSONB DEFAULT '{}'::jsonb,"
    "version INTEGER NOT NULL DEFAULT 1,"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_proposal_status ON code_proposals (status);",
    "CREATE INDEX IF NOT EXISTS idx_skill_fitness_score ON skill_fitness (fitness_score DESC);",
    # বাংলা মন্তব্য: pgvector এক্সটেনশন সক্রিয় করা এবং learned_facts টেবিলে ভেক্টর এমবেডিং ও RPC ফাংশন যুক্ত করা।
    "CREATE EXTENSION IF NOT EXISTS vector;",
    # G5.2 reaudit 2026-11-26: dims aligned to 384 (core/embeddings.py _PG_DIM,
    # issue #442). Old 1536 DDL contradicted runtime writes/queries. Existing
    # prod columns still vector(1536) need a one-time operator migration —
    # NOT auto-run here (blind cast would reject non-384 rows).
    "ALTER TABLE learned_facts ADD COLUMN IF NOT EXISTS embedding vector(384);",
    """
            CREATE OR REPLACE FUNCTION match_learned_facts (
                query_embedding vector(384),
                match_threshold float,
                match_count int
            )
            RETURNS TABLE (
                id text,
                content jsonb,
                tags jsonb,
                similarity float
            )
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RETURN QUERY
                SELECT
                    learned_facts.id,
                    learned_facts.content,
                    learned_facts.tags,
                    1 - (learned_facts.embedding <=> query_embedding) AS similarity
                FROM learned_facts
                WHERE 1 - (learned_facts.embedding <=> query_embedding) > match_threshold
                ORDER BY learned_facts.embedding <=> query_embedding
                LIMIT match_count;
            END;
            $$;
            """,
    # গ্যাপ ফিক্স: skills/core_knowledge_qa.py এখন real pgvector সার্চ করে — এই টেবিল ও RPC
    # ফাংশনটি সেই সার্চের backing store। namespace কলাম দিয়ে role-based ফিল্টারিং (Admin
    # বনাম Standard_User) নিশ্চিত হয়।
    "CREATE TABLE IF NOT EXISTS knowledge_base ("
    "id VARCHAR(255) PRIMARY KEY,"
    "namespace VARCHAR(255) NOT NULL,"
    "content TEXT NOT NULL,"
    "source VARCHAR(500) NOT NULL,"
    "embedding vector(384),"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_knowledge_base_namespace ON knowledge_base (namespace);",
    """
            CREATE OR REPLACE FUNCTION match_knowledge_base (
                query_embedding vector(384),
                match_namespace text,
                match_threshold float,
                match_count int
            )
            RETURNS TABLE (
                id text,
                content text,
                source text,
                similarity float
            )
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RETURN QUERY
                SELECT
                    knowledge_base.id,
                    knowledge_base.content,
                    knowledge_base.source,
                    1 - (knowledge_base.embedding <=> query_embedding) AS similarity
                FROM knowledge_base
                WHERE knowledge_base.namespace = match_namespace
                  AND 1 - (knowledge_base.embedding <=> query_embedding) > match_threshold
                ORDER BY knowledge_base.embedding <=> query_embedding
                LIMIT match_count;
            END;
            $$;
            """,
    # PATCH v4 (2026-08-30): Add automation_executions tables to bootstrap.
    # Production logs showed `relation "automation_executions" does not exist`
    # every cleanup cycle. Migration a1b2c3d4e5f6 exists but is never applied
    # at boot (no `alembic upgrade head` in startup). Boot-time DDL is the
    # only path that actually runs in production, so we mirror the migration
    # DDL here. Column types match `models/automation_execution.py` to avoid
    # Alembic drift if/when migrations are wired into deploy.
    "CREATE TABLE IF NOT EXISTS automation_executions ("
    "id VARCHAR(36) PRIMARY KEY,"
    "event_id VARCHAR(36) NOT NULL,"
    "idempotency_key VARCHAR(100),"
    "workflow_key VARCHAR(100) NOT NULL,"
    "provider VARCHAR(50) NOT NULL,"
    "status VARCHAR(50) DEFAULT 'PENDING',"
    "attempt INTEGER DEFAULT 1,"
    "started_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "completed_at TIMESTAMP WITH TIME ZONE,"
    "duration_ms INTEGER,"
    "http_status INTEGER,"
    "external_execution_id VARCHAR(100),"
    "trace_id VARCHAR(100),"
    "error_code VARCHAR(100),"
    "error_message VARCHAR(1024),"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()"
    ");",
    # #1506: index names match the model/alembic (`ix_*`); the old `idx_*`
    # names created a second, identical index next to the alembic one.
    "CREATE INDEX IF NOT EXISTS ix_automation_executions_event_id ON automation_executions (event_id);",
    "CREATE INDEX IF NOT EXISTS idx_automation_executions_idempotency_key ON automation_executions (idempotency_key);",
    "CREATE INDEX IF NOT EXISTS ix_automation_executions_workflow_key ON automation_executions (workflow_key);",
    "CREATE INDEX IF NOT EXISTS ix_automation_executions_status ON automation_executions (status);",
    "CREATE INDEX IF NOT EXISTS ix_automation_executions_trace_id ON automation_executions (trace_id);",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_automation_workflow_idempotency ON automation_executions (workflow_key, idempotency_key);",
    "CREATE TABLE IF NOT EXISTS automation_execution_attempts ("
    "id VARCHAR(36) PRIMARY KEY,"
    "execution_id VARCHAR(36) NOT NULL REFERENCES automation_executions(id) ON DELETE CASCADE,"
    "attempt INTEGER DEFAULT 1 NOT NULL,"
    "status VARCHAR(50) DEFAULT 'PENDING',"
    "started_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),"
    "completed_at TIMESTAMP WITH TIME ZONE,"
    "duration_ms INTEGER,"
    "http_status INTEGER,"
    "error_code VARCHAR(100),"
    "error_message VARCHAR(1024),"
    "created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()"
    ");",
    "CREATE INDEX IF NOT EXISTS idx_automation_execution_attempts_execution_id ON automation_execution_attempts (execution_id);",
)

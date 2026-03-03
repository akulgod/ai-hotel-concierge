-- schema.sql — PostgreSQL 16 DDL for AI Hotel Concierge
-- Designed for first-time initialization. Run once on a fresh database.

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ─────────────────────────────────────────
-- ENUM TYPES
-- ─────────────────────────────────────────

DO $$ BEGIN
    CREATE TYPE call_status AS ENUM ('active', 'completed', 'abandoned');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE processing_status AS ENUM ('pending', 'processing', 'completed', 'failed');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE sync_attempt_status AS ENUM ('success', 'failure', 'pending');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- ─────────────────────────────────────────
-- SHARED TRIGGER FUNCTION
-- Automatically stamps updated_at on every UPDATE.
-- ─────────────────────────────────────────

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;

-- ─────────────────────────────────────────
-- CALLS
-- Central table; one row per call session.
-- call_id is TEXT (not UUID) because the runtime emits strings like "daily-<room-name>".
-- ─────────────────────────────────────────

CREATE TABLE IF NOT EXISTS calls (
    call_id             TEXT             PRIMARY KEY,
    room_number         TEXT             NOT NULL DEFAULT '',
    call_start_time     TIMESTAMPTZ      NOT NULL,
    call_end_time       TIMESTAMPTZ,
    handled_by          TEXT             NOT NULL DEFAULT '',  -- LLM model name e.g. "gpt-4.1"
    status              call_status      NOT NULL DEFAULT 'active',
    primary_intent      TEXT,
    intent_confidence   DOUBLE PRECISION,
    resolution_summary  TEXT,
    callback_requested  BOOLEAN          NOT NULL DEFAULT FALSE,
    created_at          TIMESTAMPTZ      NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ      NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_calls_room_number ON calls (room_number);
CREATE INDEX IF NOT EXISTS idx_calls_status      ON calls (status);
CREATE INDEX IF NOT EXISTS idx_calls_start_time  ON calls (call_start_time DESC);

DROP TRIGGER IF EXISTS trg_calls_updated_at ON calls;
CREATE TRIGGER trg_calls_updated_at
    BEFORE UPDATE ON calls
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ─────────────────────────────────────────
-- CALL_MESSAGES
-- One row per transcript turn (user or assistant).
-- ─────────────────────────────────────────

CREATE TABLE IF NOT EXISTS call_messages (
    message_id      UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    call_id         TEXT        NOT NULL REFERENCES calls (call_id) ON DELETE CASCADE,
    speaker         TEXT        NOT NULL CHECK (speaker IN ('user', 'assistant')),
    message_text    TEXT        NOT NULL DEFAULT '',
    sequence_number INTEGER     NOT NULL,
    turn_latency_ms INTEGER     NOT NULL DEFAULT 0,   -- ms from user_turn_stopped to assistant_turn_stopped; 0 for user rows
    timestamp       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_call_messages_call_sequence UNIQUE (call_id, sequence_number)
);

-- Idempotent migration for existing databases
ALTER TABLE call_messages
    ADD COLUMN IF NOT EXISTS turn_latency_ms INTEGER NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_call_messages_call_id
    ON call_messages (call_id, sequence_number);

-- ─────────────────────────────────────────
-- CALL_RECORDINGS
-- One row per call; audio_s3_url stores local file path until S3 migration.
-- ─────────────────────────────────────────

CREATE TABLE IF NOT EXISTS call_recordings (
    call_id               TEXT             PRIMARY KEY REFERENCES calls (call_id) ON DELETE CASCADE,
    audio_s3_url          TEXT,            -- local absolute path for now; rename to audio_url if S3 adopted
    transcript            JSONB            NOT NULL DEFAULT '[]'::jsonb,
    transcript_confidence DOUBLE PRECISION
);

-- ─────────────────────────────────────────
-- MODEL_INVOCATIONS
-- Tracks individual LLM/STT/TTS API calls for cost and latency monitoring.
-- model_type examples: 'callback_intent', 'call_summary'
-- ─────────────────────────────────────────

CREATE TABLE IF NOT EXISTS model_invocations (
    invocation_id   UUID             PRIMARY KEY DEFAULT gen_random_uuid(),
    call_id         TEXT             NOT NULL REFERENCES calls (call_id) ON DELETE CASCADE,
    model_type      TEXT             NOT NULL,
    model_name      TEXT             NOT NULL,
    input_tokens    BIGINT           NOT NULL DEFAULT 0,
    output_tokens   BIGINT           NOT NULL DEFAULT 0,
    cached_tokens   BIGINT           NOT NULL DEFAULT 0,
    latency_ms      INTEGER          NOT NULL DEFAULT 0,
    cost_estimate   DOUBLE PRECISION NOT NULL DEFAULT 0.0,  -- in INR
    timestamp       TIMESTAMPTZ      NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_model_invocations_call_id
    ON model_invocations (call_id);
CREATE INDEX IF NOT EXISTS idx_model_invocations_model_type
    ON model_invocations (model_type);

-- ─────────────────────────────────────────
-- CALL_ACTIONS
-- Actions triggered by a call (e.g. manager callback requests).
-- idempotency_key UNIQUE ensures ON CONFLICT DO NOTHING is safe.
-- ─────────────────────────────────────────

CREATE TABLE IF NOT EXISTS call_actions (
    action_id           UUID              PRIMARY KEY DEFAULT gen_random_uuid(),
    call_id             TEXT              NOT NULL REFERENCES calls (call_id) ON DELETE CASCADE,
    department          TEXT              NOT NULL,   -- e.g. 'front_desk'
    action_type         TEXT              NOT NULL,   -- e.g. 'manager_callback'
    extracted_details   JSONB             NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key     TEXT              NOT NULL UNIQUE,
    processing_status   processing_status NOT NULL DEFAULT 'pending',
    retry_count         INTEGER           NOT NULL DEFAULT 0,
    last_attempted_at   TIMESTAMPTZ,
    created_at          TIMESTAMPTZ       NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ       NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_call_actions_call_id
    ON call_actions (call_id);
CREATE INDEX IF NOT EXISTS idx_call_actions_processing_status
    ON call_actions (processing_status)
    WHERE processing_status IN ('pending', 'failed');

DROP TRIGGER IF EXISTS trg_call_actions_updated_at ON call_actions;
CREATE TRIGGER trg_call_actions_updated_at
    BEFORE UPDATE ON call_actions
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ─────────────────────────────────────────
-- INTEGRATIONS
-- Static config for external service providers. Seeded at init.
-- ─────────────────────────────────────────

CREATE TABLE IF NOT EXISTS integrations (
    integration_id        UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_name         TEXT        NOT NULL UNIQUE,
    auth_type             TEXT        NOT NULL,   -- 'api_key' | 'oauth2' | 'none'
    credentials_reference TEXT,                  -- env var name, e.g. 'SARVAM_API_KEY'
    is_active             BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO integrations (provider_name, auth_type, credentials_reference, is_active)
VALUES
    ('sarvam', 'api_key', 'SARVAM_API_KEY', TRUE),
    ('openai',  'api_key', 'OPENAI_API_KEY',  TRUE),
    ('daily',   'api_key', 'DAILY_API_KEY',   TRUE)
ON CONFLICT (provider_name) DO NOTHING;

-- ─────────────────────────────────────────
-- ACTION_SYNC_ATTEMPTS
-- Tracks each attempt to sync a CALL_ACTIONS row to an external system.
-- Not written by the bot at runtime; populated by future sync workers.
-- ─────────────────────────────────────────

CREATE TABLE IF NOT EXISTS action_sync_attempts (
    sync_attempt_id    UUID                PRIMARY KEY DEFAULT gen_random_uuid(),
    action_id          UUID                NOT NULL REFERENCES call_actions (action_id) ON DELETE CASCADE,
    integration_id     UUID                NOT NULL REFERENCES integrations (integration_id),
    external_ticket_id TEXT,
    status             sync_attempt_status NOT NULL,
    error_message      TEXT,
    response_payload   JSONB,
    attempted_at       TIMESTAMPTZ         NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_action_sync_attempts_action_id
    ON action_sync_attempts (action_id);
CREATE INDEX IF NOT EXISTS idx_action_sync_attempts_status
    ON action_sync_attempts (status);

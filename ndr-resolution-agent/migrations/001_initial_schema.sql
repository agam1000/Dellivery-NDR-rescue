-- Initial PostgreSQL schema for NDR Resolution Agent (M4)
CREATE TABLE IF NOT EXISTS ndr_records (
    ndr_id VARCHAR(64) PRIMARY KEY,
    awb VARCHAR(64) NOT NULL,
    brand VARCHAR(128) NOT NULL DEFAULT 'default',
    reason_code VARCHAR(64) NOT NULL,
    normalized_reason VARCHAR(64) NOT NULL,
    payment_mode VARCHAR(32) NOT NULL DEFAULT 'COD',
    cod_amount INTEGER NOT NULL DEFAULT 0,
    attempt_no INTEGER NOT NULL DEFAULT 1,
    attempted_at VARCHAR(64),
    customer_id VARCHAR(128),
    status VARCHAR(32) NOT NULL DEFAULT 'OPEN',
    raw_payload_sanitized JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ndr_records_awb ON ndr_records(awb);
CREATE INDEX IF NOT EXISTS idx_ndr_records_brand ON ndr_records(brand);
CREATE INDEX IF NOT EXISTS idx_ndr_records_status ON ndr_records(status);

CREATE TABLE IF NOT EXISTS conversations (
    conversation_id VARCHAR(64) PRIMARY KEY,
    ndr_id VARCHAR(64) NOT NULL UNIQUE REFERENCES ndr_records(ndr_id) ON DELETE CASCADE,
    awb VARCHAR(64) NOT NULL,
    brand VARCHAR(128) NOT NULL DEFAULT 'default',
    reason_code VARCHAR(64) NOT NULL,
    normalized_reason VARCHAR(64) NOT NULL,
    language VARCHAR(16) NOT NULL DEFAULT 'en',
    status VARCHAR(32) NOT NULL,
    collected_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    customer_id VARCHAR(128),
    reminder_count INTEGER NOT NULL DEFAULT 0,
    invalid_attempt_count INTEGER NOT NULL DEFAULT 0,
    escalation_reason VARCHAR(256),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS messages (
    message_id VARCHAR(64) PRIMARY KEY,
    conversation_id VARCHAR(64) NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
    direction VARCHAR(16) NOT NULL,
    content TEXT NOT NULL,
    status VARCHAR(32) NOT NULL,
    provider_message_id VARCHAR(128) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS resolution_decisions (
    decision_id VARCHAR(64) PRIMARY KEY,
    ndr_id VARCHAR(64) NOT NULL REFERENCES ndr_records(ndr_id) ON DELETE CASCADE,
    conversation_id VARCHAR(64) REFERENCES conversations(conversation_id) ON DELETE SET NULL,
    action VARCHAR(64) NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    validation_status VARCHAR(32) NOT NULL,
    validation_errors JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tms_operations (
    operation_id VARCHAR(128) PRIMARY KEY,
    ndr_id VARCHAR(64) NOT NULL REFERENCES ndr_records(ndr_id) ON DELETE CASCADE,
    awb VARCHAR(64) NOT NULL,
    action VARCHAR(64) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL UNIQUE,
    status VARCHAR(32) NOT NULL,
    request_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    response_payload JSONB,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS event_timeline (
    event_id VARCHAR(64) PRIMARY KEY,
    ndr_id VARCHAR(64) NOT NULL REFERENCES ndr_records(ndr_id) ON DELETE CASCADE,
    event_type VARCHAR(64) NOT NULL,
    actor VARCHAR(32) NOT NULL DEFAULT 'system',
    from_status VARCHAR(32),
    to_status VARCHAR(32),
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key VARCHAR(128) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_event_timeline_ndr_created ON event_timeline(ndr_id, created_at);

CREATE TABLE IF NOT EXISTS audit_logs (
    audit_id VARCHAR(64) PRIMARY KEY,
    actor VARCHAR(128) NOT NULL,
    role VARCHAR(64) NOT NULL,
    action VARCHAR(128) NOT NULL,
    resource_type VARCHAR(64) NOT NULL,
    resource_id VARCHAR(128) NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS opt_outs (
    customer_id VARCHAR(128) PRIMARY KEY,
    opted_out_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS idempotency_operations (
    operation_id VARCHAR(128) PRIMARY KEY,
    action VARCHAR(64) NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL UNIQUE,
    status VARCHAR(32) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS webhook_events (
    event_id VARCHAR(128) PRIMARY KEY,
    event_type VARCHAR(64) NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

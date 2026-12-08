CREATE TABLE IF NOT EXISTS linkedin_drafts (
    id UUID PRIMARY KEY,
    topic_id UUID,
    draft JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    post_status VARCHAR(30) NOT NULL DEFAULT 'DRAFT'
);

CREATE INDEX IF NOT EXISTS linkedin_drafts_topic_id_idx
    ON linkedin_drafts (topic_id, created_at DESC);

CREATE INDEX IF NOT EXISTS linkedin_drafts_status_idx
    ON linkedin_drafts (post_status, created_at DESC);

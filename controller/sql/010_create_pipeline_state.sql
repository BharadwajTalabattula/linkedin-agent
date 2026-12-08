-- Durable controller state for one LLM-generated post. The existing
-- pipeline_monitor row is linked through its generated monitor_id, so this
-- migration does not alter ownership of that legacy table.
CREATE TABLE IF NOT EXISTS post_pipeline_state (
    post_id UUID PRIMARY KEY,
    state VARCHAR(30) NOT NULL,
    monitor_id BIGINT,
    draft_id UUID,
    topic TEXT NOT NULL DEFAULT '',
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT post_pipeline_state_state_check
        CHECK (state IN (
            'generating', 'ready', 'awaiting_approval', 'regenerating',
            'approved', 'posted', 'rejected', 'failed'
        ))
);

CREATE UNIQUE INDEX IF NOT EXISTS post_pipeline_state_monitor_uidx
    ON post_pipeline_state (monitor_id)
    WHERE monitor_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS post_pipeline_state_state_idx
    ON post_pipeline_state (state, updated_at DESC);

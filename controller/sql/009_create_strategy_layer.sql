-- Strategy-layer state for post feedback, history, execution plans, steps,
-- and durable scheduling. post_id refers to the LinkedIn draft/post UUID.

CREATE TABLE IF NOT EXISTS post_feedback (
    id UUID PRIMARY KEY,
    post_id UUID NOT NULL,
    rating SMALLINT,
    feedback_text TEXT,
    action VARCHAR(20) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT post_feedback_rating_check
        CHECK (rating IS NULL OR rating BETWEEN 1 AND 5),
    CONSTRAINT post_feedback_action_check
        CHECK (action IN ('approved', 'regenerated', 'rejected'))
);

CREATE INDEX IF NOT EXISTS post_feedback_post_created_idx
    ON post_feedback (post_id, created_at DESC);

CREATE TABLE IF NOT EXISTS post_history (
    post_id UUID PRIMARY KEY,
    topic TEXT NOT NULL,
    format VARCHAR(100),
    posted_to_linkedin BOOLEAN NOT NULL DEFAULT FALSE,
    posted_at TIMESTAMPTZ,
    liked BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS post_history_posted_at_idx
    ON post_history (posted_at DESC);

CREATE TABLE IF NOT EXISTS execution_plans (
    id UUID PRIMARY KEY,
    post_id UUID NOT NULL,
    trigger VARCHAR(20) NOT NULL,
    steps JSONB NOT NULL,
    reason TEXT NOT NULL,
    params JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT execution_plans_trigger_check
        CHECK (trigger IN ('new', 'regenerate', 'posted'))
);

CREATE INDEX IF NOT EXISTS execution_plans_post_created_idx
    ON execution_plans (post_id, created_at DESC);

CREATE TABLE IF NOT EXISTS step_runs (
    plan_id UUID NOT NULL,
    step VARCHAR(30) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    error TEXT,
    started_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    attempt SMALLINT NOT NULL DEFAULT 0,
    PRIMARY KEY (plan_id, step),
    CONSTRAINT step_runs_status_check
        CHECK (status IN ('pending', 'running', 'done', 'failed'))
);

CREATE INDEX IF NOT EXISTS step_runs_status_idx
    ON step_runs (status, started_at DESC);

CREATE TABLE IF NOT EXISTS schedule_log (
    id UUID PRIMARY KEY,
    next_run_at TIMESTAMPTZ NOT NULL,
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS schedule_log_next_run_idx
    ON schedule_log (next_run_at DESC);

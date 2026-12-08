-- Rank only the verified current-day topics for LinkedIn post selection.
-- PostgreSQL uses SMALLINT here instead of Oracle's NUMBER(1).
ALTER TABLE current_topics
    ADD COLUMN IF NOT EXISTS post_rank SMALLINT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'current_topics_post_rank_check'
    ) THEN
        ALTER TABLE current_topics
            ADD CONSTRAINT current_topics_post_rank_check
            CHECK (post_rank IS NULL OR post_rank BETWEEN 1 AND 5);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS current_topics_post_rank_idx
    ON current_topics (topic_date DESC, post_rank);

ALTER TABLE current_topics
    ADD COLUMN IF NOT EXISTS research_keywords TEXT,
    ADD COLUMN IF NOT EXISTS research_status VARCHAR(12);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'current_topics_research_status_check'
    ) THEN
        ALTER TABLE current_topics
            ADD CONSTRAINT current_topics_research_status_check
            CHECK (research_status IS NULL OR research_status IN ('VERIFIED', 'UNVERIFIED'));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS current_topics_research_status_idx
    ON current_topics (topic_date DESC, research_status);

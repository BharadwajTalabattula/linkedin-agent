-- One row represents one item from the JSON payload's `news` array.
CREATE TABLE IF NOT EXISTS current_topics (
    topic_id UUID PRIMARY KEY,
    topic_date DATE NOT NULL,
    topic VARCHAR(255) NOT NULL,
    headline TEXT NOT NULL,
    summary TEXT NOT NULL,
    career_relevance TEXT NOT NULL,
    source TEXT NOT NULL,
    created_on TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_on TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT current_topics_summary_word_limit
        CHECK (cardinality(regexp_split_to_array(BTRIM(summary), '\\s+')) <= 25),
    CONSTRAINT current_topics_career_relevance_word_limit
        CHECK (cardinality(regexp_split_to_array(BTRIM(career_relevance), '\\s+')) <= 15),
    CONSTRAINT current_topics_source_url_check
        CHECK (source ~* '^https?://'),
    CONSTRAINT current_topics_date_topic_source_unique
        UNIQUE (topic_date, topic, source)
);

CREATE INDEX IF NOT EXISTS current_topics_date_idx
    ON current_topics (topic_date DESC);
CREATE INDEX IF NOT EXISTS current_topics_topic_date_idx
    ON current_topics (topic, topic_date DESC);

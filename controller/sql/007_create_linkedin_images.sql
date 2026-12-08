CREATE TABLE IF NOT EXISTS linkedin_images (
    id UUID PRIMARY KEY,
    image_name VARCHAR(255) NOT NULL UNIQUE,
    file_path TEXT NOT NULL,
    topic_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    image_status VARCHAR(30) NOT NULL DEFAULT 'GENERATED'
);

CREATE INDEX IF NOT EXISTS linkedin_images_topic_id_idx
    ON linkedin_images (topic_id, created_at DESC);

CREATE INDEX IF NOT EXISTS linkedin_images_status_idx
    ON linkedin_images (image_status, created_at DESC);

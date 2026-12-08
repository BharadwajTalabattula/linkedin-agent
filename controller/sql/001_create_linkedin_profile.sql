CREATE TABLE IF NOT EXISTS linkedin_profile (
    profile_id UUID PRIMARY KEY,
    full_name VARCHAR(255),
    headline VARCHAR(500),
    "current_role" VARCHAR(255),
    company VARCHAR(255),
    experience_years NUMERIC(5, 1) CHECK (experience_years IS NULL OR experience_years >= 0),
    skills JSONB NOT NULL DEFAULT '[]'::jsonb,
    location VARCHAR(255),
    about TEXT,
    target_role VARCHAR(255),
    linkedin_goal VARCHAR(100),
    target_audience VARCHAR(500),
    created_on TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_on TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

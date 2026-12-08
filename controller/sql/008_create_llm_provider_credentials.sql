-- Shared service configuration for multi-pod deployments.
-- Production deployments should prefer a Kubernetes Secret/Vault and use the
-- environment-variable fallback; this table keeps dashboard configuration
-- available to all pods through the shared database.
CREATE TABLE IF NOT EXISTS llm_provider_credentials (
    provider VARCHAR(50) PRIMARY KEY,
    api_key TEXT NOT NULL,
    settings JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

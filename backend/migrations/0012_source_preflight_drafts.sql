-- Migration 0012: Prerequisites & Readiness Agent.
-- DRAFT sources are created while the automated preflight runs for an unsaved source
-- (so the Universal Local Connector Agent can execute PREFLIGHT_CHECK tasks) and are
-- promoted to ACTIVE on "+ Add Source". Existing rows stay ACTIVE.
ALTER TABLE migration_source ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE';
CREATE INDEX IF NOT EXISTS ix_migration_source_status ON migration_source (status);

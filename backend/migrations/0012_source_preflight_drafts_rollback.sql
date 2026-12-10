-- Rollback 0012: remove unsaved DRAFT sources, then the status column.
DELETE FROM migration_source WHERE status = 'DRAFT';
DROP INDEX IF EXISTS ix_migration_source_status;
ALTER TABLE migration_source DROP COLUMN status;

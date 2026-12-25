-- Written by write_staging; reconcile() compares it with the rows actually present.
ALTER TABLE documents ADD COLUMN chunk_count int;
ALTER TABLE documents ADD COLUMN parent_count int;
-- Set by delete(); purge_deleted() removes rows older than the retention period.
ALTER TABLE documents ADD COLUMN deleted_at timestamptz;

-- Safety net behind activate(): a document never has two latest versions, whatever the code does.
CREATE UNIQUE INDEX documents_one_latest ON documents (document_id) WHERE is_latest;
CREATE INDEX documents_deleted_at ON documents (deleted_at) WHERE state = 'DELETED';

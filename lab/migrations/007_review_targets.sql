-- Deferred constraints from the original plan. Never replace the initial plan or an explicit gap.
ALTER TABLE needs ADD COLUMN after_review TEXT;

-- A paused request may return after the same phase has already resumed.
ALTER TABLE tasks ADD COLUMN epoch INTEGER NOT NULL DEFAULT 0;
CREATE INDEX ix_calls_matching ON calls(task,revision,round,role,input_hash,state);
CREATE INDEX ix_messages_task ON messages(task,revision);
CREATE INDEX ix_deliveries_job ON deliveries(job,attempt);

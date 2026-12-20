CREATE TABLE tickets (id TEXT PRIMARY KEY, user TEXT REFERENCES users(id), expires REAL);
CREATE INDEX ix_sessions ON sessions(expires);
CREATE TABLE preferences(user TEXT REFERENCES users(id), project TEXT REFERENCES projects(id),
 value TEXT NOT NULL, PRIMARY KEY(user,project));
CREATE INDEX ix_reports ON reports(task,version);
CREATE INDEX ix_task_needs ON plans(task,revision,round);


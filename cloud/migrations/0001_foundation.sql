CREATE TABLE jobs (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    board TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT NOT NULL,
    first_seen INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    UNIQUE(board, source_id)
);
CREATE INDEX jobs_recent ON jobs(last_seen DESC, seq DESC);

CREATE TABLE schedule (
    name TEXT PRIMARY KEY,
    due INTEGER NOT NULL DEFAULT 0,
    lease TEXT,
    lease_until INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    checked INTEGER,
    count INTEGER
);

CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    job_seq INTEGER NOT NULL REFERENCES jobs(seq) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind = 'review_listing'),
    created INTEGER NOT NULL,
    expires INTEGER NOT NULL,
    lease TEXT,
    lease_until INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK (state IN ('queued', 'leased', 'completed', 'released', 'expired'))
);
CREATE UNIQUE INDEX one_active_review ON tasks(job_seq) WHERE state IN ('queued', 'leased');
CREATE INDEX task_claim ON tasks(state, created);
CREATE INDEX tasks_recent ON tasks(created DESC);

CREATE TABLE private_reads (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  request TEXT NOT NULL,
  expires INTEGER NOT NULL,
  lease TEXT,
  lease_until INTEGER,
  response TEXT,
  status INTEGER
);
CREATE INDEX private_reads_expiry ON private_reads(expires);

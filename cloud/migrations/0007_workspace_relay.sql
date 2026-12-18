ALTER TABLE private_reads ADD COLUMN lane TEXT NOT NULL DEFAULT 'ranking';
ALTER TABLE private_reads ADD COLUMN replayable INTEGER NOT NULL DEFAULT 1;
CREATE INDEX private_reads_lane ON private_reads(lane, expires);

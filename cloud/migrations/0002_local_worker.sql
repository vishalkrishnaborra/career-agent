CREATE TABLE worker_registration (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  digest TEXT NOT NULL,
  enrollment TEXT NOT NULL,
  revoked INTEGER NOT NULL DEFAULT 0
);
ALTER TABLE tasks ADD COLUMN capability TEXT NOT NULL DEFAULT 'import'
  CHECK(capability IN ('import','documents','browser','inference'));
ALTER TABLE tasks ADD COLUMN cancelled INTEGER NOT NULL DEFAULT 0;
CREATE TRIGGER worker_registration_fence AFTER UPDATE ON worker_registration
BEGIN
  UPDATE tasks SET state='queued',lease=NULL,lease_until=0 WHERE state='leased';
  DELETE FROM schedule WHERE name='worker';
END;

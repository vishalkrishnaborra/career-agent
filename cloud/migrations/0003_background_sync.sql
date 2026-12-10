ALTER TABLE jobs ADD COLUMN active INTEGER NOT NULL DEFAULT 1;
ALTER TABLE schedule ADD COLUMN quiet_runs INTEGER NOT NULL DEFAULT 0;
CREATE INDEX jobs_board_active ON jobs(board, active);
CREATE INDEX tasks_expiry ON tasks(expires, state);

-- Keep only the latest version of each record. Replacing a row allocates a new cursor.
CREATE TABLE sync_changes (
    cursor INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    record TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(kind, record)
);
CREATE VIEW sync_jobs AS
SELECT seq, json_object('seq',seq,'board',board,'source_id',source_id,
    'title',title,'location',location,'active',active) AS payload FROM jobs;
CREATE VIEW sync_tasks AS
SELECT id, json_object('id',id,'job_seq',job_seq,'capability',capability,
    'state',CASE WHEN cancelled THEN 'cancelled' ELSE state END,'expires',expires) AS payload FROM tasks;
CREATE VIEW sync_notifications AS
SELECT name, json_object('name',name,'status',status,'checked',checked,
    'count',count,'due',due) AS payload FROM schedule WHERE name NOT IN ('worker','sync');
INSERT INTO sync_changes(kind,record,payload) SELECT 'job',seq,payload FROM sync_jobs;
INSERT INTO sync_changes(kind,record,payload) SELECT 'task',id,payload FROM sync_tasks;
INSERT INTO sync_changes(kind,record,payload) SELECT 'notification',name,payload FROM sync_notifications;

CREATE TRIGGER sync_job_insert AFTER INSERT ON jobs BEGIN
    DELETE FROM sync_changes WHERE kind='job' AND record=NEW.seq;
    INSERT INTO sync_changes(kind,record,payload)
    SELECT 'job',seq,payload FROM sync_jobs WHERE seq=NEW.seq;
END;
CREATE TRIGGER sync_job_update AFTER UPDATE OF title,location,active ON jobs
WHEN OLD.title<>NEW.title OR OLD.location<>NEW.location OR OLD.active<>NEW.active BEGIN
    DELETE FROM sync_changes WHERE kind='job' AND record=NEW.seq;
    INSERT INTO sync_changes(kind,record,payload)
    SELECT 'job',seq,payload FROM sync_jobs WHERE seq=NEW.seq;
END;
CREATE TRIGGER sync_task_insert AFTER INSERT ON tasks BEGIN
    DELETE FROM sync_changes WHERE kind='task' AND record=NEW.id;
    INSERT INTO sync_changes(kind,record,payload)
    SELECT 'task',id,payload FROM sync_tasks WHERE id=NEW.id;
END;
CREATE TRIGGER sync_task_update AFTER UPDATE OF state,cancelled ON tasks
WHEN OLD.state<>NEW.state OR OLD.cancelled<>NEW.cancelled BEGIN
    DELETE FROM sync_changes WHERE kind='task' AND record=NEW.id;
    INSERT INTO sync_changes(kind,record,payload)
    SELECT 'task',id,payload FROM sync_tasks WHERE id=NEW.id;
END;
CREATE TRIGGER sync_task_delete AFTER DELETE ON tasks BEGIN
    DELETE FROM sync_changes WHERE kind='task' AND record=OLD.id;
    INSERT INTO sync_changes(kind,record,payload)
    VALUES('task',OLD.id,json_object('id',OLD.id,'deleted',1));
END;
CREATE TRIGGER sync_notification_update AFTER UPDATE OF checked ON schedule
WHEN NEW.checked IS NOT NULL AND NEW.name NOT IN ('worker','sync') BEGIN
    DELETE FROM sync_changes WHERE kind='notification' AND record=NEW.name;
    INSERT INTO sync_changes(kind,record,payload)
    SELECT 'notification',name,payload FROM sync_notifications WHERE name=NEW.name;
END;

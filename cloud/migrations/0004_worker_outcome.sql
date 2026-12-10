ALTER TABLE tasks ADD COLUMN worker_reason TEXT;
DROP VIEW sync_tasks;
CREATE VIEW sync_tasks AS
SELECT id, json_object('id',id,'job_seq',job_seq,'capability',capability,
    'state',CASE WHEN cancelled THEN 'cancelled' ELSE state END,'expires',expires,'reason',worker_reason) AS payload FROM tasks;
DROP TRIGGER sync_task_update;
CREATE TRIGGER sync_task_update AFTER UPDATE OF state,cancelled,worker_reason ON tasks
WHEN OLD.state<>NEW.state OR OLD.cancelled<>NEW.cancelled OR OLD.worker_reason IS NOT NEW.worker_reason BEGIN
    DELETE FROM sync_changes WHERE kind='task' AND record=NEW.id;
    INSERT INTO sync_changes(kind,record,payload)
    SELECT 'task',id,payload FROM sync_tasks WHERE id=NEW.id;
END;

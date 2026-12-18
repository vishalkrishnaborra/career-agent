DROP TRIGGER sync_notification_update;
DROP VIEW sync_notifications;

CREATE VIEW sync_notifications AS
SELECT name, json_object('name',name,'status',status,'checked',checked,
    'count',count,'due',due) AS payload FROM schedule
WHERE name IN ('recruitment','discovery','discovery:lever','discovery:ashby')
   OR name GLOB 'discovery:greenhouse:*'
   OR name GLOB 'discovery:lever:*'
   OR name GLOB 'discovery:lever-eu:*'
   OR name GLOB 'discovery:ashby:*';

DELETE FROM sync_changes
WHERE kind='notification' AND record NOT IN (SELECT name FROM sync_notifications);

CREATE TRIGGER sync_notification_update AFTER UPDATE OF checked ON schedule
WHEN NEW.checked IS NOT NULL AND EXISTS(SELECT 1 FROM sync_notifications WHERE name=NEW.name) BEGIN
    DELETE FROM sync_changes WHERE kind='notification' AND record=NEW.name;
    INSERT INTO sync_changes(kind,record,payload)
    SELECT 'notification',name,payload FROM sync_notifications WHERE name=NEW.name;
END;

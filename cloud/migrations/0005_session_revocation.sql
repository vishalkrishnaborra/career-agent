CREATE TABLE revoked_dashboard_sessions (
    digest TEXT PRIMARY KEY,
    expires INTEGER NOT NULL
);
CREATE INDEX revoked_dashboard_expiry ON revoked_dashboard_sessions(expires);

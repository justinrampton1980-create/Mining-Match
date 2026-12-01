-- Run once on a database created before inactive-account removal was added (after 006).
-- New databases get this from schema.sql; the app also creates it on start-up.
-- When each account last logged in, and any warning that it will be removed for not being used
-- (python/inactive_accounts.py). An account without a row starts counting from the day the daily job
-- first sees it, so upgrading an old database never warns anyone straight away.
CREATE TABLE IF NOT EXISTS account_activity (
  user_id       TEXT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  last_login_at INTEGER NOT NULL,                -- unix seconds
  warned_at     INTEGER,                         -- removal warning emailed; NULL when none is pending
  delete_after  INTEGER,                         -- removed on or after this time unless they log in first
  CHECK ((warned_at IS NULL) = (delete_after IS NULL))
);

-- Additive, one-time Development Database migration.
-- Publish carries these nullable columns to Production; do not run this on app startup.
ALTER TABLE bot_users
    ADD COLUMN IF NOT EXISTS username TEXT,
    ADD COLUMN IF NOT EXISTS username_checked_at TIMESTAMPTZ;

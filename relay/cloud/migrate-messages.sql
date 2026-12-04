-- Friends' messages (4.12, POST /v1/messages): what a friend sent Claude, stored only while the owner's switch is on and
-- the friend was shown the information window on their PC. Deleted when the switch goes off, or when the friend forgets (every 15
-- minutes by cron, and before each read). Apply once:
--   npx wrangler d1 execute relay-learning --remote --file=migrate-messages.sql --profile relay-invite
CREATE TABLE IF NOT EXISTS messages (
  install_id TEXT NOT NULL,          -- the Worker's SHA-256 of the invite id, as for the other tables
  id         TEXT NOT NULL,          -- 32 hex, made on the PC; a repeat replaces the row
  t          INTEGER NOT NULL,       -- seconds, when it was first stored (the purge and the daily limit use this)
  at         INTEGER NOT NULL,       -- seconds, when the friend sent it
  source     TEXT NOT NULL,          -- code, web or desktop
  text       TEXT NOT NULL,          -- 1 to 2000 characters
  pick TEXT, shown TEXT, used TEXT, effort TEXT, category TEXT,
  PRIMARY KEY (install_id, id)
);
CREATE INDEX IF NOT EXISTS messages_t ON messages (t);

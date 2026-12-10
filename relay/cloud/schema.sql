-- Relay shared learning: D1 schema. Apply once:
--   npx wrangler d1 execute relay-learning --remote --file=schema.sql
-- One row per install: a small JSON blob of rating counts. No text, no names, no machine ids.
-- Since 28 Nov 2026 install_id is a SHA-256 of the invite id (or "owner") shaped as a UUID, made by the Worker.
-- (/v1/sync keeps one row per install and replaces it. /v1/batch is switched off; rows it left are never counted.)
CREATE TABLE IF NOT EXISTS batches (
  install_id TEXT NOT NULL,
  day        TEXT NOT NULL,          -- YYYY-MM-DD (UTC)
  body       TEXT NOT NULL,          -- /v1/sync: {"t": seconds, "c": {"category|model|effort": [good, n]}, "a": 1}
                                     -- "p": {"7p": {"n": 3, ...}} (optional, 4.15): counts per picker, numbers only.
                                     -- "s": {"7p>10p": {"n": 3, ...}} (optional): what the other picker would have chosen, numbers only.
                                     -- a: 1 = the caller was checked. Without it (and the old /v1/batch array of
                                     -- rows) a row is left out of every table and removed by the 90-day cron.
  PRIMARY KEY (install_id, day)
);
CREATE INDEX IF NOT EXISTS batches_day ON batches (day);

-- Not used any more: GET /v1/table is switched off and the cron publishes nothing. Left in place, harmless.
CREATE TABLE IF NOT EXISTS published (
  id      INTEGER PRIMARY KEY CHECK (id = 1),
  body    TEXT NOT NULL,             -- {"category|model|effort": {"good": n, "n": n, "installs": k}}
  updated TEXT NOT NULL
);

-- Daily saving totals from friends' PCs (29 Nov 2026, POST /v1/savings). Numbers only: US$ at list prices, one row per
-- install and day, replaced on a repeat. No prune: they are sums. Apply once:
--   npx wrangler d1 execute relay-learning --remote --file=migrate-savings.sql
CREATE TABLE IF NOT EXISTS savings (
  install_id TEXT NOT NULL,
  date       TEXT NOT NULL,          -- YYYY-MM-DD (India day, as the replay counts it)
  requests   INTEGER NOT NULL,
  base_usd   REAL NOT NULL,          -- default Claude
  actual_usd REAL NOT NULL,          -- this setup
  relay_usd  REAL NOT NULL,          -- what Relay itself spent
  chat_usd   REAL NOT NULL,          -- the four parts of base - actual
  helpers_usd REAL NOT NULL,
  window_usd REAL NOT NULL,
  effort_usd REAL NOT NULL,
  t          INTEGER NOT NULL,       -- seconds, when it was last written
  PRIMARY KEY (install_id, date)
);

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
  picker TEXT,                       -- 7p, 10p or 17p (4.15); older: migrate-picker.sql
  others TEXT,                       -- what the other pickers would have chosen, "10p:sonnet,17p:opus"; older: migrate-others.sql
  PRIMARY KEY (install_id, id)
);
CREATE INDEX IF NOT EXISTS messages_t ON messages (t);

-- Per-friend counts (4 Dec 2026, rule 117, friend pack 5.2, POST /v1/friend_stats): whole numbers per install and day,
-- replaced on a repeat. No text, no names. The owner's GET /v1/friend_stats names each install by his own label for the
-- invite (read from the invite database with a SELECT). Apply once:
--   npx wrangler d1 execute relay-learning --remote --file=migrate-friends.sql --profile relay-invite
CREATE TABLE IF NOT EXISTS friend_stats (
  install_id  TEXT NOT NULL,         -- the Worker's SHA-256 of the invite id, as for the other tables
  date        TEXT NOT NULL,         -- YYYY-MM-DD, the PC's own day
  version     TEXT NOT NULL,         -- the Relay version on that PC when it sent the day ("5.2")
  messages    INTEGER NOT NULL,      -- messages Relay routed that day (Code tab, claude.ai, desktop Chat tab)
  shown       INTEGER NOT NULL,      -- of those, how many had Relay's pick on screen
  followed    INTEGER NOT NULL,      -- of followed_of, how many used Relay's pick (within one step, rule 161)
  followed_of INTEGER NOT NULL,      -- shown picks whose answering model is known
  haiku       INTEGER NOT NULL,      -- Relay's picks by model
  sonnet      INTEGER NOT NULL,
  opus        INTEGER NOT NULL,
  fable       INTEGER NOT NULL,
  t           INTEGER NOT NULL,      -- seconds, when it was last written
  PRIMARY KEY (install_id, date)
);

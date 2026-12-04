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

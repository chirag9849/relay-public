-- Per-friend counts (4 Dec 2026, rule 117, friend pack 5.2, POST /v1/friend_stats): whole numbers per install and day,
-- replaced on a repeat. No text, no names. The owner's GET /v1/friend_stats names each install by his own label for the
-- invite (read from the invite database with a SELECT). CREATE TABLE IF NOT EXISTS, so running it twice is harmless.
-- Apply once:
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

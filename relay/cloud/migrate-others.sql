-- 30 Nov 2026: what the other two pickers would have chosen for a friend's message. Apply once, before deploying the Worker:
--   npx wrangler d1 execute relay-learning --remote --file=migrate-others.sql --profile relay-invite
ALTER TABLE messages ADD COLUMN others TEXT;

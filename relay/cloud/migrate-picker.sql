-- 4.15 (30 Nov 2026): which picker chose a friend's message. Apply once, before deploying the Worker:
--   npx wrangler d1 execute relay-learning --remote --file=migrate-picker.sql --profile relay-invite
ALTER TABLE messages ADD COLUMN picker TEXT;

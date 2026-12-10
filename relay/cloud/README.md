# Relay shared learning: the free service

Rules 78, 84 and 126. Every Relay install (the owner's and the friends') sends its anonymous rating counts to
one small free service. The service answers with the combined counts of the OTHER installs, and each PC adds them to
its own picks. Prompt text does not leave anyone's PC, with one exception that is off unless the owner switches it on and
each friend is then shown an information window on their own PC: "friends' messages" (the last section). It is on by default (`shared.enabled` true in config.json, no
question asked); `"enabled": false` stops it and deletes the saved table.

What the service stores, per install: one row holding the counts of the last 90 days as `{"t": time written,
"c": {"category|model|effort": [good, n]}, "a": 1}` plus an install id (made by the Worker, see below) and a day.
Nothing else. The worker rejects any other field. What a client sends: `{install_id, version, day, rows, proof}`, rows
`{category, size, has_attachment, surface, model, effort, good, ok, bad, n}`. Cloudflare itself sees the sender's IP
address and the User-Agent.

Files here: `worker.js` (the service), `schema.sql` (the tables), `migrate-messages.sql` (the messages table alone), `wrangler.toml`, `package.json` (tells Node the
worker is a module, for the tests), `test_worker.mjs` (JS tests, no network: `node test_worker.mjs`),
`Set-OwnerKey.ps1` (makes the owner's key, below).

## Who may share (28 Nov 2026): real Relay PCs only, with nothing for anybody to do

`/v1/sync` stores and returns nothing unless the caller proves it is a real Relay PC. Fail closed: with no valid
proof the answer is 401, nothing is stored, no table comes back, and the learning database is not even read.

- **A friend's PC** is already activated (`relay/activation.py`). `activation.proof()` returns the invite service's
  signed `{payload, sig}` token from `data/activation.json` (only while access stands; never the PIN), and
  `shared_learning.py` sends it as `proof` in the body, to this Worker only. The Worker checks the signature with the
  invite service's PUBLIC key (vars `ACTIVATION_N` and `ACTIVATION_E` in `wrangler.toml`, the same as
  `relay-pack/activation_public.json`; RSASSA-PKCS1-v1_5 with SHA-256 through WebCrypto), that `kind` is
  `activation` and `v` is 1, then looks the invite up in the invite service's database (second D1 binding `INVITES`,
  the `relay-invite` database): the invite must exist, be activated on the same PC (`pins.pc`) and not be cancelled
  (`cancelled_at` empty). **Only a SELECT is ever run on `INVITES`** (the binding itself is not read-only: that is the
  code's promise, and the tests check it). So the owner's existing cancel button also stops sharing.
- **The owner's PC** has no activation. It sends the Worker secret `OWNER_KEY` as `Authorization: Bearer <key>`,
  compared in constant time (both sides are hashed, then compared byte by byte). A secret shorter than 32 characters
  counts as not set. The client reads the key from `data/learning_owner.key`; that file is in `data\`, which never
  enters the friend pack (and `build_pack.py` also refuses the file name). Make the key once with
  `Set-OwnerKey.ps1` in this folder (random key, `wrangler secret put OWNER_KEY --profile relay-invite` fed through
  standard input, saved only if that worked, never printed). It has not been run.
- **The install id is the Worker's, not the client's.** The stored id is the SHA-256 of `relay-learning-install:` plus
  `invite:<invite id>` (or `owner`), shaped as a UUID. The id the client sends is only checked for shape and then
  ignored, so one invite is one install however many ids it invents.
- What the proof contains, and what the owner could do with it: the invite id and a hash of the Windows ID (the
  activation token's `invite` and `pc`). The Worker keeps only the hash of the invite id, but the owner holds the invite
  list and can compute the same hash for each invite, so he could match a PC's counts to an invite. The pack's
  README.txt says so. The counts are anonymous to the other PCs and carry no text.
- A token is a bearer proof: whoever holds a friend's `activation.json` could replay it, but still as that one
  invite, so it adds no installs.
- After a cancel the PC's snapshot already stored stays in the pooled numbers until it is replaced or ages out after
  90 days (the owner could delete it by hand; the Worker keeps no list from hash back to invite). Nothing more is added.
- Rows stored before this change (no `"a": 1` mark, and anything from `/v1/batch`) are never counted or returned and
  go in the 90-day cron.
- `/v1/batch` and `/v1/table` are switched off: they answer 410 to anyone. The daily cron now only deletes old rows.
  Clients from before this change get a refusal on sync and fail quietly (the Relay server needs the new client).

## Where it runs

- Address (the `shared.endpoint`): `https://relay-learning.example.invalid`
- It lives in the separate free "Relay Invite" Cloudflare account (moved there 28 Nov 2026), next to the
  `relay-invite` Worker. It is its own Worker with its own D1 database `relay-learning` and no shared bindings.
  Free limits are per account, so it shares them with the invite service (check current docs). Its daily cron uses
  one of that account's free cron slots.
- Add `--profile relay-invite` to every wrangler command. `wrangler.toml` pins the account id as a safeguard.
- To deploy a change, from this folder:
  ```
  npx --yes wrangler deploy --profile relay-invite
  ```
  The `/v1/sync` version with the proof check was written on 28 Nov 2026 and not yet deployed when this was written.
  Order: (1) run `Set-OwnerKey.ps1` (the secret is kept across deploys), (2) deploy, (3) only then restart the Relay
  server and publish the new pack. A client without the matching Worker syncs fail quietly; a Worker without a client
  that sends proof refuses everything (so the pooled table stays empty).
- To set up the tables in a new database (the schema did not change: no migration, and nothing is written to the
  invite database):
  ```
  npx --yes wrangler d1 execute relay-learning --remote --file=schema.sql --profile relay-invite
  ```
- There is no table to open in a browser any more (`/v1/table` is off). A script must send its own User-Agent:
  Cloudflare blocks Python's default one.

## The protocol

- **POST `/v1/sync`** (current clients, `shared_learning.py` version "2", with a proof as above). Body at most 64 KB, at most 300 rows, only
  the listed fields, `n` from 1 to 200 a row, `good + ok + bad = n`, `day` within a day of today (UTC). The body is
  the PC's whole count for the last 90 days, not only what is new. The service keeps one row per install and
  replaces it only when the counts or the day changed, and not within 10 minutes of its last write (MIN_WRITE_SECONDS),
  so a retry or a repeat can never count twice. An empty `rows` deletes the install's row. The reply is
  `{"table": {"category|model": {"good", "n", "installs"}}}`, made from the OTHER installs only (the caller is left
  out, so a PC never counts itself again) and never cached (`no-store`). A client syncs at most every 25 minutes; the
  server loop wakes every 30 minutes (`server.py` SHARED_EVERY_S).
- **POST `/v1/batch`** and **GET `/v1/table`**: the older open protocol, switched off (410) because anyone could post
  to it and read from it.
- The daily cron (03:17 UTC) deletes rows older than 90 days.

## What the pooling does with the counts

- A cell `category|model` (sync) or `category|model|effort` (old table) is given out only when at least 2 different
  installs contributed to it (MIN_INSTALLS).
- One install counts at most 8 ratings in a cell (PER_PC_CAP).
- From 3 installs the middle good share counts (the median), so one install cannot swing it; with fewer than 3 the
  shares are averaged by weight, so a single bad install can move a cell: in a test, one install with only "bad"
  moved Sonnet on debugging from 0.93 to about 0.47 (toward a stronger model).
- At most 60 installs (MAX_INSTALLS, about 20 PCs plus reinstalls): a new id past that is refused with 429.
- A rating counts as `good + 0.5 * ok`.
- What goes into the counts is decided on the PC (`shared_learning.build_batch`): his ratings and the API judge's
  verdicts ("auto", "evidence", "outcome"; a judge verdict only with a note naming the judge), one verdict per task
  and model. Not sent: estimates (weight 0), "declined" (that model never ran), a verdict with no model, category
  `private`, sensitive tasks, sessions the hook marked excluded, test sources (ending `-test` or starting `eval`).
- On the PC a pooled rating weighs 0.5 of one at home, the other PCs together at most 12 for a category and model,
  and it only enters `learning.confidence` (the chip grid and the Code tab pick). The offline `engine.js` and
  `recommend()` ignore it.

## Honest limits

- Made-up install ids no longer help anyone: only a PC with a signed activation (or the owner's key) is accepted, and
  each invite is one install. A friend with a live invite is still trusted with honest counts (the median and the
  per-PC cap limit the harm of one bad PC, see above).
- Not tested against real Cloudflare (it may not be contacted from here). The worker is tested with a fake D1, a fake
  invite database and real WebCrypto keys made in the test; the Node tests could not be run when this was written.
  The Worker's CPU time against the free 10 ms limit (one RSA verify, one SELECT on the invite database, per sync) is
  not measured. The first real deploy is the first real test.
- Small crowd: MIN_INSTALLS is 2 (owner plus a few friends, rule 82), so with few installs one person's counts are
  easier to work out from the reply. They are only counts per task type, never text. Raise MIN_INSTALLS in
  `worker.js` and `shared_learning.py` together if the pack goes wider (the research suggests 20 for a public pack).

## Load estimate against the free limits (an estimate, not measured)

Free limits as known (check current docs; per account): Workers 100,000 requests a day; free CPU about 10 ms a
request; D1 5,000,000 rows read a day, 100,000 rows written a day, 5 GB storage; 5 cron triggers.

Each install syncs at most every 25 minutes while Relay runs, so at most 48 requests a day. Each sync reads the last
90 days of rows for every install (up to 60 rows), and writes at most one row (a delete and an insert) only when its
counts changed.

| Installs | Requests a day (worst) | D1 rows read a day (worst) |
|---|---|---|
| 3 | 144 | about 430 |
| 20 | 960 | about 19,200 |
| 60 | 2,880 | about 172,800 |

Storage: one row of a few KB per install: far under 5 GB.

## How it is wired into Relay

- `config.json` has `"shared": {"enabled": true, "endpoint": "https://relay-learning.example.invalid"}`.
  The friend pack ships it on and its build fails without an https endpoint. A PC with no proof and no
  `data/learning_owner.key` sends nothing and drops its saved pooled table (status `no_proof`); a refusal (401 or
  403) drops it too (`refused`).
- `server.py` `start_shared_learning` runs `SharedLearning(config).tick()` in a daemon thread every 30 minutes. It
  reads config.json each round and never raises.
- The install id (random, not derived from a name or machine), `last_sync_attempt` and `last_sync` are kept in
  `data/shared_state.json`. The reply is saved as `data/shared_ratings.json`; `learning.confidence` reads it through
  `shared_learning.pool_evidence()`.
- Old files: `data/effort_ratings_blended.json` (the table once mixed into the chip grid) is deleted on every tick,
  because the pool now counts in `learning.confidence` and a leftover would count it twice.
- Not yet done: a typed rating in `hooks/route_hook.py` carries no candidate model, so it is not pooled.

## Friends' messages (4.12, changed 30 Nov): the one place text is stored, off unless the owner's switch is on

What it is for: while the owner's switch is on, friends' PCs send the owner the messages they type to Claude, with what Relay
picked, so the picker can be improved. There is no yes/no question and no end date: the switch stays on until the owner
turns it off ("Make private"). Without the switch, or before that PC showed its person an information window (OK only) and
the person closed it, or after the person chose "stop" in Message Sharing, no text is sent or stored. Everything below is checked by `node test_worker.mjs`.

- **The switch** is a setting in the invite service's database (`settings`, key `messages`), set on the owner's SUI
  page ("Let me read them" / "Make private") through `POST /admin/messages`. This Worker only reads it, with a SELECT.
  No setting means off. "On" stays on until the owner turns it off. Switching on again after "off" is a new switch-on,
  so every friend sees the information window again (the friend's PC keeps the switch-on time, the "epoch", beside the
  fact it was told; a different epoch means the window is shown again). A person who chose "stop" stays stopped for every
  later switch-on until they turn it on again in Message Sharing. The signed answer of the invite service carries
  `messages: {state, changed}` and no `ends` field, so an older 4.12 client, which needs `ends`, reads the switch as off.
- **POST `/v1/messages`**: friends only (the same signed proof as `/v1/savings`; the owner's key gets 403). Body at most
  256 KB, 1 to 50 messages, only the listed fields: `id` (32 hex), `at` (seconds), `source` (code, web or desktop),
  `text` (1 to 2000 characters) and `pick`, `shown`, `used`, `effort`, `category` (a short label or null). Anything else
  is a 400. It stores nothing, and answers 403 `{"error":"off"}`, when the switch is off, when the setting
  cannot be read, or when `epoch` is not the switch-on time. The same install and id again replaces the row, so nothing is
  doubled. At most 400 new rows an install a day (429 after that). The friend PC never sends text that privacy.py marks
  sensitive, drafts, Claude's replies, or anything older than the moment that PC's window was closed: that is checked on the PC, not here.
- **POST `/v1/messages/forget`**: a friend deletes every message of their install, at any time, switch on or off.
- **GET `/v1/messages`**: the owner only (`Authorization: Bearer OWNER_KEY`; a friend's proof cannot read). It deletes
  what must go first, then gives the newest 5,000 rows. Each row's `who` is the first 8 characters of the stored install id,
  never a name. `relay/eval/friend_messages.py` makes this call and is not part of the friend pack.
- **What is deleted, and when**: a cron every 15 minutes and every owner read. Switch off or ran out: every row. Switch
  on: rows stored before the switch-on (rows are never deleted by age). A failure to read the setting deletes nothing, and reads
  and stores treat it as off. So after "Make private" the rows are gone within 15 minutes, and friends' PCs stop sending
  within about an hour of use (when they next check the switch).
- **Others (30 Nov)**: each message may carry `others`, what the two pickers that were off would have chosen (`10p:sonnet,17p:opus`;
  only those words, nothing else), and `/v1/sync` may carry `shadow` (counts per `on>other` picker pair, numbers only). Both are optional.
  Before deploying run once `npx --yes wrangler d1 execute relay-learning --remote --file=migrate-others.sql --profile relay-invite`.
- **Size**: at most 400 rows of 2 KB a day an install, so under 1 MB a day an install. Nothing ends by itself, so
  the owner reads and turns the switch off when he has enough; "Make private" deletes every row.
- **To set up**: the table is new, so run once
  `npx --yes wrangler d1 execute relay-learning --remote --file=migrate-messages.sql --profile relay-invite`, then deploy
  with `npx --yes wrangler deploy --profile relay-invite` (this adds the 15-minute cron beside the daily one).

## Per-friend counts (4 Dec 2026, rule 117, friend pack 5.2): counts per invite, for the owner only

What it is for: the owner sees, per friend's copy, whether Relay works for that person. Counts only, no text.

- **POST `/v1/friend_stats`**: friends only (the same signed proof as `/v1/savings`; the owner's key gets 403, no proof or a
  cancelled invite 401). Body `{"version": "5.2", "days": [{"date", "messages", "shown", "followed", "followed_of",
  "haiku", "sonnet", "opus", "fable"}], "proof"}`: at most 40 days, whole numbers 0 to 20,000, `shown <= messages`,
  `followed <= followed_of <= shown`, the four picks together at most `messages`, dates from 45 days back to 1 day ahead,
  no date twice, no other field (400). Stored under the same SHA-256 of the invite id as the other tables; the same install
  and date again replaces the row. At most 60 installs (429 for a new one after that).
- Sent by `shared_learning.sync_friend_stats` in each `tick()` (friend PCs only, at most every 25 minutes, only when the
  days or the version changed, only days since that PC's activation). Off with `"shared": {"friend_stats": false}` or
  with all sharing off. Friends are told in the pack's README ("Your daily use counts"), as rule 126 asks: no question
  and no click.
- **GET `/v1/friend_stats`**: the owner only (`Authorization: Bearer OWNER_KEY`; anything else 401). It reads his labels
  from the invite database (`SELECT invite_id, label, activated_at, cancelled_at FROM pins`, read only) and answers
  `{"friends": [{who, label, invite, activated, cancelled, version, last_seen, active_days, messages, shown, followed,
  followed_of, followed_share, picks: {haiku, sonnet, opus, fable}, first_day, last_day, savings: {days, requests,
  base_usd, actual_usd, saved_usd}}]}`, one entry per activated invite and per install with counts whose invite is not
  found (label null), newest `last_seen` first. `invite` is the first 8 characters of the invite id only.
- Nothing deletes these rows by age; 60 installs x a year of days is about 22,000 small rows.
- **To set up**: run once
  `npx --yes wrangler d1 execute relay-learning --remote --file=migrate-friends.sql --profile relay-invite`, then deploy
  with `npx --yes wrangler deploy --profile relay-invite`. Order: table, then Worker, then the 5.2 pack. A 5.2 copy that
  meets the old Worker gets a 404 and quietly tries again later.

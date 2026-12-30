# Working conventions for this repo

Notes for whichever Claude Code session touches this project next, so
decisions made once don't need re-deriving. If something here goes stale,
fix it in the same change that makes it stale.

## Git workflow

- Commit directly to `main`. No feature branches, no PRs -- explicit user
  preference, established after going back and forth on it. Don't
  reintroduce a branch/PR flow without asking first.
- Split commits by logical feature/concern where the diff allows it
  cleanly. When two features touch the same function in an interleaved
  way, it's fine to bundle them into one commit rather than force an
  artificial split -- but verify with `git diff --cached` (not just
  answer-counting through `git add -p`) before trusting a split actually
  landed the right hunks in the right commit.
- Smoke-test before every push: start the server, hit the main routes
  (`/`, `/trends`, `/flow`, `/accounts`, `/manual`), confirm 200s, check
  actual rendered content where a change could plausibly break rendering.
  This has caught real bugs (a 422 on an empty query param, a template
  reading the wrong field) before they reached `main`.
- Never commit `expense_tracker.db` or `.env` -- both gitignored. If a
  schema change needs testing against real data, back up the db file
  first (`cp expense_tracker.db expense_tracker.db.bak`, delete the
  backup once verified).

## Database

- No migrations (no Alembic) -- `Base.metadata.create_all()` only creates
  *missing tables*, it does not alter existing ones. Adding or removing a
  column on `Transaction` or `Account` needs a manual
  `ALTER TABLE ... ADD/DROP COLUMN` against the real `expense_tracker.db`
  in addition to the model change, or the app breaks on next insert.
- Real user data lives only in the gitignored `expense_tracker.db`. When
  testing against it, prefer read-only inspection; if you need to insert
  test rows, tag them identifiably (e.g. a note starting with `TEST `) and
  delete them again before finishing.

## App structure

- All routers share one `Jinja2Templates` instance from `app/templating.py`
  (registers a `static_version()` global for cache-busted static assets).
  Don't create a per-router `Jinja2Templates(...)` -- that was the
  original scaffold's pattern and was deliberately consolidated.
- Query params that can arrive as an empty string (e.g. a `<select>`'s
  "All ..." option posting `?account_id=`) must be typed `str | None` in
  the route signature and parsed manually (`int(x) if x else None`) --
  FastAPI 422s on `""` for a declared `int` param. Bit us twice already.

## Money/domain logic

- Credit card balances represent what you *owe* -- a liability, not an
  asset. Income/credits applied directly to a card reduce what's owed
  (subtract), not add to it; this was a real bug once (see git log).
- Refunds and paybacks (`Transaction.is_refund`, INCOME rows only): a
  friend paying you back, a store refund, a card credit. Balances count
  them like income (the money arrived), but every summary/trend goes
  through `spend_amount()` / `earned_amount()` in `services.py`, which
  subtract them from spending in their (expense) category instead of
  counting them as income -- use those helpers, not raw type checks, in
  any new total. The sync flags card credits and Zelle/Venmo/P2P-wallet
  inflows automatically (`_is_refund` in `plaid_sync.py`); pay and
  interest never. Employer reimbursements (BCG) are deliberately *not*
  refunds -- the user treats them as non-living income.
- Categories are a fixed, seeded list (`DEFAULT_EXPENSE_CATEGORIES` /
  `DEFAULT_INCOME_CATEGORIES` in `services.py`) -- no add-category UI yet.
  `seed_default_categories()` only inserts names that don't already exist,
  so adding to the list is safe to apply to an existing database.
- Each category the user checks in the Trends "Categories" dropdown gets
  a dedicated color in the stacked charts; unchecked ones fold into a
  shared "Other" bucket (see `get_category_color_series` in
  `services.py`). The pick is saved in the `settings` table (key/value,
  JSON); default is all. No limit on how many (user's call) -- there are
  10 dedicated `--cat-N` slots plus Other, enough for every seeded
  category; adding categories past that needs more validated slots.
  "Other" / "Other Income" are never offered -- they always fold.
- Flow page (`/flow`, `get_money_flow`): Sankey of sources -> total ->
  Living / Non-living / Saved -> categories. Both sides must always sum to
  `total`. A category whose refunds exceed its spending (usually
  uncategorized paybacks) can't be drawn as spending, so it enters on the
  left as "Paybacks" -- so its Living figure can be higher than the
  Dashboard's by exactly that much.
- The Dashboard's stacked cards are links that filter by `account_id`
  ("Show all" clears it). `dashboard.js` swaps `#month-view` in place so the
  slide is plain CSS clipped by the panel -- a cross-page view transition was
  tried and drew cards outside it.
- Card faces are drawn in CSS (`.face-*`), no image files. `card_face` in
  `templating.py` picks one by a word in the account name ("BofA CC" is the
  user's Columbia card), else a plain face.
- Budget: one living-spend amount per month, in `settings` as
  `living_budgets` ({"2026-12": "4000.00"}). The latest one at or before a
  month applies, so it carries forward and never rewrites the past; null
  means removed from then on. Set on Flow, shown on Flow and the Dashboard.
- The colors (`CATEGORY_COLOR_SLOTS`) come from the app's palette family
  and passed the dataviz validator only for *adjacent* slots -- so charts
  stack series in that fixed order, never sorted by amount.

## UI / charts

- UI is shared with the Clearbook capstone (../Expense-Tracker-Capstone) and
  was ported from it: light/dark theme tokens in `style.css` (never
  hard-code a color; `theme.js` + `_theme_toggle.html`), the `money` Jinja
  filter, the month heading (`_period.html`), the Dashboard gradient panels + tiles, one-line
  Accounts rows (Disconnect lives on the account's Edit page), 44px flat
  form controls, friendly 404/500 pages (`error.html`), chart category
  colors as `var(--cat-N)`. The Dec 2026 redesign (pill nav, gradient
  panels, tiles, Flow, budgets) is in Clearbook-Local but *not* yet in the
  capstone. Keep the two in step when changing UI.
- Clearbook-Local (../Clearbook-Local) is the shareable Mac-app edition
  of this tracker (own Plaid keys via a setup screen, data in
  ~/Library/Application Support/Clearbook). Port every UI *and* bank-sync
  change there too -- multi-user, so scope any new query to
  `account.user_id` / `owned_account_ids` -- then rebuild its zip with
  `build_mac_app.sh`. It was fully in step as of 2026-12-29,
  except `snapshot.py` (personal only).
- Every nav tab has the same left/right edges (1120px `.container`, stable
  scrollbar gutter); don't give a tab its own narrower column.
- The user prefers few words in the UI; don't add explanatory copy.
- An eye toggle hides the total balance (Dashboard) and the balance chart
  (Trends): `data-hide-balance` on `<html>`, set from localStorage by
  `theme.js` before paint, CSS does the hiding.

- Palette: "Dark Green Tropical" -- navy `#13243B`, dark green `#153D35`,
  green `#1D8B65`, teal `#2C9D90`, off-white `#F3F3F1` (tokens at the top
  of `style.css`). User-chosen; don't swap it out.
- Charts (Trends, Dashboard, Flow) are drawn client-side by `app/static/charts.js` (plain
  SVG, no chart library -- keep third-party JS out of an app holding bank
  tokens). The route passes plain data via a `|tojson` script blob.
  Every chart needs a real Y-axis; the balance chart starts at $0 and the
  mouse wheel zooms its floor.
- Nav order is Dashboard > Trends > Flow > Accounts > Manual (user-specified,
  Flow added Dec 2026).
  "Manual" is the hand-entry form (cash, or anything the sync can't see);
  `/transactions/new` and the old `/import` URLs redirect there.
- "Living" comes first (and is the default) wherever Living/Total toggles
  appear. On the Dashboard one switch drives both the figures and the
  categories. Toggles are `.segmented` rows (CSS radio + `~`, no
  JS; per-id rules in `style.css`).

## Importing transactions

Plaid sync (`app/plaid_sync.py`, runs in a background thread at launch
and every `SYNC_INTERVAL_HOURS` after, plus a per-account "Sync now") posts straight to the ledger -- no
review queue (the user found the queue too much work once real data
flowed). What keeps that safe:
- Every row a sync touches carries a unique `plaid_transaction_id` (or
  `plaid_pair_transaction_id` for the other side of a transfer), so a
  re-sync is idempotent.
- A new Plaid transaction first tries to *adopt* an unlinked hand-entered
  row with the same amount dated 5 days before to 1 day after it (banks
  post late, never early). Transactions are processed posted-before-pending,
  oldest first, and each claims the *oldest* candidate -- MTA posts several
  days of $3 fares in one batch, and nearest-date matching double-posted
  some. Adopted rows keep their own date/note/category.
- On an account's first sync (cursor None), anything dated before the
  ledger's latest row is adopt-only -- that period was already
  reconciled by hand.
- Pending transactions post with `pending=True` and are updated in place
  when they post. After each sync, Plaid's *posted* balance is compared
  against the ledger minus pending rows.
- The user wants the app to run itself, not to babysit syncing: only
  problems the user must fix (a bank asking to sign in again --
  `NEEDS_USER_ERRORS`) get the red card on Dashboard/Accounts. Other sync
  failures just retry next cycle. A balance gap shows only after it has
  persisted `DRIFT_GRACE_DAYS`, as a quiet line on Accounts. Both pages
  show "Bank data updated X ago" instead.
  Exception: a gap that some subset of pending rows exactly explains isn't
  flagged -- the bank's balance often counts a charge as posted before
  Plaid's feed stops calling it pending, and a later sync resolves it.
- Card payments seen from both checking and the card merge into one
  TRANSFER -- in either order, and even when the bank labels the checking
  side oddly (BofA calls its own card payment "LOAN_PAYMENTS_OTHER_PAYMENT",
  so it first lands as an expense; the card's payment credit then converts
  it). A card payment credit is never treated as a refund.

After a background sync with at least one account synced,
`app/snapshot.py` writes `expense-tracker-snapshot.json` (schema_version 1,
read by the user's Claude Duet dashboard) to `SNAPSHOT_DIR` from `.env` --
skipped if unset/missing, never raises. Figures must match the Dashboard
and Trends to the cent (it rounds like the `money` filter); aggregates and
display text only -- no tokens, Plaid ids, account ids or masks.

- A transfer needs two different accounts (form and route both check): one
  from a card to itself nets to zero and hid a real card payment. When
  an incoming card payment is edited into a transfer, its Plaid id moves to
  `plaid_pair_transaction_id`, so the checking side adopts the row when it
  syncs instead of posting a second one.

Anything before an account's `opening_balance_date` is ignored. Two
earlier import paths were removed once every bank account was on Plaid:
a Chrome capture extension, and Gemini-parsed statement paste with a
review queue (`PendingImport`; its empty `pending_imports` table is still
in the db, unused). Both are in git history if a non-Plaid bank ever
needs them.

## Security

This app holds real financial data and Plaid bank credentials. Binding to
127.0.0.1 keeps other *machines* out, but not other *websites* open in the
same browser -- the layers in `app/main.py` exist for that. Don't weaken
them without asking:

- `TrustedHostMiddleware` (127.0.0.1/localhost only) blocks DNS rebinding.
- `reject_cross_site_writes` rejects any POST/PUT/PATCH/DELETE whose
  `Origin` isn't this app -- CSRF protection.
- There is deliberately no CORS middleware, so no other site can read
  responses. It was once `allow_origins=["*"]` (for a since-removed browser
  extension), which let any website read data off the local server.
- Always bind uvicorn to `127.0.0.1`, never `0.0.0.0`.
- Plaid access tokens are Fernet-encrypted before hitting the db
  (`app/token_crypto.py`, key `PLAID_TOKEN_KEY` in `.env`). Never return a
  token (or its ciphertext) to the browser.
- Never disable TLS verification to fix a certificate error -- point the
  client at `certifi.where()` instead (see `app/plaid_client.py`).
- Any value interpolated into inline JS (e.g. an `onsubmit="confirm(...)"`)
  goes through `|tojson` inside a single-quoted attribute -- HTML
  autoescaping alone doesn't protect a JS context.
- `.env` and `expense_tracker.db` are `chmod 600`.

## Misc

- On macOS there's a separate double-clickable launcher app in
  `~/Applications` (outside this repo): a stay-open AppleScript applet whose
  `Contents/Resources/start.sh` starts the server and opens Chrome. It must
  stay open while the server runs -- macOS 27 force-quits anything an app
  leaves behind when it exits (nohup, setsid and launchctl don't help).
  Re-clicking it reopens the page; quitting it stops the server. Its log is
  `.launch.log`. After editing it, re-sign (`codesign --force --deep -s -`);
  macOS then asks for Documents access again.
- The app calls no LLM API. (`google-genai` was used by the removed
  statement parser; `anthropic` was an unused scaffold leftover.)

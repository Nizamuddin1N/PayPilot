# PayPilot — Guardrailed AI Buyer Agent

**AI Growth & Agentic Commerce.** A Razorpay test-mode merchant that's
fully transactable by an AI buyer agent, end to end — with visible guardrails,
a live audit trail, and graceful failure handling, not just a bot that talks
to its own store.

## Public demo on Render

[Deploy PayPilot to Render](https://render.com/deploy?repo=https://github.com/Nizamuddin1N/PayPilot)

The Blueprint requests free plans for one web service, PostgreSQL with pgvector
and a Redis-compatible cache. Review the estimate before confirming. The web
service sleeps when idle. [Free Postgres expires after 30 days](https://render.com/docs/free).
Use test data only. Export it before expiry or move DATABASE_URL to another
PostgreSQL provider with pgvector. The local Docker database stays separate.

Open [PayPilot](https://paypilot-6nfi.onrender.com/) for the demo home page,
`/test/checkout.html` for the shop, `/test/agent-chat.html` for chat and `/merchant` for
the dashboard. Register a new buyer in the shop. The first deployment creates
a merchant with MERCHANT_EMAIL and the generated MERCHANT_PASSWORD from the
web service's Environment settings. Keep the initial password private.
Changing this variable alone does not reset an existing account. Startup logs
report whether the configured credentials match without printing their values.
For an authorized reset, set `MERCHANT_RESET_COMMIT` to the exact 40-character
Git SHA being deployed and deploy that revision. Only a mismatch on the existing
configured merchant changes the password and revokes that merchant's sessions.
After verification remove the flag or set it to `off` to prevent reuse.

Checkout and Gemini chat stay disabled until you set the corresponding
RAZORPAY_KEY_ID (test only), RAZORPAY_KEY_SECRET and GEMINI_API_KEY in Render.
Check provider billing and quotas before enabling public chat. For signed test
webhooks, also set RAZORPAY_WEBHOOK_SECRET and register the HTTPS path
`/api/webhooks/razorpay` on the public domain. Redeploy after changing settings.

## Phase 11 • Checkout security

The buyer store and chat share **Security alerts**. Staff can use **Security**
to filter alerts and open a buyer's audit trail. The public dashboard demo
renders a fixed example without loading security records.

The purchase service scores eligible direct, cart and agent intents inside
the buyer lock, after hard policy checks and before creating an order or
reserving inventory. Only distinct eligible intents count toward velocity.
Approvals reevaluate current risk and keep the highest score already reached.
Browsing history and recommendations are never used as security evidence.

| Signal | Points |
|---|---:|
| At least 1.75 times the paid median and ₹500 above it | 30 |
| At least 3 times the median and ₹1,000 above it, replacing the 30 points | 65 |
| Elevated amount also unusual compared with its three nearest neighbors | +30 |
| Four or five distinct checkout intents within two minutes including this one | 35 |
| Six or more within two minutes | 65 |
| Two provider-confirmed failures in ten minutes | 35 |
| Three or more in ten minutes | 65 |
| Overall or matching channel permissions relaxed in ten minutes | 25 |

Amount checks need five paid purchases. They use up to 80 paid orders
created within 90 days. With eight or more samples, a local, unsupervised
nearest-neighbor check compares the third-nearest log amount distance with
historical leave-one-out distances (90th percentile with a 0.40 floor).
These initial thresholds are heuristics. The capped 0–100 score is a review
priority, not a probability or a validated fraud prediction.

At 60 points the existing five-minute approval flow requires the buyer's
password. Only the browser approval endpoint accepts it, separately from
chat. Three failed verification attempts in a rolling ten-minute window
pause further password checks for purchases and AI permission increases.
This is password reauthentication, not MFA. Rejecting remains available.
An identity check does not capture payment or bypass existing guardrails.

For a disposable test account, set a manual confirmation threshold below
the price of an available item. Start and reject five separate checkouts
within two minutes. The sixth should prompt for verification without
reserving inventory. Reject it, inspect **Security alerts** and reset the
test account's threshold. No payment is needed.

Buyer-only `GET /api/me/security` and staff-only `GET /api/analytics/security`
show up to 50 alerts over 30 days. This is a display window, not a deletion
policy. The new security_events table is created on startup. Run
`python -m unittest test_phase1 -k phase11` in the backend test environment.

## Phase 10 • Shopping memory and cart recovery

Open **Shopping memory** in the store or buyer chat. In the chat UI, try
“Remember I prefer wireless under ₹2,000”. A small browser parser proposes
fields for review. Check **Use saved preferences in chat** and save to enable.
The command itself stays in the browser. Other messages follow the normal
Gemini chat flow. Review, edit, disable or delete preferences at any time.

- Buyer-only `GET`, `PUT` and `DELETE /api/me/shopping-memory` manage a
  revision-checked profile. It stores a preferred category, optional INR budget,
  preferred and avoided catalog tags and consent settings. The optional two
  inferred categories come from current Phase 8 signals only while both
  permissions are enabled. Saving or deleting resets the temporary Redis chat
  context under the conversation lock. **Clear chat** keeps the saved profile.
  Gemini receives hints on enabled turns and is instructed to prioritize the
  current request. Checkout authorization remains entirely server-side.
- **Continue cart** uses the existing persistent basket. New cart lines snapshot
  the original unit price. Older lines have no comparison until their next edit.
  Quantity shortages, price changes and alternatives are visible in the cart.
  Adding an alternative never silently removes an item.
- **Review expired cart** lists up to three recent expired basket holds from
  the past 30 days. Active payments still use the existing resume flow.
  `GET /api/cart/recovery` returns the count and previews. Submit the preview
  version and either `restore` or `dismiss` to `POST /api/cart/recovery/{order_id}`.
  Restore requires an empty cart, a matching unpaid Razorpay order still in
  created state, unchanged preview prices and enough available stock for every
  line. The backend locks and rechecks the local records and consumes the
  recovery option once. It neither reserves nor pays. Check any pending payment
  before starting a new checkout since the original provider order can settle late.
- Startup creates three additional tables without modifying existing columns.
  Run `python -m unittest test_phase1 -k phase10` with the backend test environment
  and a disposable Redis instance. Gateway and Gemini calls are mocked.

## Phase 9 • Store recommendations

Sign in to the buyer store. **Discover** shows affordable in-stock options from
different categories. Enable **My activity** and open product details. After the
next activity batch, **For you** and **Recently viewed** use the last 30 days of
your own activity. **Similar** compares a specific item, even with history off.
An active catalog search hides the shelf so exact results stay intact.

- `GET /api/me/recommendations` returns up to three picks and three recent
  distinct detail opens. Add `?similar_to=ele-004` for explicit alternatives.
  **Not interested** and **Restore** use `PUT /api/me/recommendations/feedback`
  with the current history revision, product ID and a boolean `hidden`.
  Pausing ignores history and hides feedback controls. Clearing history resets
  personalization including hidden picks. Feedback does not remove catalog items.
- Ranking reads the journal directly. Impressions have zero weight. Search results
  are weak evidence, opens and time spent count more, and cart adds and purchases
  carry the most weight. Removal lowers interest. The newest three events per
  type and product contribute with diminishing weights and a seven-day half-life.
  Up to eight positive product interests influence the ranking.
- Product similarity uses local MiniLM cosine similarity (40%), shared tags
  (28%) and category (32%). Identical items score 1. The most influential product
  provides an explanation. Category and tag scoring still work without the model.
  Only product text goes into the encoder. Weights are heuristics, not measured
  conversion improvements. This scans the small demo catalog on each request.
- Manual checkout rules apply to each product separately, including existing
  reservations, open orders and required approvals. Picks exclude cart items and
  products purchased during retained history. Recently viewed can revisit them.
  Suggestions never reserve stock or approve checkout. The store rechecks at purchase.
- Run `python -m unittest test_phase1 -k test_recommendations` in the backend
  environment. No new database tables, credentials or services are needed beyond Phase 8.

## Phase 8 • Buyer activity

Sign in to the store and open **My activity → Enable history**. Close the dialog,
search the catalog, expand **Product details** for a few seconds, then add an item
to the cart. Reopen **My activity** in the store or chat. The latest 50 events
appear first. The 30-day summary refreshes asynchronously. Pause to keep existing
history without adding events. Clear to erase the journal and profile summary.
Clearing keeps the current on/off setting. Pause first to start again with a blank history.
Separate order, security audit, aggregate search and chat records are unaffected.

- Buyer-only `GET /api/me/activity/settings` loads the preference. `GET /api/me/activity`
  returns the timeline and summary. `PUT` updates consent and `DELETE` clears history.
  Both changes rotate a revision so older tabs cannot replay queued events. Refresh
  other tabs after changes.
- `POST /api/me/activity/events` accepts up to 40 client signals per batch.
  The store reports a card at least half in view once per rendering, opening details,
  visible detail time (up to 300 seconds per segment) and the first search result
  or no match. These are approximate signals, not proof of attention. The journal
  stores no raw query, chat message, browser fingerprint or payment credentials.
  Browser delivery is best effort. Event IDs deduplicate retries within retained history.
- The backend records AI catalog searches, cart mutations and each distinct paid
  product in the originating transaction. The verified payment transition prevents
  double counting webhook and checkout callbacks. No backfill of older orders.
- A FastAPI lifespan task polls every five seconds when idle. Each profile stores
  its next refresh time in the same transaction as the events. PostgreSQL workers
  claim rows with `FOR UPDATE SKIP LOCKED` and rebuild counts and the three most
  explored categories (detail opens, cart adds and paid items). Failed transactions
  remain due for retry. Expired entries are excluded on reads and removed on the
  next worker pass. The task resumes when a sleeping service wakes.
- Tables are created on startup. No new service or API key is required. Run
  `python -m unittest test_phase1 -k test_activity` from the backend environment.

## Phase 7 local deployment

Start Docker Desktop with Linux containers and Compose v2. From this directory
with Python 3.12, run `python deploy.py up`. The first build downloads images,
packages and the pinned MiniLM model if absent. The app uses a new PostgreSQL
volume. Existing development accounts and orders stay in the development database.

Open the [merchant dashboard](http://127.0.0.1:18080/merchant),
[buyer checkout](http://127.0.0.1:18080/test/checkout.html),
[agent chat](http://127.0.0.1:18080/test/agent-chat.html) or
[API docs](http://127.0.0.1:18080/docs). Create your first merchant using
`python deploy.py staff you@example.com` and choose a password at the prompt.
Customers can register on the buyer pages.

| Command | Purpose |
| --- | --- |
| `python deploy.py status` | Check all five services. The gateway exposes only loopback port 18080. |
| `python deploy.py stop` | Stop the local services and keep the data. Run `up` to start again. |
| `python deploy.py backup` | Save the application database in backups/. Keep dumps private. Search vectors can be rebuilt. |
| `python deploy.py rollback` | Switch to the previous local API and dashboard images. Keep the images and use compatible database schemas and configuration. |
| `python deploy.py check` | Build and test a disposable stack on 18081 with fixture credentials. GitHub Actions runs this on pull requests and main pushes. |
| `python deploy.py recovery` | Run just the integration and recovery checks on 18082. |

Keep the generated credentials in `.trustrail-state/` private and together with
your local deployment. Back up before changing schemas. Image rollback leaves
database contents, environment settings and gateway files unchanged.
Redis is temporary. PostgreSQL stores accounts, orders and carts.

For provider calls, configure Razorpay test keys and Gemini settings in
`backend/.env` using the example file, then run `up` again. Provider quotas
apply. A local address cannot receive public Razorpay webhooks.
The checks use scripted provider responses. They need no provider account.

## Screenshots

*Everything below is a real run against the live system — real Gemini tool
calls, a real Razorpay test-mode order, real audit log entries — not mockups.*

**Buyer agent chat** — a purchase inside the guardrails, with the upsell
stretch agent's suggestion below it:

![Buyer agent chat](docs/screenshots/buyer-agent-chat.png)

**Merchant audit dashboard** — the same conversation's full timeline: catalog
search (self-correcting across two attempts), the confirmation gate, the
order, and the upsell suggestion, each in plain language:

![Audit dashboard](docs/screenshots/audit-dashboard.png)

**Catalog / order test harness** (no agent involved) — the Phase-1 flow this
was built on top of, `search_catalog` → order → real Razorpay Checkout:

![Catalog and checkout](docs/screenshots/catalog-checkout.png)

## What this is

An AI agent (Gemini, via function calling) can browse a real product catalog,
check a proposed purchase against merchant-configured guardrails, and place a
real Razorpay test-mode order — while every decision it makes is logged to an
audit trail a human can read in plain language, live, as it happens.

- **Separate purchase settings** for manual and AI checkout. By default,
  ₹2,499 shoes go straight to manual payment and require AI approval.
  A ₹3,499 keyboard exceeds the default AI cap, but manual checkout can proceed.
- **A shared shopping cart** with a single Razorpay order per checkout.
  Use **Add to cart** in the catalog or ask the agent to edit your cart.
  **View cart** on either page shows the current items and active checkouts.
  A T-shirt (₹499) and power bank (₹999) trigger approval for ₹1,498 when
  the agent checks out the cart. Adding items alone does not hold stock.
- **Ten-minute inventory reservations** start when the backend accepts checkout.
  Each order takes one budget slot. Closing the payment window leaves the hold
  available under **Resume payment**. Verified failure or expiry frees stock.
  A late capture that cannot be fulfilled records `inventory_review_required`
  for manual reconciliation. Expiry does not cancel provider orders or reset
  the spending budget.
- **Real payment-decline and out-of-stock recovery** — proven against actual
  Razorpay test-mode declines, not a hardcoded "pretend this failed" branch,
  including a genuine out-of-stock race (stock dropping to zero between order
  creation and payment) that triggers an in-stock alternative suggestion.
- **The catalog is independently queryable** by anyone — plain REST
  (`/api/catalog`, see [`backend/catalog-schema.md`](backend/catalog-schema.md))
  and a standalone [MCP server](backend/mcp_server/README.md), so any
  MCP-compatible agent, not just this project's own buyer agent, can transact
  with this merchant.
- **Stretch:** a second, smaller Gemini call suggests one complementary
  upsell item right after a successful purchase.

## Architecture

| Layer | Choice |
|---|---|
| Backend | Python 3.12 + FastAPI |
| Agent LLM | Google Gemini (`gemini-3.5-flash-lite`, free tier), via `google-genai`, function calling |
| Payments | Razorpay test-mode: Orders API, Checkout, Webhooks |
| DB | PostgreSQL 16 via SQLAlchemy and psycopg, SQLite for lightweight tests |
| Conversation history | Redis 7.4, last 10 completed turns per customer with a 30-minute idle timeout |
| Search | Local MiniLM embeddings with ONNX Runtime, cosine similarity in a dedicated pgvector service and keyword overlap |
| Frontend | Next.js 16 + Tailwind v4 — live sales, inventory and audit dashboard |
| MCP | Official Python MCP SDK, isolated in its own venv (see below) |

```
backend/
  app/            FastAPI app: catalog, orders, webhooks, the Gemini agent,
                   guardrails, audit log, failure handling, upsell
  static/         Minimal test harnesses (checkout flow, buyer-agent chat)
  mcp_server/      Standalone MCP catalog server, its own venv
  catalog-schema.md
frontend/         Next.js merchant analytics and audit trail
docs/             Original implementation plan and build-agent instructions
```

## Running it

**Backend**

For a fresh installation, configure an empty PostgreSQL database in `DATABASE_URL`.
On Windows with PostgreSQL 16 installed, run `./venv/Scripts/python local_postgres.py`
from `backend` after installing dependencies and again after a reboot. This creates
or starts a private server on port 55439. Use the password from
`%LOCALAPPDATA%\TrustRail\pg16\app.key` in the example URL. Keep existing
`.env` files and skip seeding on a migrated installation.

To import an existing SQLite database, stop the application and run
`./venv/Scripts/python -m app.migrate agentic_commerce.db` instead of seeding.
The importer verifies copied rows and rejects a populated target. Old anonymous
orders remain in the audit history without being assigned to new customers.

```bash
cd backend
python -m venv venv
./venv/Scripts/pip install -r requirements.txt   # venv/bin/pip on macOS/Linux
docker compose up -d --wait redis                # Docker Desktop or Docker Compose
cp -n ../env.backend.example .env                 # fresh setup only, fill in real values
./venv/Scripts/python -m app.seed                 # seed catalog + guardrail config
./venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/test/agent-chat.html` (buyer-agent chat) or
`http://127.0.0.1:8000/test/checkout.html` (plain order→payment, no agent).

**Frontend (merchant audit dashboard):**
```bash
cd frontend
npm install
cp ../env.frontend.local.example .env.local
npm run dev
```
Open `http://localhost:3000`. Use `http://localhost:8000` as the dashboard API
base so both URLs use the same hostname for cookies. Buyers register on either
buyer page. Create a dashboard account from the backend directory with
`./venv/Scripts/python -m app.create_staff merchant you@example.com`.
Use `admin` in place of `merchant` for access to the user list as well.

### Phase 8 spending limits

Select **Spending limits** on either buyer page. Existing buyer preferences
remain under **Overall** and apply to both channels. Clear a shared value to
manage it independently. Manual checkout has no additional default limits.
AI defaults to ₹3,000 per purchase, ₹5,000 daily and approval above ₹1,000.
Clearing the AI approval threshold restores the store default. Other blank
amounts remove that limit. Relaxing an AI channel rule requires the buyer's
password. Neither checkout method can override a store category restriction.

Use `GET /api/me/limits` for preferences, usage and channel settings.
`PATCH /api/me/limits` edits Overall. Append `/manual` or `/ai` for
channel edits. The checkout route determines the channel, including for carts.
Both the channel and shared budgets must cover the whole order. Each budget
uses its own totals. Older orders without a purchase intent count as manual.
The store transaction and daily cap columns are retained only for compatibility.
Daily and monthly totals use the UTC creation date and include open, uncertain
and retryable orders. Pending approvals are checked again when approved.
Existing provider orders remain payable. Use **Clear memory** in chat to remove
the account's assistant context without resetting orders, limits or audit records.
Redis listens locally on port 56379. Set `REDIS_URL` for another instance.
Restarting FastAPI retains context. Restarting this disposable Redis loses it.

Cart clients use `GET /api/cart`, `POST /api/cart/items`, and `PATCH` or
`DELETE /api/cart/items/{product_id}`. Use `DELETE /api/cart` to clear the basket.
Pass the returned version to `POST /api/cart/checkout` and reuse the same
`Idempotency-Key` when retrying a request. Re-read the cart after a conflict.
`GET /api/cart/open-checkouts` lists the buyer's resumable orders.
For multi-item purchases, read `items` on the order. The legacy `product_id`
field refers to the first line.

### Phase 9 emergency AI controls

On either buyer page, **Disable AI purchasing** immediately stops new agent
orders for that buyer. The default stop lasts until password-confirmed
reactivation. Choose one hour or 24 hours for automatic resumption at the
displayed time. A timed pause cannot shorten a longer or indefinite stop.
The stop button in an AI approval dialog always disables indefinitely.

**AI security** lists outstanding AI orders and the last 30 control events.
Search, manual cart editing and manual checkout keep their existing rules. A stop
revokes pending AI approvals permanently, including cart approvals. The
same buyer lock serializes local purchase acceptance and revocation. Orders
accepted before the stop may already be in flight or payable at Razorpay.
The app hides AI payment resumption during a stop and continues processing
verified payment events. Contact the merchant about unfamiliar orders.

Authenticated buyer endpoints under `/api/me/limits/ai` include
`GET /status`, `GET /security` and `POST /stop` with `duration` set to
`indefinite`, `1h` or `24h`. Use the existing channel PATCH endpoint with
`enabled` and the buyer's current password for early reactivation.

### Agent monitoring and automatic suspension

Open **AI security → Agent monitor** on either buyer page. The security
response includes the last 20 turn summaries and automatic stops for this
buyer, plus a rolling violation counter. Summaries show model responses
containing tools, calls executed and the outcome. They exclude prompts and
tool arguments. Existing detailed audit events are separate.

The server checks every proposed batch before executing its first tool.
It stops unknown tools, malformed arguments, duplicate cart edits, a third
identical lookup, or actions after checkout. A message can run at most 12
tools across eight tool rounds. Reaching the eighth round without checkout
ends the turn. Earlier completed rounds can have changed the cart, so review
it before retrying. Incomplete conversations stay out of chat memory.

Multiple checkout calls in one response trigger an immediate one-hour pause.
Otherwise three distinct flagged chat requests in five minutes trigger the
same pause. A denied AI purchase counts. A spending preview, ordinary stock
shortage, manual purchase or model outage alone does not. Retries with the
same request key count once within the window. A pause also blocks AI cart
edits. The security feed records the reason and staff can review it under
security alerts. Resuming starts a fresh count. A separate optional upsell
can only search, with up to six calls in three rounds. Invalid suggestions
are dropped without suspending the buyer.

### Merchant analytics

Sign in at `http://localhost:3000` with a merchant or administrator account.
**Overview** covers the last 30 UTC days by default. Change the dates to select
up to 366 days inclusive. Orders are grouped by creation date and current status.
Revenue sums paid orders in INR. Conversion divides paid orders by all created
orders. The average uses only paid orders. A failed order that later succeeds
counts once as paid. AI attribution comes from chat-initiated checkout. Older
orders without a purchase intent appear as Legacy.

Blocked checks count individual denials, including repeated checks. Top search
matches count the first product returned by successful text searches since
tracking began. The tracking table stores no query text or buyer identity.
Inventory alerts always reflect current available stock after holds, regardless
of date range. Orders marked for inventory review still count as paid.

The ID filter applies to the transaction list and CSV across all matching
pages. Expand an order ID for provider identifiers or choose View audit to open
the full buyer timeline. The timeline can include other orders by that buyer.

- `GET /api/analytics` accepts `start`, `end`, `order_id` and `page`.
- `GET /api/analytics/export` exports the selected range and ID filter.
- `GET /api/analytics/stream` sends authenticated server-sent events. PostgreSQL
  uses LISTEN/NOTIFY on commit with one listener connection per open dashboard.
  SQLite uses in-process notifications for single-worker development. On a
  reconnect the client reads a fresh snapshot. Keep response buffering off
  when proxying the stream.

### Semantic search and evaluation

For a new installation, install the backend requirements and set a unique
`SEARCH_DB_PASSWORD` in `backend/.env` before starting the search database.
Keep the password for subsequent restarts. From `backend`, after seeding the catalog, run

```powershell
./venv/Scripts/python -m app.embeddings
docker compose up -d --wait redis search-db
./venv/Scripts/python -m app.search
```

The first command verifies and caches the pinned MiniLM files in `.models`.
The last initializes pgvector on port 55440. Only public product vectors and
content digests are stored there. Price and stock always come from the main
database. Changes to product text generate new vectors on the next relevant
search. For this small catalog the service compares all filtered candidates.
Without pgvector, local cosine scoring is used. If the model is missing,
the shop displays a keyword-only notice.

Try “charge my phone while travelling” in the shop. Enter the maximum price
separately and select **In stock** to exclude unavailable items. The agent and
MCP accept `query`, `max_price_inr` and `in_stock` on `search_catalog`.

Run `./venv/Scripts/python -X utf8 -m app.evaluate` for a JSON report.
It compares keyword and hybrid ranking on the same 18 product prompts plus
three unrelated queries, and lists misses. The development set is scored
separately. MRR@5 averages the reciprocal of the correct product's rank,
with a zero for a miss. Both sets are small and hand-written.

The six agent scenarios use a temporary in-memory database and simulated
Razorpay orders. By default the tool plans are scripted. Add `--live` to
send the fixtures to the configured Gemini model using API quota. This checks
the shopping agent without Redis, HTTP or the optional upsell. The report
checks target-specific tool calls, resulting orders, policy decisions and
unknown product IDs. It cannot detect every unsupported statement in prose.
Provider errors are reported separately. Supply `--input-rate` and
`--output-rate` in USD per million tokens for an approximate per-case cost.

With Redis running and the embedding model installed, run
`./venv/Scripts/python -m unittest test_phase1` from the backend directory
for all six phases. The suite defaults to temporary SQLite. Set
`TRUSTRAIL_TEST_POSTGRES` to a PostgreSQL test URL to use a temporary schema.

**Razorpay webhooks:** need a public HTTPS tunnel to `localhost:8000`
(ngrok or Cloudflare's `cloudflared`) — point a Razorpay Dashboard webhook at
`<tunnel-url>/api/webhooks/razorpay`, subscribed to `payment.captured`,
`payment.failed`, `order.paid`.

**MCP catalog server** (optional stretch, isolated dependencies —
see [`backend/mcp_server/README.md`](backend/mcp_server/README.md)):
```bash
cd backend/mcp_server
python -m venv venv
./venv/Scripts/pip install -r requirements.txt
./venv/Scripts/python test_client.py    # proves it works, using the MCP SDK's own client
```

**Resetting to a clean demo state** (clears carts, reservations, test orders and audit history,
restores stock, leaves guardrail config untouched):
```bash
cd backend && ./venv/Scripts/python -m app.reset_demo
```

## Unit convention

Every `*_inr` value — database, agent tool inputs/outputs, audit log — is
**whole rupees**. The only ×100 rupees→paise conversion in the entire
codebase happens in `create_razorpay_order()`
(`backend/app/razorpay_client.py`), immediately before the Razorpay API call.

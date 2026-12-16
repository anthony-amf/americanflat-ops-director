# Weekly customer-service report

The Friday report for Giorgio. For one Monday–Sunday week, `cs_weekly_report.py`:

1. Pulls every Zendesk ticket created that week, with its full comment thread. Chat
   transcripts, contact-form text and voicemail transcripts are all in the comments.
2. Finds the product behind each ticket: a SKU written in the ticket (checked against
   Shopify), otherwise the Shopify order number looked up through the Admin GraphQL API.
3. Has Claude (`claude-opus-5-5`, low effort, structured JSON output) sort each ticket
   into one of 11 fixed contact reasons, plus a damage type, mood and customer quote,
   and flag spam and social-post comments. Zendesk tags are not used.
4. Writes `out/<week>/report.md`, `tickets.csv` and `summary.json`. The next week's
   report compares itself with `summary.json`. Rows are also added to BigQuery when
   `BQ_TABLE` is set.

Zendesk threads, Shopify lookups and Claude results are cached in `cache/`, so
re-running a week only pays for tickets that changed.

## Setup

```bash
pip install anthropic requests
```

Add `google-cloud-bigquery` only if you set `BQ_TABLE`.

Settings come from the environment, or from a `.env` file in this folder or the repo
root. Variables that are already set win over the file.

| Variable | Needed | Notes |
|---|---|---|
| `ZENDESK_EMAIL` | yes | the Zendesk login the token belongs to |
| `ZENDESK_API_TOKEN` | yes | `ZENDESK_API` is accepted as another name for it |
| `ZENDESK_SUBDOMAIN` | no | default `americanflat` |
| `SHOPIFY_STORE` | for products | e.g. `americanflat.myshopify.com` |
| `SHOPIFY_CLIENT_ID`, `SHOPIFY_CLIENT_SECRET` | for products | from a Dev Dashboard app with `read_orders` and `read_products`; the script swaps them for a 24-hour token each run |
| `SHOPIFY_ADMIN_TOKEN` | instead of the two above | only if you already have an older admin-created custom app's `shpat_…` token |
| `SHOPIFY_API_VERSION` | no | default `2026-10` |
| `CS_REPORT_ANTHROPIC_KEY` | for Claude | use this name in cloud environments, which hold back `ANTHROPIC_API_KEY` |
| `ANTHROPIC_API_KEY` | for Claude | works on your own computer; or sign in once with `ant auth login` |
| `BQ_TABLE` | no | `project.dataset.table`; needs a Google account that can write to the table |

Without the Shopify settings the script still runs. It skips the lookups and the
Data coverage line says so.

## Run

```bash
cd cs-weekly-report
python cs_weekly_report.py --week-start 2026-11-23 --limit 10   # quick live check
python cs_weekly_report.py --week-start 2026-11-23              # the full week
python cs_weekly_report.py                                      # last full week (for the Friday run)
```

Other options:

- `--no-llm` sorts with keyword rules instead of Claude. It's free, but mood, quotes,
  and the spam and social flags come out blank.
- `--no-shopify` skips Shopify.
- `--workers N` sets how many Claude calls run in parallel (default 8).

A full week of about 220 tickets takes about 1–2 minutes to download the Zendesk
threads the first time, then 1–2 minutes of Claude calls.

## How tickets are counted

- **Channel** comes from how the ticket arrived:
  - **phone:** Zendesk Talk voicemails, plus Quo "Missed call" tickets
  - **chat:** messaging
  - **social:** Facebook and Instagram
  - **contact form:** "New Contact Us Request"
  - **email:** everything else
- **Missed calls with no voicemail** have no content, so they are counted under Phone
  and not sent to Claude. Voicemails have transcripts, so they are sorted like any other
  ticket.
- **Contact reasons** count only real customer contacts. Spam, social-post comments,
  empty missed calls and tickets merged into another ticket ("Merged into #…") are counted
  separately at the top of the report.
- **Damage** is the tickets whose main reason is "Damaged item": a product that arrived
  damaged or defective. Missing parts or hardware count as "Missing item or part", and
  damage the customer caused or lost packages aren't counted as damage.
- **Product lists** rank only exact names from a Shopify order or SKU. Vague descriptions
  like "picture frame" still appear in tickets.csv but aren't ranked.
- **Order numbers:**
  - **Shopify:** 5 digits after `#` or "order". The script skips `#` numbers after
    "ticket", "merged into" or a street address, because those are Zendesk ticket numbers
    or our own address in email footers.
  - **Amazon:** `123-1234567-1234567`.
- **Product** comes from, in order: a SKU in the ticket; the Shopify order line the
  customer is talking about (Claude picks it from the order's items); or what the
  customer wrote.
- **Mood** is Claude's reading of the customer's tone, because Zendesk satisfaction
  surveys are "unoffered" on every ticket.
- **"Can customers reach us?"** (added 2026-12-15, see `../cx/CX-PLAN-2026-12.md`):
  - **First reply** is the first public answer written by a person. That means a
    Zendesk agent, or an "Americanflat:" line inside a chat transcript. The AI bot and
    automatic emails don't count. It's measured in business hours from when the ticket
    was opened: weekdays 9am to 4pm ET, skipping weekends and the holidays listed in
    `CS_HOLIDAYS` at the top of the script (add each new year's dates there). One
    business day is 7 hours. tickets.csv also keeps the plain clock time.
  - **Chat replies likely never seen:** a person answered more than an hour after the
    chat started, and the customer left no email, so the reply sits in a closed chat
    window.
  - **Unanswered calls** are missed calls plus voicemails. Tickets from the same number
    within 10 minutes count as one call, because Zendesk and Quo often both log it.
  - **Chasing** is Claude's flag for customers who say they already tried to reach us
    and didn't hear back.

The 11 reasons, the damage types and the moods are lists at the top of the script.
If you change them, also bump `PROMPT_VERSION` so cached results get sorted again.

## Known gaps

- Answered phone calls aren't included, only voicemail transcripts. The next step is
  joining Quo call transcripts from BigQuery.
- For tickets with only an Amazon order number, the product comes from what the
  customer wrote.
- Callbacks are made from Quo, so the report can't yet show how fast missed calls
  were returned.

## Weekly tracker (trend over time)

Giorgio asked (Dec 15) to see customer service over time, like the D2C
dashboard: what share of orders start a ticket, what share are damaged, and
whether replies are getting faster.

```bash
python cs_weekly_report.py --include-weekends      # last full Mon-Sun week
python cs_trend.py                                 # rebuilds ../cx/cs-weekly-tracker.html
```

- Counts distinct customers per 100 Shopify orders, so one person writing
  three times counts once.
- Weeks must be run with `--include-weekends` (Mon-Sun, same as orders).
- Order counts live in `orders_per_week.csv`. The report's Shopify app can only
  see the last 60 days (no `read_all_orders`), so `cs_trend.py` only adds recent
  weeks and keeps older counts as stored.
- Published page: https://claude.ai/artifact/4JFkuKYk6aqZd9idcjqjE8
  (republish the same artifact; don't mint a new one).

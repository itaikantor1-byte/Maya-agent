# Maya → Telegram monitor

Reads only authenticated mail from `maya@mailtase.co.il` using IMAP EXAMINE and BODY.PEEK[]. Opens the original Maya report link from data-mce-href, renders the report page with Chromium, discovers its HTML/PDF attachments, and submits the **public original documents** to Gemini. PDFs are sent intact, including scanned pages and slides; there is no guessed PDF path or silent page truncation. Private email bodies and mailbox credentials are not sent to Gemini.

Classification is structured and validated. Unknown results remain retryable. SQLite stores the mail cursor, report IDs, previous material summaries, pending analyses and Telegram outbox. Failure is never recorded as non-material. Model-based comparison handles translations and corrections against the latest 100 material reports; this is best-effort semantic dedup, not a guarantee. A failed report is retried every 15 minutes, with one qualified notice after three failed attempts.

## Deployment (not yet performed)

Use the Dockerfile for a **single** Render Background Worker. The existing native Python service may need migration to Docker; inspect its configuration before doing so. Do not run the old and new worker simultaneously against the same bot. Attach a persistent disk at `/var/data` and ensure the worker user can write it. Do not assume ephemeral Render storage will retain state across deploys. Adding/migrating a service or disk may affect cost and needs an explicit deployment decision.

Keep existing secrets in Render:
- GMAIL_USER
- GMAIL_APP_PASSWORD
- TELEGRAM_BOT_TOKEN
- TELEGRAM_CHAT_ID
- GEMINI_API_KEY

Additional required values:
- STATE_DB=/var/data/maya.sqlite3
- GEMINI_MODEL: an available PDF-capable GenerateContent model for this account. Set an explicit model after checking availability; no hardcoded retired model or automatic fallback.

Optional GMAIL_FOLDER defaults to INBOX. It must be the mailbox receiving Maya mail. Messages archived by Gmail filters before arrival in this folder are outside this folder's scope.

First start establishes a boundary at the latest Maya email and watches subsequent arrivals. It deliberately sends no history backlog. Existing pending jobs survive restart only with persistent storage. A changed mailbox UIDVALIDITY stops scanning with a log warning until an operator reviews the mailbox and rebaselines it; queued work still runs.

Start: `python main.py`. No startup Telegram message and no Telegram command polling are implemented. The bot pushes analyzed reports automatically. `/check` is not implemented in this version.

## Company cards

Every company has a card (`cards.py`) with its latest official figures: revenue, profit, cash flow (last 12 months), balance sheet, market value and traded bonds. The data comes from Maya's public company endpoints and exchange rates from the Bank of Israel, so it is free and uses no AI. Cards refresh about once a day, one company every 45 seconds, and again when the company publishes a periodic report.

- The card is given to the model as background for judging size.
- The model points at the new amounts in the filing (`impacts`). The code checks that the amount, its scale and its currency are written in the document, then computes the percentage of the matching line (for example a one-time gain against 12 months of net profit). Anything that cannot be verified is dropped, and the alert goes out without it.
- Ratios are descriptive. There are no universal strength bands or percentile rankings from the bot's selected sample. Backlog is not recognized revenue; acquisition consideration is not profit; financing is not deleveraging.
- A measured business change rejected without an economic explanation gets a bounded second look. A small percentage alone does not establish immateriality.
- Every quarterly, half-year and annual report is kept per company (`card_reports`): revenue, cost of sales, expenses, profit, cash flow and balance sheet, from the start of that year. The first refresh also stores the two comparison periods Maya returns.
- Order backlog, mature portfolio (צבר בשל), connected MW and full-year EBITDA are not in Maya's structured data. They are taken from the periodic report itself and saved (`card_kpis`) only when the number and unit are found in the report's text and the date matches. They then serve as the base for percentages in later filings.
- Measured events are kept. Once a later report is out, the card shows how the same line has moved since, and the model sees it next time. The change includes other causes too.
- The owner can send `/card <company>` to see a card.

## Mailbox outage notice

When Gmail has not been read successfully for `MAIL_OUTAGE_MINUTES` (default 20), the owner gets one Telegram message with the reason, a reminder every 24 hours while it lasts, and a message when the connection is back, including how many reports became too old to send. Subscribers do not get these. It cannot report the whole worker being down; Render's own failure notification covers that.

## Validation

`python run_offline_tests.py`

This runner clears credentials from the test environment and blocks HTTP, sockets and subprocesses. Provider transport is mocked explicitly; tests never invoke a real AI provider or send mail/Telegram.

Public-document discovery smoke check (no mail, Gemini or Telegram calls):
`python main.py --inspect https://maya.tase.co.il/reports/details/1778748`

After deployment, verify document discovery, the chosen model's structured PDF response, persistence across restart, read-only Gmail flags, and one delivery to the configured private chat. These live checks require the selected Render workspace and secrets already stored there; they have not been executed by the local tests.

## Limits

12 attachments, 12 MiB per file and 18 MiB combined encoded input. Larger or inaccessible reports remain unknown and retry; they are never truncated and called non-material. The AI has no trading/email tools and no external browsing tools; it must disclose missing company baselines instead of inventing them. Semantic materiality remains a judgment and can be wrong.

Telegram lacks an idempotency key for sendMessage. If the server accepts a message but the connection dies before acknowledgment (or the worker stops before persisting success), retry can produce a duplicate. Ordinary restarts and acknowledged deliveries are deduplicated. Single-message notifications avoid partial multipart delivery.

This worker is independent of the ChatGPT Maya automation. Deploying it does not modify or disable that task.

## Analysis providers

Tried in order, one attempt per dispatch; a blocked or failing provider passes the report to the next one.

1. Gemini: `GEMINI_MODELS` (comma-separated, e.g. `gemini-3.8-flash,gemini-4-hydrogen`; default `GEMINI_MODEL`). Free tier: 20 requests/day per model. `GEMINI_DAILY_LIMIT` (20) and `GEMINI_PRIORITY_RESERVE` (6) keep the last requests for financial reports and deals.
2. Any OpenAI-compatible API, configured only in Render, up to 5 slots:
   - `COMPAT_1_URL`: API base or full `/chat/completions` URL (https only)
   - `COMPAT_1_KEY`, `COMPAT_1_MODEL`
   - optional `COMPAT_1_NAME` (shown in logs) and `COMPAT_1_MAX_CHARS` (skip reports with longer input)
   - then `COMPAT_2_...` and so on.
3. OpenRouter free models: `OPENROUTER_API_KEY`. Mistral was removed from routing at the owner's request; this change does not restore it.

Changing any key clears that provider's cooldown on the next start.

## Company context and publication quality (company-quality-v1)

`quality.py` adds source-backed memory without resetting existing cards, jobs, mail cursors or the outbox:

- New model facts carry an exact quote, source URL, PDF page (or HTML), period and scope. The quote is checked against the current document before storage. Numbers and units, the metric, period tokens and scope must be present. Missing values remain missing; zero is retained only when reported. Segment/project and forecast facts are kept separately and cannot become consolidated denominators.
- Company cards group verified facts into activity/backlog, profitability/cash flow, financing and forecasts. The original period and citation are retained. Historical forecasts are not presented as currently valid. Exact named-project stages are stored separately; an expected completion cannot become a completed milestone, and milestone memory is never proof of Telegram delivery.
- During idle time, at most one already-known periodic report is read every 90 seconds to verify saved fact pointers or extract unambiguous labelled lines. At most three discovered official attachments are read, within existing byte limits; failures back off for a day. There is no model call, reclassification, historical job replay or notification. Ambiguous tables remain missing. This is gradual enrichment, not a claim that every company card is complete.
- Before a new model decision is accepted, central monetary/percentage/capacity claims are checked against the current filing, verified historical facts or the official company baseline. Current transaction amounts do not need an invented financial period or consolidated scope to pass the numeric check, but they cannot become reusable financial facts without that evidence. A material alert must explain what is new, its relation to the company, the economic mechanism and remaining conditions. A development partnership cannot be rejected solely on initial order size without a strategic assessment. Reinvestment does not prove profit or cash-flow neutralization. An insurer-status headline triggers source review, not automatic classification.
- Failed evidence checks receive one additional review. Unresolved cases become `unverified`, never `not_material`, and do not enter the outbox. The existing economic review may separately run once. Passing checks adds no model call. Source quotes increase input/output size; actual provider cost is not available here.

Health logs expose verified-fact/company counts, event stages, enrichment coverage and checked-report counts. Per-report logs include issue codes, provider and analysis time; these are operational measures, not overall accuracy. The fixed offline regressions cover the observed Qualitau 1791547, Nayax 1791534 and Hagag 1791489 failure classes using synthetic outputs, plus units, periods, company/project separation, lifecycle evidence, one-review limits and no-replay/no-outbox invariants.

The checks do not prove complete semantic accuracy: matching a quote or a number does not by itself validate every accounting interpretation. Unreadable scans, ambiguous tables, incomplete company coverage and project-name variants remain limitations for monitoring and sampling. Deployment verification must inspect the exact live commit and the worker's startup/health logs; no synthetic report is injected into production.

# Power SI

FastAPI serves a synthetic revenue investigation and one-month pricing comparison. Python calculates USD cents and review sentiment. The configured model interprets questions and suggests an investigation.

## Run the two local sites

Use two terminals in this folder. Set the provider keys in the gitignored `.env` using [.env.example](.env.example) as a guide.

```powershell
uv run --locked --env-file .env uvicorn app.main:app --reload
```

```powershell
uv run --locked uvicorn app.storefront:app --port 8011
```

1. Open the [workspace](http://127.0.0.1:8000). Register with an email and password. The Power SI preset saves the four curated benchmarks. A different company starts with a search of the [YC startup directory](https://github.com/yc-oss/api) using its product and audience. Scans shortlist by keyword and ask the model to rank candidates when available. Directory links are leads for review. Only the four curated parsers supply verified prices.
2. Use **Scan for competitors** for more candidates. A unique company and domain pair prevents duplicates. Login restores the profile and watchlist. Each account gets the same simulated customer history scaled to its monthly price.
3. Use **Product reviews** in the sidebar for the signed-in company's storefront. The [root storefront](http://127.0.0.1:8011) belongs to the guest demo. Each product link is public to anyone with the URL. The two services share local SQLite storage in `data/workspaces.sqlite3`.
4. Select **Demo** and type “What happened to MRR in December?” into **Ask Power SI**. Compare November and December, add a December review, then ask again. The **Demo cancellation assumptions** control allows up to 20 extra simulated cancellations.

On HTTP 429, temporary server failures or connection errors, the backend tries the fallback Gemini model and then OpenAI if configured. Restart the dashboard after editing `.env`. Diagnosis and discovery have local rule-based fallbacks. Manual scenario editing also works without a key. Review text stays local. The model receives aggregate counts, while discovery sends product and audience descriptions and shortlisted directory entries.

## Analyze imported company data

Sign in and open **My data → Import data**. Upload monthly USD MRR and customer reviews as CSVs. The revenue file needs at least two different months.

```csv
month,mrr_usd
2026-11,5000.00
2026-12,4500.00
```

```csv
date,stars,body
2026-12-04,2,"Exports are slow."
```

The review importer can also open a public HTTPS CSV feed or a page with dated JSON-LD reviews and ratings out of five, when the website permits browser access. A CSV export works with a URL attached as provenance. Imports replace the selected dataset. Power SI stores uploaded MRR and classified review records in the signed-in workspace.

Ask in natural language. The model routes historical questions to a comparison of the latest two uploaded months and review sentiment. A question such as **What if MRR falls 10%?** applies the stated change to the latest MRR. The tool trace shows which route the model selected. Pricing and cash scenarios based on synthetic subscription assumptions remain available in **Demo**.

**Sources and tools used** lists executed backend steps and provider attempts. HTTP 429 appears in the trace and in the API-limit notice. Signed-in users can set keys in **API settings** without restarting the dashboard. The server holds overrides in memory for up to eight hours or until sign-out, key removal or restart.

| Analysis area | Tools in use | Extension point |
| --- | --- | --- |
| Data intake | CSV validation, browser review feed reader, workspace SQLite | Stripe billing and product analytics adapters |
| Revenue analysis | Python Decimal and last-two-observation comparisons | Cohort breakdowns and rolling anomaly detection |
| Customer reviews | Rating and keyword classification by month | Validate semantic tags on labeled reviews |
| Competitor prices | Official pricing captures and SQLite observations | Scheduled collection and price-diff evidence |
| Questions and charts | Structured model responses, approved chart IDs, Canvas and HTML | Additional chart IDs as new fields become available |

## Data sources

Power SI's fictional 2026 ledger has 105 subscriptions over 12 months. Each account pays $50 monthly until its cancellation month. Twenty of the remaining agencies make up the at-risk group by assumption. Open **Subscription history** to reconcile totals or use `GET /api/subscriptions` for individual records. The initial $50 to $40 rival change is a fictional exercise.

Ask “Compare our listed plan with all competitor prices” in either data source, or name a specific vendor. The radar uses [Monetisation AI Starter](https://monetisation.ai/pricing), [Baremetrics Launch](https://baremetrics.com/pricing), [ChartMogul Free](https://chartmogul.com/pricing/) and [Competitors Team](https://competitors.io/pricing). These plans cover different capabilities. The answer links the official page, capture date, and preceding capture when available. Use **Refresh prices** while signed in to capture the currently published prices. In **Demo**, ask “What if we match Baremetrics and retain 16 accounts?” to use the recorded price with the demo’s retention assumptions.

The API reads a bundled first observation for each plan plus local SQLite history. Refresh from the project directory with

```powershell
uv run --locked python -m app.radar
```

Reload the dashboard after capture. The collector visits only the four URLs in `app/radar.py`. It stores dated price evidence in `data/prices.sqlite3` and reports failures while keeping the last valid observation. `GET /api/competitors` returns the latest and preceding observations. A changed price establishes a difference between captures. Its effective date and impact on cancellations require independent evidence.

## Start locally

From `saas-what-if` in PowerShell:

```powershell
uv sync --locked
uv run --locked uvicorn app.main:app
```

Open the [pricing simulator](http://127.0.0.1:8000/). **Edit assumptions** runs the calculator locally. Change annual signups from 8 to 7 to see the MRR lead switch to matching the rival. For natural-language questions, start the server with the Gemini command below.

The [API explorer](http://127.0.0.1:8000/docs) exposes the same data. `GET /api/demo` returns the fictional revenue drop, competitor price evidence and the default comparison. Send the `simulation.assumptions` object to `POST /api/simulate` to reproduce the results.

| Scenario | Ending customers | Ending MRR | Next month cash |
| --- | ---: | ---: | ---: |
| Hold at $50 | 80 | $4,000 | $4,000 |
| Match at $40 | 88 | $4,220 | $4,220 |
| Offer 15% off annual | 86 | $4,240 | $7,980 |

The demo targets 20 of the 90 existing customers. It assumes no acquisition, full collection from retained customers, and annual invoices paid upfront. The cash column covers only the modeled month. Discounted annual invoices are rounded per customer in cents and the cohort's annual billing is divided by 12 for MRR.

## Try Gemini

Save a local `.env` file in this folder with `GEMINI_API_KEY=your_key`. The file is ignored by Git. You can set `GEMINI_MODEL` in the same file to override the default `gemini-3.5-flash-lite`. [Gemini model documentation](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite)

```powershell
uv run --locked --env-file .env uvicorn app.main:app
```

Open the dashboard, select a suggested question or type your own, and press **Run scenario**. Each question starts from the original demo assumptions. **Edit assumptions** builds on the latest successful comparison. The equivalent request to `POST /api/ask` is

```json
{"question": "What if seven customers take the annual offer at 20% off?"}
```

Inspect `interpretation` for extracted overrides and `simulation.assumptions` for the complete inputs. This prompt should set `annual_signups` to 7 and `annual_discount_percent` to 20. The expected annual-offer result is **$4,180 MRR** and **$7,260 cash collected**. Gemini can also return a clarification. The server reports a validation error if extracted values fail a cohort constraint.

## First real-data pilot

1. Pick one fixed-price monthly plan and currency. Import two dated billing exports with anonymized account IDs, subscription status, billing interval, quantity and recurring amount after discounts. Reconcile the monthly totals and cancellations against the billing dashboard. Store both snapshots in SQLite.
2. Save two dated versions of a comparable rival plan, including source URL, currency, interval and seat basis. Show the last unchanged and first changed observations. The first capture alone establishes a baseline.
3. Build the context and assumptions from one versioned snapshot. Replace the demo constants in both the FastAPI handlers and Gemini instructions with that snapshot. Send its ID with each request so an update during a comparison cannot change the inputs. Keep retention and offer acceptance editable and label them as assumptions.
4. Record what customers actually paid and which accounts stayed. Compare those outcomes with saved runs. Use a small controlled offer test to estimate how many extra customers the discount retains. Automate billing updates and pricing captures once the manual reconciliation works.

## Verify

```powershell
uv run --locked pytest -q
```

The local suite checks the demo totals, the one-customer reversal, validation and the complete Gemini request/response path with a mocked provider. Run this opt-in set to measure actual model extraction with four prompts:

```powershell
$env:RUN_LIVE_GEMINI = "1"
uv run --locked --env-file .env pytest -q tests/test_live_gemini.py
Remove-Item Env:RUN_LIVE_GEMINI
```

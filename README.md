# Power SI Revenue Workspace

FastAPI serves a single workspace for uploaded revenue, customer reviews and tracked competitor evidence. Ask questions in natural language and inspect the charts, sources and tools behind each answer.

## Run the integrated workspace

For the CSV investigation, Market radar and daily forecasts, run these commands from the repository root with Git, uv and Node installed on Windows.

```powershell
.\setup.ps1
.\start.ps1
```

Open [Customer retention](http://127.0.0.1:8765/) and choose **Try sample CSVs** or upload customer history and optional reviews. The [revenue workspace](http://127.0.0.1:8765/desk) shares account sessions with the analysis tools. See [the integration guide](SAAS.md) for CSV formats, source coverage and verification. Publisher page checks are off by default in this mode. Stripe is disconnected.

For a repeatable demo, follow [two different diagnoses for the same customer decline](SAAS.md#reproduce-two-different-diagnoses). The example files work offline.

## Run the standalone revenue workspace

From PowerShell in this folder

```powershell
uv sync --locked
uv run --locked --env-file .env uvicorn app.main:app --reload
```

Open [the workspace](http://127.0.0.1:8000/). Register or sign in, then use **Import data**. Copy [.env.example](.env.example) to `.env` and set `GEMINI_API_KEY` for model interpretation. Signed-in users can also configure session keys in **API settings**. Keys clear on sign-out or server restart and expire after eight hours. An optional OpenAI key provides another fallback.

## Import data

Monthly revenue requires at least two distinct months in USD.

```csv
month,mrr_usd
2026-11,5000
2026-12,4500
```

Reviews use dated ratings from 1 to 5 and text.

```csv
date,stars,body
2026-12-04,2,"Exports are slow."
```

The review importer also accepts a public HTTPS CSV feed or a page containing dated JSON-LD reviews when browser access is permitted. Uploads replace that workspace's previous dataset. Example files in `data/examples` are synthetic test fixtures.

## Ask questions

- How has MRR changed over time?
- Why did revenue fall in December?
- What are customers complaining about?
- Compare our listed plan with competitor prices.
- What if MRR grows 10%?
- What if we match Baremetrics?
- What happens if 25% switch to annual billing at 20% off?

The model interprets the question and selects relevant evidence. Python calculates the figures. The assistant can summarize computed facts, and a numeric check falls back to the factual summary if the model changes dollar amounts. A model outage uses conservative local routing. The tool trace records provider errors and fallback use.

Pricing simulations assume the listed monthly price applies to affected accounts. The tool checks the requested group against available MRR at that rate. Review counts cannot establish how many people pay. Annual simulations assume 25% of MRR switches if no account count or percentage is given. Immediate cash assumes annual customers pay upfront and everyone else pays monthly. These estimates do not predict actual retention.

Monthly forecasts require at least three consecutive months. With five or more observations, competing models use the same last two to four held-out months. Each step tunes Holt on earlier observations only. The displayed ranges have unverified coverage. Daily forecasts use a separate calibration workflow.

## Competitor evidence

Registration and **Scan for competitors** use the [YC startup directory](https://github.com/yc-oss/api) to discover possible matches. Review their relevance. Four curated pricing parsers read official public pages for [Baremetrics](https://baremetrics.com/pricing), [ChartMogul](https://chartmogul.com/pricing/), [Monetisation AI](https://monetisation.ai/pricing) and [Competitors](https://competitors.io/pricing). Power SI starts with these benchmarks. **Refresh prices** updates those sources and retains the last capture if a page fails.

Other discovered companies may lack a published price. Use **Record price** to enter a monthly plan price and its HTTPS source page. These entries are labeled user-reported and are scoped to the workspace. Plans may cover different features. Reviews and timing can suggest leads but cannot establish the cause of a revenue change.

## Verify

```powershell
uv run --locked pytest -q
```

The [API explorer](http://127.0.0.1:8000/docs) exposes the workspace endpoints. Existing synthetic simulator API routes remain available for older clients, and the dashboard no longer exposes a demo section.

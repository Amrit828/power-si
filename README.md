# SaaS What-If API

FastAPI serves a synthetic one-month pricing comparison. Pydantic validates the inputs, Python calculates the results in USD cents, and Gemini translates plain-English requests into a small set of scenario overrides. The sibling `IntelliM_Analytics_Engine` checkout is the reference for the FastAPI layout. This prototype has its own code and dependencies.

## Start locally

From `saas-what-if` in PowerShell:

```powershell
uv sync --locked
uv run --locked uvicorn app.main:app
```

Open the [pricing simulator](http://127.0.0.1:8000/). **Edit assumptions** runs the calculator locally. Change annual signups from 8 to 7 to see the MRR lead switch to matching the rival. **Reset demo** restores the original inputs. For natural-language questions, start the server with the Gemini command below.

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

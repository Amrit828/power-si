# Power SI retention and market analysis

Follow [the Windows setup instructions](README.md) and use one worker on loopback. Sign in at [Revenue workspace](http://127.0.0.1:8765/desk) before importing private company files. The guest workspace is shared locally. Keep credentials in .env and exports under private/. Never commit runtime databases.

The dashboard and retention investigation share sign-in and monthly review labels. Customer snapshots, subscription ledgers and daily metrics have separate imports. The original Power SI endpoints keep their names. Use /api/saas/ask and /api/saas/simulate for daily forecasts.

## Reproduce two different diagnoses

Use a disposable workspace. Each import replaces the current retention files for that product. These fixtures are synthetic.

1. Upload [arrivals](data/examples/retention-arrivals.csv) and [feedback](data/examples/retention-feedback.csv) together. In March, active accounts fell from 10 to 9. One account left in each period, but arrivals fell from three to zero. The first check is the signup and reactivation funnel.
2. Replace the customer file with [departures](data/examples/retention-departures.csv) and upload the **same feedback** again. The count still fell from 10 to 9. Five accounts left and four arrived. Two reviews from accounts that left mention pricing. Neither of the two reviews from accounts that stayed mentions pricing. The suggested pricing test is a hypothesis.
3. Expand **How did we reach this conclusion?** to see the arithmetic. Each upload includes one duplicate review. Select the earlier period to verify that March feedback disappears.

## Customer history and reviews

The [home page](http://127.0.0.1:8765/) checks customer history and optional reviews in one form. Use **Try sample CSVs** for an isolated preview, or download [customers.csv](web/customers.csv) and [reviews.csv](web/reviews.csv) as templates. Add public product details to start competitor discovery. Your current watchlist is reused when available.

The customer CSV needs at least two dates. Use `date,active_customers` or complete account snapshots with `date,customer_id`. The latter counts every listed account as active unless a status, active flag or positive MRR distinguishes paying accounts. Daily tier exports use `day,tier,active` and need every tier on every date. Dates can be YYYY-MM-DD or YYYY-MM, which represents month end. The home page compares the latest two dates, highlights the largest absolute drop between consecutive dates and lets you investigate earlier intervals. Without a home page CSV, existing subscription snapshots or complete daily counts can supply the comparison.

Review CSVs need a `body` column and can include `date` and `stars` from 1 to 5. Reviews after the starting snapshot through the ending date are included. Undated reviews are labeled and included in every interval. Use UTF-8 files up to 10 MB and 50,000 rows each. The preview is read-only. **Analyze files** saves totals and review evidence in the local workspace without retaining customer IDs or altering the forecast ledger. A new customer file replaces the previous retention import for that product. A review file alone replaces only its reviews.

Supply a stable `review_id` when available. Conflicting copies are rejected. Otherwise the importer compares normalized review text, date and customer ID when available. Identical anonymous comments on the same date may be merged. Upload both files together with matching `customer_id` values and dated feedback to label reviews from opening accounts that left or stayed. Only the outcome is saved alongside the review. Review counts can include multiple comments from one account.

The diagnosis compares arrivals and departures across three complete snapshots with equal spacing or a consistent calendar cadence. It treats reactivations as arrivals and missing accounts as inactive. Verify that each snapshot covers all accounts. Competitor news must fall after the opening date through the closing date. Current offers remain visible as context.

You can also paste feedback or explicitly simulate a labeled set of comments. These temporary changes leave saved files intact. Local keyword and sentiment rules summarize complaints. Ties and weak evidence stay visible. Use **Tailor this test with Gemini** for a product-specific experiment. This optional request sends the broad issue category, the public product description and public competitor information. It omits raw reviews and customer counts. Local advice stays available if Gemini cannot return a suitable proposal. A proposed test does not establish causation.

Subscription ledgers and their saved review associations are separated by company and website within a workspace. For imports made before this separation, reimport the ledger under the correct product and reattach its reviews. Legacy rows stay on disk without an assumed owner. Products with the same company and website share an identity. Use separate workspaces for separate products on the same site or for different companies with daily financial history.

Product descriptions come from the active discovery record. Price amounts and billing terms come from saved watchlist observations. The optional Google Search lookup sends only missing competitor domains through the configured Gemini route. Search excerpts require grounding metadata and a matching first-party URL, remain unverified, and never enter the price history or forecast. The app reads saved feed headlines without accessing competitor pages.

## Configuration

Copy .env.example to .env for Gemini. Choose INTELLIM_LLM=freellmapi with FREELLMAPI_API_KEY for the gateway on port 31415. Use INTELLIM_LLM=off to disable the analytics interpreter. The revenue dashboard supports session keys. Stripe remains disconnected unless an operator runs an explicit billing import.

Set INTELLIM_PAGE_MONITOR=on only to enable optional page monitoring. Set INTELLIM_FEEDBACK_MINUTES=0 in the environment to disable periodic checks.

## Recent competitor activity

Open [Market radar](http://127.0.0.1:8765/tools#radar) to compare published posts over 7, 30 or 90 days. The shorter windows also show the prior period. The feed uses the English US edition of Google News RSS with a site filter for each watched domain and an optional update channel. Only feed XML is requested. The server never follows an article link. The browser opens a story only when you choose its link.

**Refresh news** reads the feeds immediately. The scheduled monitor refreshes hourly by default. `GET /api/saas/activity` reads saved entries, and `POST /api/saas/activity` refreshes them. The feed keeps up to 100 distinct headlines per company from the latest 90 days. The app marks a failed or partial refresh, keeps prior results and separates watchlists by product. Publication times use UTC. Headline rules classify the posts, so check the link before acting on a headline. A publication date may differ from the rollout date. Index coverage varies and silent edits can go undetected. Feed items never update billing or replace price observations.

**Business data → Product** starts Gemini discovery from the public fields supplied. The default `INTELLIM_PAGE_MONITOR=off` skips homepage reads, competitor page checks, direct citation verification and retries. Sentiment continues through structured comment APIs. Previously saved pricing and releases remain available with their capture times.

Use `PUT /api/saas/product` with an object such as `{"product":"Payroll for hospitals","segments":["US hospitals"]}`, or include `company`, `website`, `product` and `segments` in `PUT /api/saas/profile`. Check `GET /api/saas/discovery` for progress. The watchlist persists in SQLite. Changes to the product context select a new watchlist. Financial amounts alone do not trigger another Gemini request. **Find competitors again** or `POST /api/saas/discovery` requests fresh suggestions. If Gemini is unavailable the app reports a failure and preserves any existing list for that context.

## Investigate revenue and test an offer

Open [Ledger & forecast](http://127.0.0.1:8765/tools#decisions). When no private metrics exist the desk opens the clearly labeled **Power SI example**. The synthetic accounts and sample comments stay separate from operating-company data.

**What happened?** compares two snapshots. Daily business metrics require complete MRR observations for every tier on each selected date. The breakdown shows net changes by tier. The account ledger separates new or returning accounts, expansions, contractions and cancellations. Opening MRR plus these signed movements equals closing MRR. Existing accounts are grouped by their opening segment. The cancellation slider previews an extra loss without writing it into any dataset.

To use a real account ledger, open **Business data → Subscription ledger**. Download the example CSV or supply UTF-8 columns `day,customer_id,segment,mrr,at_risk`. Use ISO dates, anonymized IDs, one currency, and 1 or 0 for the risk flag. Each date must cover the whole paid population. A customer present only on the opening date counts as canceled. Duplicate rows, negative MRR and invalid flags reject the entire upload. A valid import replaces the active ledger and leaves daily metrics untouched.

Add dated customer feedback under **What happened?**. The two equal-length windows end on the selected dates. Star ratings and English keywords classify negative comments by topic. Business mode also reads the company's imported survey and G2 snippets. Complaint counts, billing changes and nearby events guide investigation. They cannot establish a cause. The public competitor sentiment sample stays separate.

**What if?** models the next month for an at-risk group. Compare holding price, matching a rival only for retained accounts, or taking a discounted annual payment upfront. The most common flagged rate supplies the ledger default. Other prices stay in unaffected MRR. Tier totals alone do not identify who is at risk, so enter a count and retention estimates. Editing the price or account count unlocks starting MRR. Selecting a Market Radar reference copies a price only. Confirm currency, per-seat versus per-account units, discounts and commitment periods before comparing.

The result separates cash from MRR and shows the minimum number of signups needed to beat both alternatives. In the original example, eight annual signups produce $4,240 MRR and $7,980 cash. Enter “What if seven customers take the annual offer?” and matching leads instead. All other inputs stay fixed. Clear edits run locally. Ambiguous questions may send the question and numeric slots to the configured analyst. Account records, reviews and form values stay local. **Ask & forecast** retains the original daily-metrics forecast, quantile calibration and stress analysis.

The JSON endpoints are `POST /api/analysis/diagnose`, `/api/analysis/compare`, `/api/analysis/interpret`, and `/api/analysis/reviews`. Ledger import uses `POST /api/analysis/ledger?currency=USD` with a multipart file. Download the synthetic history from `GET /api/analysis/example.csv`. Inputs use major currency units and calculated money values use integer hundredths. The one-month model assumes full collections, subscriptions at one targeted rate, no new sales and no operating costs.

## Forecast validation

Inspect GET /api/saas/calibration or the Decisions table after a model fit. The [reproducible validation example](calibration-example.json) uses 1,200 synthetic days generated by scripts/check_calibration.py. It is not evidence of accuracy on a client's records.

The engine refits on expanding histories every 60 days, then scores future origins. For each horizon it estimates P10, P50 and P90 growth corrections from 30–180 past residuals. The latest calibration outcome must be available by the earliest validation origin. The last 30 eligible origins are reserved for validation. Accepted corrections must avoid increasing mean pinball loss, cover at least 60% of outcomes and stay within five percentage points of the raw model's absolute distance to 80% coverage or improve it. Rejected candidates and short histories retain raw forecasts. These are operational selection thresholds. Overlapping dates are correlated. Validation is used to select the correction, so it is not an independent performance guarantee. Earlier model versions require retraining to add this report.

Three quantile XGBoost models learn relative MRR growth with the horizon as a feature. Horizons are 30-day multiples through 360 days. With contiguous nonzero data, the 30-day horizon needs at least 90 days, and 360 days needs at least 420. Each horizon requires at least 30 usable training pairs. A first simulation trains if needed. Use `POST /api/saas/models/train` after adding history and `POST /api/saas/models/rollback` for the previous version. SQLite holds model bytes and the 30-day forecasts. An outage, promotion or billing incident on the latest complete day or the preceding day suppresses training. Forecast errors are reported only once actuals arrive. PSI compares recent weekly changes to earlier changes.

Scenario paths apply transparent pricing assumptions to marginal quantiles. Calibration covers the baseline forecast only. Scenario paths do not estimate causal response or guarantee joint coverage. Discounts leave unit costs unchanged. Annual conversion locks a fraction of current MRR and recognizes it monthly. Cash uses monthly collections, with no up-front annual payment, taxes or financing. CAC payback approximates profit per account using the starting account count. A missing exhaustion month means cash lasts through the chosen horizon.

## Integration sources

The [IntelliM Analytics Engine](https://github.com/Thiyaga1586/IntelliM_Analytics_Engine/tree/1d0ffd83aadc50a00d77d10aedceeb713a4250aa) supplied the basis for state storage, event attribution and forecasting. Power SI account, review and scenario modules are imported directly from this branch. See .gitmodules for the seven external dependencies and their repositories.

| Upstream | Code used in this application |
| --- | --- |
| [stripe-analytics-mcp](upstream/stripe-analytics-mcp/src) | Stripe pagination, normalization, open failed invoices, monthly recurring revenue and plan breakdown. The bridge uses the official client and upstream calculations. |
| [churnguard-ai](upstream/churnguard-ai/README.md) | The payment feature function from the notebook computes per-account failures, failure rate, downgrade and tenure signals as of the requested date. |
| [b2b-saas-revenue-quality-churn-os](upstream/b2b-saas-revenue-quality-churn-os/src/metrics.py) | Computes monthly revenue and logo retention from account-month records. The original briefing theme remains available at `/revenue.css`. |
| [watch2compete](upstream/watch2compete/supabase/functions/scrape-competitor/index.ts) | The structured and semantic parsers extract release headings and links. The build replaces Deno DOM with LinkeDOM. |
| [competeAI-public](upstream/competeAI-public/backend/detection/services/differ.py) | Section-level diff evidence, with the similarity threshold set to catch a one-digit change. |
| [changedetection.io](upstream/changedetection.io/changedetectionio/diff) | Produces text diffs with exact removed and added fragments. |
| [competitive-intelligence-agent-oss](upstream/competitive-intelligence-agent-oss/.warp/skills/answer_pricing/scripts/project_credits.py) | Warp's seat pricing function reconciles list MRR against observed MRR for each tier in the execution trace. |

## Checks

After setup, run the Python tests with the following command.

```powershell
.\.venv\Scripts\python.exe -m pytest tests analytics_tests -q
```

Run node scripts/check-ui.mjs with Chrome and the integrated server running. Browser scripts that upload data require a disposable instance on port 18766 with ANALYTICS_DATA_DIR set to a fresh directory whose name starts with ui-check-. Run check-onboarding.mjs before loading any guest data.

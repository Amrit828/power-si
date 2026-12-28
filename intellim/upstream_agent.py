"""Deterministic routing and evidence traces for the local founder API."""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import Field

from intellim import analyst
from intellim.saas import Schema, diagnose, events, metrics, profile
from intellim.sentiment import report
from intellim.unit_economics import Scenario, compare, rate_card


class Ask(Schema):
    question: str = Field(min_length=1, max_length=1000)
    mode: Literal["diagnose", "simulate", "stress", "sentiment"] | None = None
    use_llm: bool = True
    days: int = Field(default=7, ge=1, le=365)
    scenario: Scenario | None = None


def route(request):
    q = request.question.lower()
    if request.mode:
        return request.mode
    if re.search(r"sentiment|feedback|reviews|public opinion|reddit|hacker news", q):
        return "sentiment"
    if re.search(r"stress|ad spend|advertis|churn hits", q):
        return "stress"
    if re.search(r"what if|simulate|match|lock.in|discount", q):
        return "simulate"
    if re.search(r"mrr|conversion|trial|revenue|losing customers|cancellations", q):
        return "diagnose"
    raise ValueError(
        "Ask about MRR, trial conversion, discounts, or an ad spend stress test"
    )


def parse(q, mode, plan=None):
    opts = {}
    q = q.lower()
    if "double" in q and "spend" in q:
        opts["ad_multiplier"] = 2
    for i, match in enumerate(re.finditer(r"(\d+(?:\.\d+)?)\s*%", q), 1):
        left, right = q[: match.start()], q[match.end() :]
        if re.search(r"churn(?: hits| at| of| rises to)?\s*$", left) or re.match(
            r"\s*churn", right
        ):
            key = "churn"
        elif re.match(r"\s*(?:of |adopt|convert|switch)", right) and "annual" in q:
            key = "annual_share"
        elif re.search(r"annual(?: discount)?\s*$", left) or re.match(
            r"\s*(?:discount (?:on|for) )?annual", right
        ):
            key = "annual_discount"
        elif re.search(r"(?:match|cut|discount)\D{0,22}$", left) or re.match(
            r"\s*(?:cut|discount)", right
        ):
            key = "discount"
        elif plan and plan.get(f"pct{i}") in analyst.ROLES[:-1]:
            key = plan[f"pct{i}"]
        else:
            raise ValueError("Ambiguous percentage. Provide explicit scenario fields.")
        if key in opts or float(match[1]) > 100:
            raise ValueError("Ambiguous or out-of-range percentage")
        opts[key] = float(match[1]) / 100
    months = re.search(r"(\d+)[ -]months?", q)
    if months:
        opts["months"] = int(months[1])
    days = re.search(r"(\d+)[ -]days?", q)
    if days:
        if int(days[1]) % 30 or months:
            raise ValueError("Specify one forecast horizon in 30-day increments")
        opts["months"] = int(days[1]) // 30
    if mode == "stress" and not {"churn", "ad_multiplier"}.intersection(opts):
        raise ValueError("Provide a stress scenario with churn or an ad multiplier")
    return Scenario(**opts)


def run(manager, request):
    trace = []

    def log(tool, result):
        trace.append(
            {
                "tool": tool,
                "timestamp": datetime.now(UTC).isoformat(),
                "output": result,
            }
        )

    plan = (
        analyst.attempt(analyst.plan, request.question)
        if request.use_llm and not request.mode
        else None
    )
    if plan:
        log("local_llm_plan" if analyst.provider() == "local" else "gemini_plan", plan)
    try:
        rule = route(request)
    except ValueError:
        if not plan:
            raise
        rule = None
    mode = rule or plan["tool"]
    state = manager.state_manager
    log("route", {"mode": mode, "request": request.model_dump(mode="json")})
    if mode == "sentiment":
        sample = report(
            state, days=request.days if "days" in request.model_fields_set else 90
        )
        log("sentiment_by_source", sample)
        facts = {
            f"source_{i}": f"{g['company']} on {g['source']} has {g['current']['n']} mentions, including {g['current']['negative']} negative and {g['current']['positive']} positive."
            for i, g in enumerate(sample["groups"], 1)
        }
        facts["scope"] = (
            f"These are sampled public comments over {sample['days']} days. Their tone can reflect other subjects."
        )
        answer = {
            "as_of": sample["end"],
            "summary": " ".join(facts.values()),
            "sentiment": sample,
        }
        default = "reviews"
    elif mode == "diagnose":
        metric = (
            "conversion"
            if re.search(r"conversion|trial", request.question, re.IGNORECASE)
            else plan["metric"]
            if plan and not re.search(r"mrr|revenue", request.question, re.IGNORECASE)
            else "mrr"
        )
        answer = diagnose(state, metric, request.days, log)
        sample = report(state, end=answer["as_of"])
        log("sentiment_by_source", sample)
        facts = {
            "cohorts": answer["summary"],
            "billing": "Payment failure comparison — " + answer["billing"]["status"],
        }
        for i, g in enumerate(sample["groups"], 1):
            if g["delta"] is not None:
                facts[f"source_{i}"] = (
                    f"{g['company']} on {g['source']} had a mean tone change of {g['delta']:+.2f} across the two {sample['days']}-day samples. This does not establish a cause."
                )
        default = (
            "billing" if answer["billing"]["status"] == "increased" else "interviews"
        )
        for name in ["payment_signals", "monthly_retention"]:
            result = state.get_state("saas_" + name)
            if result:
                log(name, json.loads(result))
    else:
        scenario = request.scenario or parse(request.question, mode, plan)
        if (
            not request.scenario
            and "match" in request.question.lower()
            and "discount" not in scenario.model_fields_set
        ):
            end = manager.daily().index[-1].date()
            cuts = [
                e
                for e in events(state, str(end - timedelta(days=21)), str(end))
                if e["kind"] == "price_cut"
            ]
            if len(cuts) != 1:
                raise ValueError(
                    "Specify a discount percentage. No unique verified price cut in the 21-day window."
                )
            log("verified_price_cut", cuts[0])
            scenario.discount = abs(cuts[0]["evidence"]["delta_pct"]) / 100
        if mode == "stress" and scenario.churn is None and scenario.ad_multiplier == 1:
            raise ValueError("Set churn or ad_multiplier for a stress test")
        business = profile(state)
        log("business_context", business.model_dump())
        log("scenario", scenario.model_dump())
        forecast, daily = manager.project(scenario.months, log)
        end = str(daily.index[-1].date())
        rows = [r for r in metrics(state) if r["day"] == end]
        log("warp_tier_pricing", rate_card(business, rows))
        results = compare(business, scenario, forecast, daily)
        log("unit_economics", results)
        key = "stress" if mode == "stress" else "baseline"
        downside = results[key]["p10"]
        summary = (
            f"{key.title()} P10 MRR at day {scenario.months * 30} is "
            f"{business.currency} {downside['path'][-1]['net_mrr']:,.2f}. "
        )
        if downside["cash_exhausted_month"] is not None:
            summary += f"Cash runs out in period {downside['cash_exhausted_month']}."
        else:
            summary += "Cash remains positive through this horizon."
        answer = {
            "summary": summary,
            "as_of": end,
            "scenarios": results,
            "assumptions": scenario.model_dump(),
            "calibration": next(
                t["output"]["report"]
                for t in trace
                if t["tool"] == "calibrate_growth_quantiles"
            ),
        }
        facts = {
            name: f"{name.title()} has {business.currency} {values['p50']['revenue']:,.2f} in modeled P50 revenue."
            for name, values in results.items()
        }
        facts["downside"] = summary
        default = "cash" if mode == "stress" else "pilot"
    answer["brief"] = analyst.brief(
        request.question, facts, log, request.use_llm, default
    )
    return {"mode": mode, "answer": answer, "trace": trace}

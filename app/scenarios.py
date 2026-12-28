from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Count = Annotated[int, Field(ge=0)]
Cents = Annotated[int, Field(ge=0)]
Percent = Annotated[int, Field(ge=0, le=100)]
ScenarioName = Literal["hold_price", "match_rival", "annual_offer"]


class SimulationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    current_customers: Count
    at_risk_customers: Count
    monthly_price_cents: Cents
    rival_price_cents: Cents
    hold_retained: Count
    match_retained: Count
    annual_signups: Count
    annual_offer_monthly_retained: Count
    annual_discount_percent: Percent

    @model_validator(mode="after")
    def check_cohort_totals(self) -> Self:
        if self.at_risk_customers > self.current_customers:
            raise ValueError("At-risk customers cannot exceed current customers.")
        if self.hold_retained > self.at_risk_customers:
            raise ValueError("Hold retention cannot exceed at-risk customers.")
        if self.match_retained > self.at_risk_customers:
            raise ValueError("Match retention cannot exceed at-risk customers.")
        if self.annual_signups + self.annual_offer_monthly_retained > self.at_risk_customers:
            raise ValueError("Annual signups plus monthly retention cannot exceed at-risk customers.")
        return self


class ScenarioResult(BaseModel):
    scenario: ScenarioName
    ending_customers: Count
    lost_customers: Count
    ending_mrr_cents: Cents
    next_month_cash_cents: Cents
    mrr_delta_vs_hold_cents: int


class SimulationResult(BaseModel):
    currency: Literal["USD"] = "USD"
    calculation_version: Literal["one_month_v1"] = "one_month_v1"
    current_mrr_cents: Cents
    annual_invoice_per_signup_cents: Cents
    assumptions: SimulationInput
    scenarios: list[ScenarioResult]


def rounded_cents(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def simulate(data: SimulationInput) -> SimulationResult:
    unaffected = data.current_customers - data.at_risk_customers
    hold_customers = unaffected + data.hold_retained
    hold_mrr = hold_customers * data.monthly_price_cents
    match_customers = unaffected + data.match_retained
    match_mrr = unaffected * data.monthly_price_cents + data.match_retained * data.rival_price_cents

    annual_invoice = rounded_cents(
        Decimal(data.monthly_price_cents * 12 * (100 - data.annual_discount_percent)) / 100
    )
    annual_monthly_customers = unaffected + data.annual_offer_monthly_retained
    annual_customers = annual_monthly_customers + data.annual_signups
    annual_paid_cash = annual_invoice * data.annual_signups
    annual_monthly_cash = annual_monthly_customers * data.monthly_price_cents
    annual_mrr = annual_monthly_cash + rounded_cents(Decimal(annual_paid_cash) / 12)

    return SimulationResult(
        current_mrr_cents=data.current_customers * data.monthly_price_cents,
        annual_invoice_per_signup_cents=annual_invoice,
        assumptions=data,
        scenarios=[
            ScenarioResult(
                scenario="hold_price",
                ending_customers=hold_customers,
                lost_customers=data.current_customers - hold_customers,
                ending_mrr_cents=hold_mrr,
                next_month_cash_cents=hold_mrr,
                mrr_delta_vs_hold_cents=0,
            ),
            ScenarioResult(
                scenario="match_rival",
                ending_customers=match_customers,
                lost_customers=data.current_customers - match_customers,
                ending_mrr_cents=match_mrr,
                next_month_cash_cents=match_mrr,
                mrr_delta_vs_hold_cents=match_mrr - hold_mrr,
            ),
            ScenarioResult(
                scenario="annual_offer",
                ending_customers=annual_customers,
                lost_customers=data.current_customers - annual_customers,
                ending_mrr_cents=annual_mrr,
                next_month_cash_cents=annual_monthly_cash + annual_paid_cash,
                mrr_delta_vs_hold_cents=annual_mrr - hold_mrr,
            ),
        ],
    )

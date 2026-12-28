"""Reproducible offline stress fixture, not a customer accuracy claim."""

import json

import numpy as np
import pandas as pd

from intellim.calibration import backtest
from intellim.feature_builder import FeatureBuilder


def fixture():
    rng = np.random.default_rng(37)
    noise = rng.normal(0.0006, 0.005, 1200)
    series = 200000 * np.exp(noise.cumsum())
    dates = pd.date_range("2022-01-01", periods=len(series))
    return FeatureBuilder.saas_daily(
        [
            {"day": str(day.date()), "tier": "Demo", "mrr": float(v)}
            for day, v in zip(dates, series)
        ],
        ["Demo"],
    )


if __name__ == "__main__":
    results = backtest(fixture(), range(30, 361, 30))
    assert all(
        r["status"] in ("calibrated", "rejected")
        and r["last_calibration_target"] <= r["first_validation_origin"]
        for r in results.values()
    )
    print(
        json.dumps(
            {
                "source": "Synthetic log-growth fixture, seed 37, 1200 days",
                "horizons": results,
            },
            indent=2,
        )
    )

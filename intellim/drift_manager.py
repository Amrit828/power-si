import numpy as np
import pandas as pd


class DriftManager:
    @staticmethod
    def saas_drift(daily, predictions, shocks):
        errors = []
        for row in predictions:
            day = pd.Timestamp(row["day"])
            if day in daily.index and pd.notna(daily.loc[day, "mrr"]):
                errors.append(float(daily.loc[day, "mrr"]) - row["p50"])
        values = daily.week_change.dropna().values
        psi = None
        if len(values) >= 60:
            ref, now = values[:-14], values[-14:]
            bins = np.r_[-np.inf, np.unique(np.quantile(ref, [0.1, 0.5, 0.9])), np.inf]

            def proportions(sample):
                counts = np.histogram(sample, bins)[0] + 0.5
                return counts / counts.sum()

            a, b = proportions(ref), proportions(now)
            psi = float(np.sum((a - b) * np.log(a / b)))
        return dict(
            mae=float(np.mean(np.abs(errors))) if errors else None,
            rmse=float(np.sqrt(np.mean(np.square(errors)))) if errors else None,
            comparisons=len(errors),
            psi=psi,
            shock_ids=[r["id"] for r in shocks],
            suppress_retrain=bool(shocks),
        )

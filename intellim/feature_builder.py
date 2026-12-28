import pandas as pd


class FeatureBuilder:
    @staticmethod
    def saas_daily(rows, tiers):
        if not rows:
            raise ValueError("No financial history loaded")
        raw = pd.DataFrame(rows)
        raw["day"] = pd.to_datetime(raw.day)
        fields = ["mrr", "seats", "usage", "failures", "cancellations", "active"]
        daily = (
            raw.reindex(columns=["day", *fields])
            .groupby("day")
            .sum(min_count=len(tiers))
        )
        daily = daily.dropna(subset=["mrr"])
        if daily.empty:
            raise ValueError("No complete MRR snapshots")
        # Reindex before shifting. A missing day is never zero or an extra time step.
        daily = daily.asfreq("D")
        daily["week_change"] = daily.mrr.diff(7)
        daily["month_change"] = daily.mrr.diff(30)
        daily["usage_change"] = daily.usage.diff(7)
        daily["weekday"] = daily.index.dayofweek
        return daily

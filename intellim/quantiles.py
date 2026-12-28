"""IntelliM's SaaS target is separate from its legacy demand-index model."""

import hashlib
import io
import json
from datetime import timedelta
from zipfile import ZipFile, ZipInfo

import numpy as np
import pandas as pd
import xgboost as xgb

from intellim.calibration import LEVELS, backtest, fit
from intellim.drift_manager import DriftManager
from intellim.feature_builder import FeatureBuilder
from intellim.saas import events, metrics, profile


class QuantileForecast:
    def __init__(self, state):
        self.state_manager = state
        self.feature_builder = FeatureBuilder()

    def daily(self):
        return self.feature_builder.saas_daily(
            metrics(self.state_manager), profile(self.state_manager).tiers
        )

    def drift(self, daily):
        end = daily.index[-1].date()
        shocks = [
            r
            for r in events(self.state_manager, str(end - timedelta(days=1)), str(end))
            if r["kind"] in ("outage", "promo", "billing_incident")
        ]
        with self.state_manager._conn() as db:
            forecasts = db.execute(
                "SELECT * FROM saas_predictions ORDER BY day DESC"
            ).fetchall()
        report = DriftManager.saas_drift(daily, forecasts, shocks)
        self.state_manager.set_state(
            "saas_drift", json.dumps(dict(as_of=str(end), **report))
        )
        return report

    def train(self, daily):
        models, meta = fit(daily)
        meta["calibration"] = backtest(daily, meta["horizons"])
        buf = io.BytesIO()
        with ZipFile(buf, "w") as archive:
            for key, model in models.items():
                archive.writestr(ZipInfo(key), model.save_raw(raw_format="ubj"))
        version = hashlib.sha256(
            buf.getvalue() + json.dumps(meta).encode()
        ).hexdigest()[:16]
        state = self.state_manager
        with state._conn() as db:
            db.execute(
                "INSERT OR IGNORE INTO saas_models VALUES(?,?,?,?)",
                (version, meta["trained_to"], json.dumps(meta), buf.getvalue()),
            )
        previous = state.get_state("saas_active")
        if previous and previous != version:
            state.set_state("saas_previous", previous)
        state.set_state("saas_active", version)
        return version

    def project(self, months, trace, retrain=False):
        state = self.state_manager
        daily = self.daily()
        last = daily.index[-1]
        active = state.get_state("saas_active")
        report = self.drift(daily)
        trace("shock_and_drift_check", report)
        if not active or retrain:
            if report["suppress_retrain"]:
                raise ValueError(
                    "Training paused for recorded shock. Use an existing model or wait for recovery."
                )
            active = self.train(daily)
        with state._conn() as db:
            row = db.execute(
                "SELECT * FROM saas_models WHERE version=?", (active,)
            ).fetchone()
        meta = json.loads(row["metadata"])
        steps = list(range(30, months * 30 + 1, 30))
        if not set(steps).issubset(meta["horizons"]):
            raise ValueError(
                f"Available horizons {meta['horizons']} days. Add history and retrain for longer horizons."
            )
        if daily.mrr.iloc[-1] <= 0:
            raise ValueError("Relative growth forecasts need nonzero current MRR")
        x = pd.concat([daily.tail(1).assign(horizon=h) for h in steps])
        if list(x.columns) != meta["features"] or meta["trained_to"] > str(last.date()):
            raise ValueError("Incompatible model or forecast origin")
        outputs = []
        with ZipFile(io.BytesIO(row["artifacts"])) as archive:
            for key in LEVELS:
                model = xgb.Booster(params={"nthread": 1})
                model.load_model(bytearray(archive.read(key)))
                outputs.append(model.inplace_predict(x))
        calibration = meta.get("calibration", {})
        offsets = np.array(
            [calibration.get(str(h), {}).get("offsets", [0, 0, 0]) for h in steps]
        )
        raw = np.maximum(-1, np.sort(np.asarray(outputs, dtype=float).T, axis=1))
        values = np.maximum(0, 1 + np.sort(raw + offsets, axis=1)) * daily.mrr.iloc[-1]
        trace(
            "calibrate_growth_quantiles",
            {
                "raw_growth": raw.tolist(),
                "horizons": steps,
                "corrections": offsets.tolist(),
                "report": calibration,
            },
        )
        baseline = []
        with state._conn() as db:
            for h, pred in zip(steps, values):
                day = str((last + timedelta(days=h)).date())
                point = dict(
                    day=day, **dict(zip(LEVELS, [round(float(p), 2) for p in pred]))
                )
                baseline.append(point)
                if h == 30:
                    db.execute(
                        "INSERT OR IGNORE INTO saas_predictions VALUES(?,?,?,?,?)",
                        (day, active, point["p10"], point["p50"], point["p90"]),
                    )
        trace(
            "xgboost_quantiles",
            {
                "version": active,
                "model": meta,
                "origin": str(last.date()),
                "baseline": baseline,
            },
        )
        return baseline, daily

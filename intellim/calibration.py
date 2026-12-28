"""Rolling-origin quantile calibration. All returns are relative to observed MRR."""

from datetime import timedelta

import numpy as np
import pandas as pd
import xgboost as xgb

LEVELS = {"p10": 0.1, "p50": 0.5, "p90": 0.9}
MIN_CAL = 30
HOLDOUT = 30


def fit(daily):
    features, labels, horizons = [], [], []
    for h in range(30, 361, 30):
        target = daily.mrr.shift(-h) / daily.mrr.where(daily.mrr > 0) - 1
        mask = target.notna() & daily.month_change.notna()
        if mask.sum() >= 30:
            features.append(daily.loc[mask].assign(horizon=h))
            labels.append(target[mask])
            horizons.append(h)
    if not horizons:
        raise ValueError(
            "A 30-day forecast needs at least 90 complete daily MRR snapshots"
        )
    x, y = pd.concat(features), pd.concat(labels)
    models = {}
    for key, alpha in LEVELS.items():
        model = xgb.XGBRegressor(
            objective="reg:quantileerror",
            quantile_alpha=alpha,
            tree_method="hist",
            max_depth=3,
            n_estimators=65,
            learning_rate=0.07,
            n_jobs=1,
            random_state=17,
        )
        model.fit(x, y)
        models[key] = model.get_booster()
    return models, {
        "horizons": horizons,
        "examples": len(x),
        "features": list(x.columns),
        "xgboost": xgb.__version__,
        "trained_to": str(daily.index[-1].date()),
    }


def score(truth, predictions, base):
    diff = truth[:, None] - predictions
    q = np.array(list(LEVELS.values()))
    loss = np.maximum(q * diff, (q - 1) * diff)
    return {
        "coverage": round(float(np.mean((diff[:, 0] >= 0) & (diff[:, 2] <= 0))), 4),
        "median_mae": round(float(np.mean(np.abs(diff[:, 1]) * base)), 2),
        "mean_width": round(
            float(np.mean((predictions[:, 2] - predictions[:, 0]) * base)), 2
        ),
        "pinball": round(float(loss.mean()), 7),
    }


def evaluate(rows):
    """Rows are (origin date, target date, starting MRR, realized growth, raw quantiles)."""
    result = {
        "status": "insufficient_history",
        "origins": len(rows),
        "offsets": [0.0, 0.0, 0.0],
    }
    if len(rows) < MIN_CAL + HOLDOUT:
        return result
    hold = rows[-HOLDOUT:]
    # Purge overlapping labels. No calibration target may follow the first validation origin.
    cal = [r for r in rows[:-HOLDOUT] if r[1] <= hold[0][0]][-180:]
    if len(cal) < MIN_CAL:
        return result
    errors = np.array([r[3] - r[4] for r in cal])
    offsets = np.array(
        [np.quantile(errors[:, i], q) for i, q in enumerate(LEVELS.values())]
    )
    truth = np.asarray([r[3] for r in hold])
    raw = np.stack([r[4] for r in hold])
    adjusted = np.maximum(-1, np.sort(raw + offsets, axis=1))
    base = np.asarray([r[2] for r in hold])
    unadjusted = score(truth, raw, base)
    candidate = score(truth, adjusted, base)
    accepted = (
        candidate["pinball"] <= unadjusted["pinball"]
        and candidate["coverage"] >= 0.6
        and abs(candidate["coverage"] - 0.8) <= abs(unadjusted["coverage"] - 0.8) + 0.05
    )
    return {
        "status": "calibrated" if accepted else "rejected",
        "origins": len(rows),
        "calibration_n": len(cal),
        "validation_n": len(hold),
        "last_calibration_target": str(cal[-1][1].date()),
        "first_validation_origin": str(hold[0][0].date()),
        "last_validation_target": str(hold[-1][1].date()),
        "candidate_offsets": offsets.tolist(),
        "offsets": offsets.tolist() if accepted else [0.0, 0.0, 0.0],
        "raw": unadjusted,
        "adjusted": candidate,
    }


def backtest(daily, horizons):
    records = {h: [] for h in horizons}
    # Refit every 60 days, scoring unseen daily origins within the next block.
    # Include enough older origins for the 360-day embargo.
    for i in range(max(89, len(daily) - 960), len(daily) - 30, 60):
        try:
            models, meta = fit(daily.iloc[: i + 1])
        except ValueError:
            continue
        frames = []
        for h in meta["horizons"]:
            if h not in records:
                continue
            block = daily.iloc[i : min(i + 60, len(daily) - h)]
            if block.empty:
                continue
            valid = (
                (block.mrr > 0)
                & block.month_change.notna()
                & daily.mrr.shift(-h).loc[block.index].notna()
            )
            if valid.any():
                frames.append(block.loc[valid].assign(horizon=h))
        if not frames:
            continue
        x = pd.concat(frames)
        forecasts = np.maximum(
            -1,
            np.sort(
                np.stack(
                    [m.inplace_predict(x) for m in models.values()], axis=1
                ).astype(float),
                axis=1,
            ),
        )
        for origin, base, h, pred in zip(x.index, x.mrr, x.horizon, forecasts):
            target = origin + timedelta(days=int(h))
            records[h].append(
                (origin, target, base, daily.at[target, "mrr"] / base - 1, pred)
            )
    return {str(h): evaluate(rows) for h, rows in records.items()}

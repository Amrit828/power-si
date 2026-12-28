"""Walk-forward backtested SaaS MRR forecasting (Holt damped, OLS, optional XGBoost)."""
from __future__ import annotations

import importlib.util
import math
from typing import Any


def missing_month(rows: list[dict]) -> str | None:
    """Forecast only equally spaced observations, including year boundaries."""
    for previous, current in zip(rows, rows[1:]):
        year, month = map(int, previous["month"].split("-"))
        expected = f"{year + month // 12:04d}-{month % 12 + 1:02d}"
        if current["month"] != expected:
            return expected
    return None


def _ols_predict(ys: list[float], horizon: int) -> tuple[list[float], list[float]]:
    n = len(ys)
    mean_x = (n - 1) / 2
    mean_y = sum(ys) / n
    denom = sum((i - mean_x) ** 2 for i in range(n))
    slope = sum((i - mean_x) * (ys[i] - mean_y) for i in range(n)) / denom if denom else 0.0
    intercept = mean_y - slope * mean_x
    fitted = [intercept + slope * i for i in range(n)]
    preds = [max(0.0, intercept + slope * (n - 1 + h)) for h in range(1, horizon + 1)]
    return fitted, preds


def _holt_damped_predict(ys: list[float], horizon: int,
                         alpha: float = 0.55, beta: float = 0.25, phi: float = 0.85) -> tuple[list[float], list[float]]:
    """Holt's damped linear trend exponential smoothing."""
    if len(ys) < 2:
        val = ys[0] if ys else 0.0
        return list(ys), [val] * horizon
    level = float(ys[0])
    trend = float(ys[1] - ys[0])
    fitted = [level]
    for actual in ys[1:]:
        forecast = level + phi * trend
        fitted.append(forecast)
        new_level = alpha * actual + (1 - alpha) * (level + phi * trend)
        new_trend = beta * (new_level - level) + (1 - beta) * phi * trend
        level, trend = new_level, new_trend
    preds = []
    damped_sum = 0.0
    for h in range(1, horizon + 1):
        damped_sum += phi ** h
        preds.append(max(0.0, level + damped_sum * trend))
    return fitted, preds


def _tune_holt(ys: list[float]) -> tuple[float, float, float]:
    """Select damped Holt parameters minimizing 1-step rolling-origin MAE."""
    if len(ys) < 5:
        return (0.55, 0.25, 0.85)
    best_params = (0.55, 0.25, 0.85)
    best_mae = float("inf")
    start = max(3, len(ys) // 2)
    for alpha in (0.35, 0.55, 0.75):
        for beta in (0.15, 0.3):
            for phi in (0.8, 0.92):
                # Holt's fitted values are one-step predictions before each update.
                fitted, _ = _holt_damped_predict(ys, 0, alpha, beta, phi)
                errs = [abs(ys[idx] - max(0, fitted[idx])) for idx in range(start, len(ys))]
                mae = sum(errs) / len(errs)
                if mae < best_mae:
                    best_mae = mae
                    best_params = (alpha, beta, phi)
    return best_params


def _backtest_mae(ys: list[float], predict_fn) -> tuple[float | None, list[float]]:
    if len(ys) < 5:
        return None, []
    # All candidates, including XGBoost, must be judged on the same months.
    start = max(3, len(ys) - 4)
    residuals = []
    for idx in range(start, len(ys)):
        _, fc = predict_fn(ys[:idx], 1)
        residuals.append(ys[idx] - fc[0])
    mae = sum(abs(r) for r in residuals) / len(residuals)
    return mae, residuals


def _try_xgboost_quantile(rows: list[dict], review_periods: list[dict] | None,
                          horizon: int) -> dict[str, Any] | None:
    """Optional XGBoost quantile regressor when >= 24 monthly observations & package exist."""
    if len(rows) < 24 or not importlib.util.find_spec("xgboost"):
        return None
    try:
        import xgboost as xgb
    except Exception:
        return None

    ys = [float(r["mrr_cents"]) for r in rows]
    neg_by_month = {p["month"]: float(p["negative_percent"]) for p in (review_periods or [])}
    months = [r["month"] for r in rows]

    def features(idx: int) -> list[float]:
        m_num = int(months[idx].split("-")[1])
        lag1 = ys[idx - 1]
        lag2 = ys[idx - 2] if idx >= 2 else lag1
        lag3 = ys[idx - 3] if idx >= 3 else lag2
        lag6 = ys[idx - 6] if idx >= 6 else lag3
        lag12 = ys[idx - 12] if idx >= 12 else ys[0]
        roll3 = sum(ys[max(0, idx - 3):idx]) / min(3, idx)
        neg_lag1 = neg_by_month.get(months[idx - 1], 0.0)
        return [lag1, lag2, lag3, lag6, lag12, roll3,
                math.sin(2 * math.pi * m_num / 12), math.cos(2 * math.pi * m_num / 12), neg_lag1]

    start_train = 12
    X = [features(i) for i in range(start_train, len(ys))]
    y = [ys[i] for i in range(start_train, len(ys))]
    if len(X) < 10:
        return None

    # Walk-forward MAE on final 4 points.
    errs = []
    for split in range(max(6, len(X) - 4), len(X)):
        model = xgb.XGBRegressor(objective="reg:quantileerror", quantile_alpha=0.5,
                                 n_estimators=50, max_depth=3, learning_rate=0.08, verbosity=0)
        model.fit(X[:split], y[:split])
        errs.append(abs(y[split] - float(model.predict([X[split]])[0])))
    mae = sum(errs) / len(errs)

    models = {}
    for q in (0.1, 0.5, 0.9):
        m = xgb.XGBRegressor(objective="reg:quantileerror", quantile_alpha=q,
                             n_estimators=50, max_depth=3, learning_rate=0.08, verbosity=0)
        m.fit(X, y)
        models[q] = m

    # Recursive multi-step forecast.
    hist_y = list(ys)
    hist_months = list(months)
    last_neg = neg_by_month.get(months[-1], 0.0)
    preds = {0.1: [], 0.5: [], 0.9: []}
    for _ in range(horizon):
        yr, mo = map(int, hist_months[-1].split("-"))
        ny, nm = yr + (mo // 12), (mo % 12) + 1
        hist_months.append(f"{ny:04d}-{nm:02d}")
        idx = len(hist_y)
        lag1 = hist_y[-1]
        lag2 = hist_y[-2] if idx >= 2 else lag1
        lag3 = hist_y[-3] if idx >= 3 else lag2
        lag6 = hist_y[-6] if idx >= 6 else lag3
        lag12 = hist_y[-12] if idx >= 12 else hist_y[0]
        roll3 = sum(hist_y[-3:]) / min(3, idx)
        feat = [[lag1, lag2, lag3, lag6, lag12, roll3,
                 math.sin(2 * math.pi * nm / 12), math.cos(2 * math.pi * nm / 12), last_neg]]
        vals = sorted(max(0.0, float(models[q].predict(feat)[0])) for q in (0.1, 0.5, 0.9))
        for q, v in zip((0.1, 0.5, 0.9), vals):
            preds[q].append(v)
        hist_y.append(vals[1])

    return {"mae": mae, "preds": preds}


def forecast_mrr(rows: list[dict], *, review_periods: list[dict] | None = None,
                 horizon: int = 3) -> dict | None:
    """Compare Holt damped trend, OLS linear trend, and optional XGBoost quantile model."""
    n = len(rows)
    if n < 3 or horizon < 1 or missing_month(rows):
        return None
    horizon = min(horizon, 12)
    ys = [float(r["mrr_cents"]) for r in rows]

    # Candidate 1: OLS Linear Trend.
    ols_mae, ols_res = _backtest_mae(ys, _ols_predict)
    ols_fit, ols_preds = _ols_predict(ys, horizon)

    # Candidate 2: Holt's Damped Linear Trend.
    def holt_fn(data, h):
        return _holt_damped_predict(data, h, *_tune_holt(data))

    holt_mae, holt_res = _backtest_mae(ys, holt_fn)
    alpha, beta, phi = _tune_holt(ys)
    holt_fit, holt_preds = _holt_damped_predict(ys, horizon, alpha, beta, phi)

    models_eval: dict[str, dict[str, Any]] = {
        "linear_ols": {
            "mae_cents": round(ols_mae) if ols_mae is not None else None,
            "preds": ols_preds,
            "residuals": ols_res or [ys[i] - ols_fit[i] for i in range(n)],
        },
        "holt_damped": {
            "mae_cents": round(holt_mae) if holt_mae is not None else None,
            "preds": holt_preds,
            "residuals": holt_res or [ys[i] - holt_fit[i] for i in range(n)],
            "params": {"alpha": alpha, "beta": beta, "phi": phi},
        },
    }

    # Candidate 3: Optional XGBoost Quantile Regressor.
    xgb_result = _try_xgboost_quantile(rows, review_periods, horizon)
    xgb_status = (
        "active" if xgb_result
        else "needs_24_months" if n < 24
        else "install_xgboost"
    )
    if xgb_result:
        models_eval["xgboost_quantile"] = {
            "mae_cents": round(xgb_result["mae"]),
            "quantile_preds": xgb_result["preds"],
        }

    # Select winning model by lowest walk-forward MAE (fallback to holt_damped when n < 5).
    scored = [(k, v["mae_cents"]) for k, v in models_eval.items() if v["mae_cents"] is not None]
    if scored:
        winner = min(scored, key=lambda pair: pair[1])[0]
    else:
        winner = "holt_damped"

    last_year, last_month = map(int, rows[-1]["month"].split("-"))
    points = []
    if winner == "xgboost_quantile":
        qp = models_eval["xgboost_quantile"]["quantile_preds"]
        for step in range(horizon):
            idx = last_month + step
            year, month = last_year + idx // 12, idx % 12 + 1
            points.append({
                "month": f"{year:04d}-{month:02d}",
                "p10_cents": round(qp[0.1][step]),
                "p50_cents": round(qp[0.5][step]),
                "p90_cents": round(qp[0.9][step]),
            })
        sigma = None
    else:
        chosen = models_eval[winner]
        res = chosen["residuals"]
        sigma = math.sqrt(sum(r * r for r in res) / max(1, len(res) - 1)) if len(res) > 1 else 0.0
        for step, mid in enumerate(chosen["preds"], 1):
            idx = last_month + step - 1
            year, month = last_year + idx // 12, idx % 12 + 1
            spread = round(1.2816 * sigma * math.sqrt(1 + step / max(1, n)))
            points.append({
                "month": f"{year:04d}-{month:02d}",
                "p10_cents": max(0, round(mid - spread)),
                "p50_cents": max(0, round(mid)),
                "p90_cents": max(0, round(mid + spread)),
            })

    slope_est = round((points[-1]["p50_cents"] - rows[-1]["mrr_cents"]) / horizon)
    return {
        "method": winner,
        "backtest_months": len(ols_res),
        "backtest_mae_cents": {k: v["mae_cents"] for k, v in models_eval.items()},
        "monthly_slope_cents": slope_est,
        "residual_std_cents": round(sigma) if sigma is not None else None,
        "xgb_ready": n >= 24,
        "xgb_status": xgb_status,
        "points": points,
    }

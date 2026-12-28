import json
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from intellim import analyst, calibration, sentiment
from intellim.examples import Replay, replay
from intellim.state_manager import StateManager
from intellim.upstream_agent import Ask, run


def test_ravi_replay_and_isolation(tmp_path):
    live = StateManager(tmp_path / "runtime.db")
    a = replay(live.db_path, Replay())["answer"]
    assert a == replay(live.db_path, Replay())["answer"]
    assert a["stats"]["decline_pct"] == 20
    assert a["diagnosis"]["billing"]["status"] == "nearly stable"
    assert a["strategies"]["match"] == {"revenue": 56000, "change": -24000}
    assert a["strategies"]["targeted"] == {"revenue": 88500, "change": 8500}
    changed = replay(live.db_path, Replay(returning=4, offer=800))["answer"]
    assert changed["strategies"]["targeted"]["revenue"] == 83200
    with live._conn() as db:
        for table in ("saas_metrics", "saas_events", "radar_pages", "saas_models"):
            assert db.execute(f"select count(*) from {table}").fetchone()[0] == 0
    with pytest.raises(ValueError):
        Replay(returning=21)


def test_flowpilot(tmp_path):
    r = replay(tmp_path / "runtime.db", Replay(case="flowpilot"))
    a = r["answer"]
    assert a["stats"] == {
        "decline_pct": 11,
        "loss": 110000,
        "cohort_decline_pct": 16.8,
        "loss_share_pct": 84,
        "lag_days": 18,
    }
    assert a["diagnosis"]["billing"]["change_pp"] == 0.1
    assert a["diagnosis"]["billing"]["additional_loss"] == 1000
    assert a["diagnosis"]["candidate"]["event_type"] == "price_cut"
    assert a["event"]["day"] == "2026-12-10"
    assert a["event"]["evidence"]["delta_pct"] == -20
    result = a["strategies"]
    assert [r["revenue"] for r in result.values()] == [10026932, 9870307, 10114853]
    assert [r["gross_profit"] for r in result.values()] == [8222084, 8093652, 8294179]
    assert result["annual"]["change"] == 87920
    assert result["annual"]["at_risk_gain_pct"] == 5.03
    assert result["annual"]["upfront_billings"] == 612000
    assert result["annual"]["gain_pct"] == 0.88


def test_sentiment_windows_and_dedupe(tmp_path):
    state = StateManager(tmp_path / "runtime.db")
    end = date(2026, 12, 28)
    reviews = [
        sentiment.Review(
            id=str(i),
            day=end - timedelta(days=i),
            text="Terrible service!" if i < 5 else "Excellent, fantastic!",
            url="https://example.com/r",
        )
        for i in range(10)
    ]
    for _ in range(2):
        sentiment.save(state, "Acme", "survey", reviews)
    (group,) = sentiment.report(state, end, 5)["groups"]
    assert group["current"]["negative"] == 5
    assert group["prior"]["positive"] == 5
    assert group["alert"]
    assert sentiment.report(state, end, 4)["groups"][0]["delta"] is None
    assert not sentiment.report(state, end - timedelta(days=20))["groups"]


def test_grounded_llm_and_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("INTELLIM_LLM", "local")
    manager = SimpleNamespace(state_manager=StateManager(tmp_path / "runtime.db"))
    monkeypatch.setattr(analyst, "configured", lambda: True)

    def local(path, payload):
        keys = json.loads(payload)["schema"]["properties"]
        if "tool" in keys:
            return {"tool": "sentiment", "metric": "mrr"}
        return {"lead": "scope", "support": "scope", "next": "reviews"}

    monkeypatch.setattr(analyst, "_generate", local)
    result = run(manager, Ask(question="How do people feel about this?"))
    assert (
        result["mode"] == "sentiment"
        and result["answer"]["brief"]["engine"] == "local LLM"
    )
    monkeypatch.setattr(
        analyst, "_generate", lambda *args: {"tool": "delete", "bogus": "invented"}
    )
    result = run(manager, Ask(question="Sentiment?"))
    assert result["answer"]["brief"]["engine"] == "rules"
    assert "invented" not in json.dumps(result)


def test_calibration_embargo_and_sparse_history():
    rows = []
    for i in range(150):
        origin = pd.Timestamp("2020-01-01") + timedelta(days=i)
        rows.append(
            (
                origin,
                origin + timedelta(days=30),
                100.0,
                0.05,
                np.array([-0.1, 0, 0.1]),
            )
        )
    r = calibration.evaluate(rows)
    assert r["last_calibration_target"] <= r["first_validation_origin"]
    assert r["offsets"] == pytest.approx([0.15, 0.05, -0.05])
    assert r["adjusted"]["median_mae"] == pytest.approx(0)
    assert calibration.evaluate(rows[:65])["status"] == "insufficient_history"
    # Holdout outcomes may reject a correction but cannot alter fitted residuals.
    rows[-30:] = [(a, b, c, 0.001, e) for a, b, c, d, e in rows[-30:]]
    bad = calibration.evaluate(rows)
    assert bad["candidate_offsets"] == r["candidate_offsets"]
    assert bad["status"] == "rejected" and bad["offsets"] == [0.0, 0.0, 0.0]

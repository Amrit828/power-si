"""Small, explicit interfaces to the pinned upstream projects."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
UP = ROOT / "upstream"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


diff = load("radar_diff", UP / "changedetection.io/changedetectionio/diff/__init__.py")
structural = load(
    "compete_diff", UP / "competeAI-public/backend/detection/services/differ.py"
)
pricing = load(
    "warp_pricing",
    UP
    / "competitive-intelligence-agent-oss/.warp/skills/answer_pricing/scripts/project_credits.py",
)
retention = load("b2b_metrics", UP / "b2b-saas-revenue-quality-churn-os/src/metrics.py")


def bridge(action, **params):
    # Only an explicit operator CLI pull can access the billing credential.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP"}
    }
    if action == "pull":
        env["STRIPE_SECRET_KEY"] = os.environ["STRIPE_SECRET_KEY"]
    result = subprocess.run(
        ["node", str(ROOT / "scripts/bridge.cjs")],
        cwd=ROOT,
        input=json.dumps(dict(action=action, **params)).encode(),
        capture_output=True,
        env=env,
        timeout=180 if action == "pull" else 20,
    )
    if result.returncode or (
        action == "pull" and b"Failed to normalize" in result.stderr
    ):
        raise ValueError(
            "Connector failed or returned incomplete data. Check the build and input."
        )
    return json.loads(result.stdout)


def payment_signals(accounts, payments, as_of):
    churn = load("payment_features", ROOT / ".bridge/churnguard.py")
    data = pd.DataFrame(payments).sort_values("payment_date")
    if (data.payment_date > as_of.isoformat()).any():
        raise ValueError("Payment after observation date")
    frame = churn.engineer_payment_features(pd.DataFrame(accounts), data, as_of)
    return json.loads(frame.to_json(orient="records"))


def monthly_retention(rows):
    frame = pd.DataFrame(rows)
    flags = ["active_flag", "churn_flag"]
    out = retention.build_monthly_retention(
        frame.drop(columns=flags), frame[["customer_id", "month", *flags]]
    )
    return json.loads(out.to_json(orient="records"))

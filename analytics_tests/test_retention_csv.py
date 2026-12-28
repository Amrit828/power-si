import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from intellim import retention_csv
from intellim.saas_api import router
from intellim.state_manager import StateManager

URL = "/api/analysis/retention"
IMPORT = URL + "/import"
CUSTOMERS = b"\xef\xbb\xbfMonth,Active Customers\n2026-04,84\n2026-02,89\n2026-03,100\n"
REVIEWS = b'date,rating,review\n2026-03-31,1,Support took days.\n2026-04-30,2,"Too expensive,\n especially now."\n2026-05-01,2,Slow and broken.\n'


@pytest.fixture
def client(tmp_path):
    state = StateManager(tmp_path / "test.db")
    app = FastAPI()
    app.include_router(router(state))
    with TestClient(app) as c:
        yield c


def test_preview_dates_and_saved_files(client):
    files = {
        "customers": ("counts.csv", CUSTOMERS),
        "reviews": ("reviews.csv", REVIEWS),
    }
    result = client.post(IMPORT + "?preview=true", files=files).json()
    assert result["matched"] == 1 and result["reviews"] == 3
    assert not client.post(URL, json={}).json()["counts"]
    assert client.post(URL, json={"before": 10, "after": 8}).status_code == 422
    assert client.post(IMPORT, files=files).is_success
    saved = client.post(URL, json={}).json()
    assert saved["topic"] == "pricing" and "16.0%" in saved["customer_text"]
    assert saved["counts"]["start"] == "2026-03-31"
    assert saved["reviews"][0]["text"] == "Too expensive,\n especially now."
    early = client.post(URL, json={"end": "2026-03-31"}).json()
    assert early["topic"] == "support" and "rose" in early["customer_text"]
    assert client.post(URL, json={"end": "2026-02-28"}).status_code == 422
    example = client.post(URL, json={"source": "sample"}).json()
    assert example["sample"] and example["counts"]["after"] == 176
    assert client.post(URL, json={}).json()["history"] == saved["history"]


def test_bad_review_does_not_overwrite_history_or_company(client):
    assert client.post(IMPORT, files={"customers": ("a.csv", CUSTOMERS)}).is_success
    wrong = client.post(
        IMPORT,
        files={
            "customers": ("b.csv", b"date,customers\n2025-01,1\n2025-02,2"),
            "reviews": ("r.csv", b"text,stars\nBad,9"),
        },
        data={"product": json.dumps({"company": "Other"})},
    )
    assert wrong.status_code == 422 and "line 2" in wrong.json()["detail"]
    saved = client.post(URL, json={}).json()
    assert (
        not saved["product"] and saved["counts"]["after"] == 84 and not saved["reviews"]
    )
    assert client.post(
        IMPORT, files={"reviews": ("r.csv", b"text\nToo expensive.")}
    ).is_success
    assert client.post(URL, json={}).json()["topic"] == "pricing"
    assert client.post(IMPORT, files={"customers": ("a.csv", CUSTOMERS)}).is_success
    assert not client.post(URL, json={}).json()["reviews"]


def test_account_snapshot_drops_ids():
    history = retention_csv.customers(
        b"day,customer_id,mrr\n2026-02,private1,12\n2026-01,private2,24\n2026-02,private2,0\n2026-01,private3,19\n"
    )
    change = retention_csv.comparison(history)
    assert "private" not in json.dumps(history)
    assert change["lost"] == 2 and change["joined"] == 1
    assert change["before"] == 2 and change["after"] == 1


def test_tier_counts_and_zero():
    history = retention_csv.customers(
        b"day,tier,active\n2026-01,Basic,0\n2026-01,Pro,0\n2026-02,Basic,11\n2026-02,Pro,9"
    )
    assert history == [
        {"day": "2026-01-31", "active": 0},
        {"day": "2026-02-28", "active": 20},
    ]


@pytest.mark.parametrize(
    "raw",
    [
        b"month,mrr_usd\n2025-01,10\n2025-02,12",
        b"day,customers\n2026-01,5\n2026-01,4",
        b"day,customers\n2026-01,5\n2026-02,-1",
        b"day,customers\n2026-01,5",
        b"day,customers\n2026-01,5\n2026-02-31,9",
        b"day,customer_id\n2026-01,x\n2026-01,x\n2026-02,x",
        b"day,active,tier\n2026-01,8,Pro\n2026-02,9,Basic",
        b"day,customer_id,status\n2026-01,x,invalid\n2026-02,x,paid",
    ],
)
def test_invalid_counts(raw):
    with pytest.raises(ValueError):
        retention_csv.customers(raw)

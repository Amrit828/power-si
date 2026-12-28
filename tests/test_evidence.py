import httpx
from fastapi.testclient import TestClient

from app import accounts
from app.gemini import GeminiInterpreter, get_interpreter
from app.main import app


def test_imports_and_analysis_survive_rate_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "evidence.sqlite3")
    credentials = {"email": "import@example.org", "password": "test-only-passphrase",
                   "company": "Power SI", "product": "Reporting", "audience": "Agencies", "monthly_cents": 5000}
    revenue = {"name": "mrr.csv", "csv": "month,mrr_usd\n2026-11,5000\n2026-12,4500\n"}
    reviews = {"name": "review feed", "url": "https://example.org/reviews",
               "csv": "date,stars,body\n2026-12-04,2,exports are slow\n"}
    with TestClient(app) as client:
        assert client.post("/api/evidence/revenue", json=revenue).status_code == 401
        assert client.post("/api/register", json=credentials).status_code == 200
        assert client.post("/api/evidence/revenue", json=revenue).status_code == 200
        assert client.post("/api/evidence/reviews", json=reviews).status_code == 200
        assert client.post("/api/evidence/revenue",
                           json={**revenue, "csv": revenue["csv"] + "2026-12,2000\n"}).status_code == 422
        transport = httpx.MockTransport(lambda req: httpx.Response(429, text="provider detail"))
        with httpx.Client(transport=transport) as provider:
            app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(provider, "placeholder", "test-model")
            try:
                data = client.post("/api/analyze", json={"mode": "historical", "question": "What did reviews say?"}).json()
            finally:
                del app.dependency_overrides[get_interpreter]
        assert data["comparison"]["delta_cents"] == -50000
        assert data["comparison"]["delta_percent"] == -10.0
        assert data["reviews"][0]["negative"] == 1
        assert data["selected_chart"] == "review_sentiment"
        assert data["sources"]["reviews"]["url"] == reviews["url"]
        assert {"tool": "gemini", "detail": "test-model", "status": "HTTP 429"} in data["trace"]
        assert "provider detail" not in str(data)
        assert client.post("/api/logout").status_code == 200
        assert client.get("/api/evidence").status_code == 401

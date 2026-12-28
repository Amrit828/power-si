"""Public demo storefront. Serve separately on localhost port 8011."""
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.accounts import Text, database
from app.feedback import reviews

app = FastAPI(title="Power SI reviews")


class Review(BaseModel):
    stars: int = Field(strict=True, ge=1, le=5)
    body: Text


def product(company):
    if company == "demo":
        return {"company": "Power SI", "product": "Revenue analytics and pricing simulations",
                "monthly_cents": 5000}
    with database() as db:
        row = db.execute("SELECT profile FROM companies WHERE id=?", (company,)).fetchone()
    if not row:
        raise HTTPException(404, "Unknown product.")
    profile = json.loads(row[0])
    return {key: profile[key] for key in ("company", "product", "monthly_cents")}


@app.get("/")
def home():
    return FileResponse(Path(__file__).with_name("storefront.html"))


@app.get("/reviews/{company}")
def feed(company: str):
    return {"product": product(company), "reviews": reviews(company)}


@app.post("/reviews/{company}")
def post(company: str, review: Review):
    return {"product": product(company), "reviews": reviews(company, review)}

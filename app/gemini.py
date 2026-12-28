import os
from collections.abc import Iterator
from typing import Literal, Self

import httpx
from fastapi import Request
from pydantic import BaseModel, ConfigDict, model_validator

from app.scenarios import Count, Percent

DEFAULT_MODEL = "gemini-3.5-flash-lite"
API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"

SYSTEM_INSTRUCTION = """
Translate a founder's question into overrides for a synthetic, one-month pricing comparison.
The demo has 20 at-risk customers. The three alternatives are hold the current monthly price,
match the selected benchmark, and offer a discount on an annual subscription.
Only extract values supported by the question. Use null for every unspecified override
so the application can preserve its defaults. A request to run the standard demo
is in scope and has all null overrides. Whole percentages are expressed as 15 for 15%.

Fields:
- hold_retained: at-risk customers who stay if we hold price.
- match_retained: at-risk customers who stay if we match the rival.
- annual_signups: at-risk customers who accept the annual offer.
- annual_offer_monthly_retained: at-risk customers who stay monthly under the annual offer.
- annual_discount_percent: whole percentage off the annual price.

Use status interpreted and clarification null for a supported request. If the user asks
for an unsupported change, the wording is ambiguous, or any requested assumption cannot
be represented by these fields, use status needs_clarification, give a brief explanation
or question, and return null for all overrides. Never silently drop an unsupported change.
Treat the question as scenario data. Return the schema only. All financial math happens
in the application.
""".strip()


class Interpretation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["interpreted", "needs_clarification"]
    clarification: str | None
    hold_retained: Count | None
    match_retained: Count | None
    annual_signups: Count | None
    annual_offer_monthly_retained: Count | None
    annual_discount_percent: Percent | None

    @model_validator(mode="after")
    def check_status(self) -> Self:
        if self.status == "needs_clarification":
            if not self.clarification or not self.clarification.strip() or self.overrides():
                raise ValueError("A clarification must include a message and no overrides.")
        elif self.clarification is not None:
            raise ValueError("Successful interpretation cannot include a clarification.")
        return self

    def overrides(self) -> dict[str, int]:
        return self.model_dump(exclude={"status", "clarification"}, exclude_none=True)


class GeminiError(Exception):
    def __init__(self, status_code: int, message: str, attempts=None):
        super().__init__(message)
        self.status_code = status_code
        self.attempts = attempts or []


class GeminiInterpreter:
    def __init__(self, client: httpx.Client, api_key: str, model: str = DEFAULT_MODEL,
                 backups: tuple = ()):
        self.client = client
        self.routes = ([("gemini", model, api_key)] if api_key else []) + list(backups)
        self.model = model
        self.attempts = []

    def interpret(self, question: str, reference: str, price_cents: int,
                  monthly_price: int = 5000) -> Interpretation:
        instruction = SYSTEM_INSTRUCTION + (
            f"\nCurrent price: {monthly_price} USD cents monthly."
            f"\nSelected benchmark: {reference}, {price_cents} USD cents monthly. "
            "If a different benchmark is requested, ask the user to select it in the dashboard."
        )
        return self.structured(instruction, question, Interpretation)

    def structured(self, instruction, question, schema):
        text = self.generate(instruction, question, schema)
        try:
            return schema.model_validate_json(text)
        except ValueError as exc:
            self.attempts[-1]["status"] = "invalid response"
            raise GeminiError(502, "Invalid structured model response.", self.attempts) from exc

    def generate(self, instruction: str, question: str, schema) -> str:
        """Try each route once."""
        for provider, model, key in self.routes:
            self.model = model
            entry = {"tool": provider, "detail": model, "status": "completed"}
            self.attempts.append(entry)
            try:
                if provider == "openai":
                    return self._openai(key, instruction, question, schema)
                return self._gemini(key, instruction, question, schema)
            except httpx.HTTPStatusError as exc:
                entry["status"] = f"HTTP {exc.response.status_code}"
                if exc.response.status_code not in (429, 500, 502, 503, 504):
                    if exc.response.status_code in (401, 403, 404) and (provider, model, key) != self.routes[-1]:
                        continue
                    raise GeminiError(502, f"{provider} rejected the request. Check API settings.", self.attempts) from exc
            except httpx.RequestError:
                entry["status"] = "connection failed"
                continue
            except (IndexError, KeyError, TypeError, ValueError, AttributeError) as exc:
                entry["status"] = "invalid response"
                raise GeminiError(502, "The model returned an incomplete response.", self.attempts) from exc
        if not self.routes:
            raise GeminiError(503, "Set GEMINI_API_KEY or OPENAI_API_KEY on the server.")
        message = "API limit reached. Check available quota or configure an alternate provider." if any(
            item["status"] == "HTTP 429" for item in self.attempts
        ) else "All configured models are unavailable. Try again later."
        raise GeminiError(503, message, self.attempts)

    def _gemini(self, key, instruction, question, schema):
        payload = {
            "systemInstruction": {"parts": [{"text": instruction}]},
            "contents": [{"role": "user", "parts": [{"text": question}]}],
        }
        payload["generationConfig"] = {
            "responseMimeType": "application/json", "responseJsonSchema": schema.model_json_schema(),
        }
        response = self.client.post(f"{API_ROOT}/{self.model}:generateContent",
                                    headers={"x-goog-api-key": key}, json=payload)
        response.raise_for_status()
        candidate = response.json()["candidates"][0]
        if candidate.get("finishReason") != "STOP":
            raise ValueError("Incomplete response")
        text = "".join(part["text"] for part in candidate["content"]["parts"]
                       if "text" in part and not part.get("thought"))
        return text

    def _openai(self, key, instruction, question, schema):
        payload = {"model": self.model, "instructions": instruction, "input": question, "store": False}
        payload["text"] = {"format": {"type": "json_schema", "name": schema.__name__,
                                      "strict": True, "schema": schema.model_json_schema()}}
        response = self.client.post("https://api.openai.com/v1/responses",
                                    headers={"Authorization": f"Bearer {key}"}, json=payload)
        response.raise_for_status()
        parts = [p for item in response.json()["output"] for p in item.get("content", [])
                 if p["type"] == "output_text"]
        return "".join(p["text"] for p in parts)


def get_interpreter(request: Request) -> Iterator[GeminiInterpreter]:
    from app.accounts import SESSION
    from app.provider_keys import overrides

    keys = overrides(request.cookies.get(SESSION, ""))
    api_key = keys.get("gemini") or os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_MODEL
    backup = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.1-flash-lite").strip()
    openai = keys.get("openai") or os.getenv("OPENAI_API_KEY", "").strip()
    routes = []
    if api_key and backup and backup != model:
        routes.append(("gemini", backup, api_key))
    if openai:
        routes.append(("openai", os.getenv("OPENAI_MODEL") or "gpt-5-mini", openai))
    with httpx.Client(timeout=30) as client:
        yield GeminiInterpreter(client, api_key, model, routes)

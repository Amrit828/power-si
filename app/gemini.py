import os
from collections.abc import Iterator
from typing import Literal, Self

import httpx
from fastapi import Request
from pydantic import BaseModel, ConfigDict, model_validator

from app.scenarios import Count, Percent

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACK_MODEL = "gemini-3.1-flash-lite"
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


def configured_gemini_keys() -> list[str]:
    """Read up to 3 (or comma-separated) Gemini team keys from environment without duplicates."""
    raw = [
        os.environ.get("GEMINI_API_KEY", ""),
        os.environ.get("GEMINI_API_KEY_2", ""),
        os.environ.get("GEMINI_API_KEY_3", ""),
        *os.environ.get("GEMINI_API_KEYS", "").split(","),
    ]
    seen: set[str] = set()
    keys: list[str] = []
    for item in raw:
        key = item.strip()
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def configured_gemini_models() -> list[str]:
    """Return ordered, deduplicated Gemini models from environment."""
    primary = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_MODEL
    fallbacks = [
        os.getenv("GEMINI_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL),
        *os.getenv("GEMINI_FALLBACK_MODELS", "").split(","),
    ]
    seen = {primary}
    models = [primary]
    for item in fallbacks:
        name = item.strip()
        if name and name not in seen:
            seen.add(name)
            models.append(name)
    return models


class GeminiInterpreter:
    def __init__(self, client: httpx.Client, api_key: str, model: str = DEFAULT_MODEL,
                 backups: tuple | list = ()):
        self.client = client
        self.routes = ([("gemini", model, api_key)] if api_key else []) + list(backups)
        self.model = model
        self.attempts: list[dict] = []
        # Map distinct keys to stable numeric labels so traces never reveal secret values.
        self._key_labels: dict[str, str] = {}
        for _prov, _mod, key in self.routes:
            if key not in self._key_labels:
                self._key_labels[key] = f"key #{len(self._key_labels) + 1}"

    def interpret(self, question: str, reference: str, price_cents: int,
                  monthly_price: int = 5000) -> Interpretation:
        instruction = SYSTEM_INSTRUCTION + (
            f"\nCurrent price: {monthly_price} USD cents monthly."
            f"\nSelected benchmark: {reference}, {price_cents} USD cents monthly. "
            "If a different benchmark is requested, ask the user to select it in the dashboard."
        )
        return self.structured(instruction, question, Interpretation)

    def structured(self, instruction, question, schema, *, temperature: float | None = None):
        text = self.generate(instruction, question, schema, temperature=temperature)
        try:
            return schema.model_validate_json(text)
        except ValueError as exc:
            self.attempts[-1]["status"] = "invalid response"
            raise GeminiError(502, "Invalid structured model response.", self.attempts) from exc

    def generate(self, instruction: str, question: str, schema, *, temperature: float | None = None) -> str:
        """Rotate across configured Gemini API keys and models on rate-limits/failures."""
        for _provider, model, key in self.routes:
            self.model = model
            label = self._key_labels.get(key, "key")
            entry = {"tool": "gemini", "detail": f"{model} ({label})", "status": "completed"}
            self.attempts.append(entry)
            try:
                return self._gemini(key, instruction, question, schema, temperature=temperature)
            except httpx.HTTPStatusError as exc:
                entry["status"] = f"HTTP {exc.response.status_code}"
                if exc.response.status_code not in (429, 500, 502, 503, 504):
                    if exc.response.status_code in (400, 401, 403, 404) and (_provider, model, key) != self.routes[-1]:
                        continue
                    raise GeminiError(502, "Gemini rejected the request. Check GEMINI_API_KEY settings.", self.attempts) from exc
            except httpx.RequestError:
                entry["status"] = "connection failed"
                continue
            except (IndexError, KeyError, TypeError, ValueError, AttributeError) as exc:
                entry["status"] = "invalid response"
                raise GeminiError(502, "The model returned an incomplete response.", self.attempts) from exc
        if not self.routes:
            raise GeminiError(503, "Set GEMINI_API_KEY (and optional GEMINI_API_KEY_2 / GEMINI_API_KEY_3) in .env.")
        message = "All configured Gemini keys hit rate limits. Try again shortly." if any(
            item["status"] == "HTTP 429" for item in self.attempts
        ) else "All configured Gemini routes are unavailable. Try again later."
        raise GeminiError(503, message, self.attempts)

    def _gemini(self, key, instruction, question, schema, *, temperature: float | None = None):
        config = {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema.model_json_schema(),
        }
        if temperature is not None:
            config["temperature"] = temperature
        payload = {
            "systemInstruction": {"parts": [{"text": instruction}]},
            "contents": [{"role": "user", "parts": [{"text": question}]}],
            "generationConfig": config,
        }
        response = self.client.post(f"{API_ROOT}/{self.model}:generateContent",
                                    headers={"x-goog-api-key": key}, json=payload)
        response.raise_for_status()
        candidate = response.json()["candidates"][0]
        if candidate.get("finishReason") != "STOP":
            raise ValueError("Incomplete response")
        return "".join(part["text"] for part in candidate["content"]["parts"]
                       if "text" in part and not part.get("thought"))


def get_interpreter(_request: Request = None) -> Iterator[GeminiInterpreter]:
    keys = configured_gemini_keys()
    models = configured_gemini_models()
    # Try every configured key on the primary model before falling back to alternate models.
    all_routes = [("gemini", model, key) for model in models for key in keys]
    with httpx.Client(timeout=30) as client:
        if all_routes:
            _, first_model, first_key = all_routes[0]
            yield GeminiInterpreter(client, first_key, first_model, all_routes[1:])
        else:
            yield GeminiInterpreter(client, "", models[0], [])

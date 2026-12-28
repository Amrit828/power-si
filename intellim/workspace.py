from functools import lru_cache
import re
from app import accounts, evidence, gemini, provider_keys
from fastapi import Request
from intellim import analyst, saas
from intellim.config import settings
from intellim.state_manager import StateManager


@lru_cache(maxsize=64)
def company_state(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return StateManager(path)


def state_for(profile, guest):
    if not profile:
        return guest
    company = profile["id"]
    if not re.fullmatch("[a-f0-9]{24}", company):
        raise ValueError("Invalid company id")
    state = company_state(settings.DATA_DIR / "workspaces" / f"{company}.db")
    if not state.get_state("saas_profile") and not state.get_state("saas_product"):
        product = saas.Product(
            company=profile["company"],
            product=profile["product"],
            segments=[profile["audience"][:150]],
        )
        state.set_state("saas_product", product.model_dump_json())
    return state


def review_labels(profile):
    return evidence.read_indexes(profile).get("reviews", {}).get("rows", [])


def company_stores():
    for path in (settings.DATA_DIR / "workspaces").glob("*.db"):
        if re.fullmatch("[a-f0-9]{24}", path.stem):
            yield company_state(path)


class ProjectInterpreter(gemini.GeminiInterpreter):
    """Keep the branch's Pydantic contracts and verified project Gemini routing."""

    def structured(self, instruction, question, schema):
        if analyst.provider() in ("gemini", "freellmapi") and analyst.configured():
            value = analyst.attempt(
                analyst.gemini_json,
                instruction,
                question,
                schema.model_json_schema(),
                1400,
            )
            if value is not None:
                try:
                    parsed = schema.model_validate(value)
                except ValueError:
                    pass
                else:
                    self.model = analyst.model_name()
                    self.attempts.append(
                        {"tool": "gemini", "detail": self.model, "status": "completed"}
                    )
                    return parsed
            self.attempts.append(
                {
                    "tool": "gemini",
                    "detail": analyst.model_name(),
                    "status": "unavailable",
                }
            )
        return super().structured(instruction, question, schema)


def interpreter(request: Request):
    for upstream in gemini.get_interpreter(request):
        overrides = provider_keys.overrides(request.cookies.get(accounts.SESSION, ""))
        if overrides or upstream.routes or not analyst.configured():
            yield upstream
        else:
            yield ProjectInterpreter(upstream.client, "", analyst.model_name())

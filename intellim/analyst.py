"""Gemini selects tools and evidence IDs. Calculations and evidence stay in Python."""

import json
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from threading import Lock

import httpx

from intellim.connectors import ROOT

LOCK = Lock()
TOOLS = ["diagnose", "simulate", "stress", "sentiment"]
ROLES = ["discount", "annual_discount", "annual_share", "churn", "ignore"]


def model_file():
    if os.getenv("INTELLIM_GGUF"):
        path = Path(os.environ["INTELLIM_GGUF"])
        return path if path.is_file() else None
    base = Path(os.getenv("OLLAMA_MODELS", Path.home() / ".ollama/models"))
    try:
        manifest = json.loads(
            (base / "manifests/registry.ollama.ai/library/qwen3/1.7b").read_text()
        )
        layer = next(i for i in manifest["layers"] if i["mediaType"].endswith(".model"))
        path = base / "blobs" / layer["digest"].replace(":", "-")
        if path.stat().st_size == layer["size"]:
            return path
    except (OSError, KeyError, StopIteration, ValueError):
        pass
    return None


def setting(name, default=""):
    """Read only requested project settings, without adding credentials to subprocesses."""
    if os.environ.get(name):
        return os.environ[name].strip()
    try:
        lines = (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return default
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key.strip() == name:
            return value.strip().strip("\"'") or default
    return default


def provider():
    return setting("INTELLIM_LLM", "gemini").lower()


def model_name():
    return setting("GEMINI_MODEL", "gemini-3.1-flash-lite")


def api_key():
    if provider() == "freellmapi":
        return setting("FREELLMAPI_API_KEY")
    direct = setting("GEMINI_API_KEY") or setting("GOOGLE_API_KEY")
    if direct == setting("FREELLMAPI_API_KEY") or direct.lower().startswith(
        "freellmapi-"
    ):
        return ""
    return direct


def configured():
    if provider() == "local":
        return model_file() is not None
    return provider() in ("gemini", "freellmapi") and bool(api_key())


def gateway(model, system, prompt, schema, max_tokens=512, *, search=False):
    # The gateway's /v1beta Gemini family alias can select any model. Use a catalog ID.
    options = (
        {
            "tools": [
                {
                    "type": "function",
                    "function": {"name": "google_search", "parameters": {}},
                }
            ]
        }
        if search
        else {
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "analyst_selection",
                    "strict": True,
                    "schema": schema,
                },
            }
        }
    )
    response = httpx.post(
        "http://127.0.0.1:31415/v1/chat/completions",
        headers={
            "Authorization": "Bearer " + setting("FREELLMAPI_API_KEY"),
            "Cache-Control": "no-cache",
        },
        json={
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": system
                    + (
                        " Return just JSON."
                        if search
                        else " Return only a JSON object matching the response schema."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            **options,
            "max_tokens": max_tokens,
        },
        timeout=httpx.Timeout(40, connect=3),
        trust_env=False,
        follow_redirects=False,
    )
    response.raise_for_status()
    body = response.json()
    if (
        response.headers.get("x-routed-via") != "google/" + model
        or body.get("model") != model
    ):
        raise ValueError("Gateway did not confirm the requested Google model")
    choice = body["choices"][0]
    if choice.get("finish_reason") != "stop":
        raise ValueError("Gemini response incomplete")
    if search:
        return search_response(
            choice["message"]["content"], choice["message"].get("groundingMetadata")
        )
    return json.loads(choice["message"]["content"])


def search_response(text, metadata):
    data = json.loads(
        text.strip()
        .removeprefix("```json")
        .removeprefix("```")
        .removesuffix("```")
        .strip()
    )
    if not isinstance(data, dict) or not isinstance(data.get("sources"), list):
        raise ValueError("Missing citation list")
    # The OpenAI-compatible gateway may omit Google's native search metadata.
    return data["sources"], bool(
        metadata
        and metadata.get("webSearchQueries")
        and metadata.get("groundingChunks")
    )


def gemini(system, prompt, options):
    schema = {
        "type": "object",
        "properties": {
            key: {"type": "string", "enum": values} for key, values in options.items()
        },
        "required": list(options),
        "additionalProperties": False,
    }
    return gemini_json(system, prompt, schema)


def gemini_json(system, prompt, schema, max_tokens=512, *, search=False):
    model = model_name()
    if not re.fullmatch(r"gemini-[a-zA-Z0-9.-]+", model):
        raise ValueError("Invalid Gemini model name")
    if provider() not in ("freellmapi", "gemini") or not api_key():
        raise ValueError("Gemini is not configured")
    if provider() == "freellmapi":
        return gateway(model, system, prompt, schema, max_tokens, search=search)
    options = (
        {
            "tools": [{"google_search": {}}],
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
        if search
        else {
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
            }
        }
    )
    response = httpx.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": api_key()},
        json={
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            **options,
        },
        timeout=45 if search else 20,
        trust_env=False,
        follow_redirects=False,
    )
    response.raise_for_status()
    result = response.json()["candidates"][0]
    if result.get("finishReason") != "STOP":
        raise ValueError("Gemini response incomplete")
    text = "".join(
        p["text"] for p in result["content"]["parts"] if not p.get("thought")
    )
    if search:
        return search_response(text, result.get("groundingMetadata"))
    return json.loads(text)


@lru_cache(maxsize=48)
def _generate(path, payload):
    safe_env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "PROGRAMFILES",
        }
    }
    with LOCK:
        result = subprocess.run(
            ["node", "scripts/analyst.mjs", path],
            cwd=ROOT,
            env=safe_env,
            input=payload.encode(),
            capture_output=True,
            timeout=30,
            check=True,
        )
    return json.loads(result.stdout.splitlines()[-1])


def choose(system, prompt, options):
    if not configured():
        raise ValueError("Analyst not configured")
    if provider() in ("gemini", "freellmapi"):
        response = gemini(system, prompt, options)
    else:
        schema = {
            "type": "object",
            "properties": {k: {"enum": v} for k, v in options.items()},
        }
        response = _generate(
            str(model_file()),
            json.dumps({"system": system, "prompt": prompt, "schema": schema}),
        )
    if (
        not isinstance(response, dict)
        or set(response) != set(options)
        or any(response[k] not in values for k, values in options.items())
    ):
        raise ValueError("Invalid tool selection")
    return response


def plan(question):
    # Percentages are immutable slots. Only the caller can supply numeric values.
    slots = re.findall(r"(\d+(?:\.\d+)?)\s*%", question)
    if len(slots) > 5:
        raise ValueError("Too many inputs")
    options = {"tool": TOOLS, "metric": ["mrr", "conversion"]}
    options.update({f"pct{i + 1}": ROLES for i in range(len(slots))})
    system = (
        "Choose the founder's tool. diagnose for past revenue, lost customers or trial conversion. "
        "simulate for comparing a discount, annual price or offer. stress for a churn shock or extra ad spending. "
        "sentiment for public reactions, feedback or reviews. Use metric mrr unless asking about trial conversion. "
        "Label each percent in order: discount for matching price, annual_discount for annual price reduction, "
        "annual_share for adoption, churn for future losses, ignore for historical change. "
        "Respond only with an object with fields " + json.dumps(options) + "."
    )
    return choose(system, question, options)


def compose(question, facts, actions):
    """The model's output vocabulary consists solely of verified evidence IDs."""
    ids = list(facts)
    options = {"lead": ids, "support": ids, "next": actions}
    system = (
        "Build a concise evidence brief. Select the most relevant fact as lead, a different "
        "fact as support and one follow-up action. Use only IDs from "
        + json.dumps(options)
        + "."
    )
    # Send only allowed categories to Gemini. Hydrate exact statements after validation.
    evidence = facts if provider() == "local" else list(facts)
    return choose(
        system, json.dumps({"question": question, "evidence": evidence}), options
    )


ACTIONS = {
    "billing": "Inspect the failed invoices before changing prices.",
    "interviews": "Ask recently lost customers what changed before assuming the competitor caused the decline.",
    "pilot": "Test the offer with a small group and compare renewals with an untreated group.",
    "cash": "Check whether the downside case leaves enough cash to fund the plan.",
    "reviews": "Read the linked comments before treating the sample as representative.",
}


def attempt(fn, *args):
    try:
        return fn(*args)
    except (
        httpx.HTTPError,
        AttributeError,
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
    ):
        return None


def brief(question, facts, log, enabled=True, default="pilot"):
    allowed = {
        "reviews": ["reviews"],
        "cash": ["cash", "pilot"],
        "pilot": ["pilot", "interviews"],
        "billing": ["billing", "interviews"],
        "interviews": ["interviews", "pilot"],
    }[default]
    selection = attempt(compose, question, facts, allowed) if enabled else None
    engine = (
        (
            ("FreeLLMAPI · google/" if provider() == "freellmapi" else "Gemini · ")
            + model_name()
            if provider() != "local"
            else "local LLM"
        )
        if selection
        else "rules"
    )
    fallback = None
    if not selection:
        if enabled and provider() in ("gemini", "freellmapi"):
            fallback = (
                "No verified Gemini selection. Using local rules."
                if configured()
                else "Gemini key missing."
            )
        keys = list(facts)
        selection = {"lead": keys[0], "support": keys[-1], "next": default}
    ordered = list(dict.fromkeys([selection["lead"], selection["support"]]))
    if len(ordered) == 1 and len(facts) > 1:
        ordered.append(next(k for k in facts if k not in ordered))
    log(
        "compose_evidence",
        {
            "engine": engine,
            "facts": facts,
            "selection": selection,
            "fallback": fallback,
        },
    )
    return {
        "engine": engine,
        "fallback": fallback,
        "lines": [{"citation": k, "text": facts[k]} for k in ordered],
        "next_step": ACTIONS[selection["next"]],
    }

"""One small wrapper around the LLM so the rest of the code never cares
which provider you use.

ask_json(prompt, Model) sends the prompt, asks for JSON only, validates the
reply against the Pydantic model, and retries once with the error message
if validation fails.
"""
import json
import os

from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

load_dotenv()

PROVIDER = os.getenv("LLM_PROVIDER", "openai").lower()   # "openai", "anthropic" or "gemini"
MODEL = os.getenv("LLM_MODEL", "")

SYSTEM = (
    "You are a senior marketing strategist for small and mid-size businesses. "
    "Be specific to the business in front of you; never write generic filler. "
    "Respond with ONE valid JSON object only - no markdown, no commentary."
)


def _call(prompt: str) -> str:
    """Call the model, waiting and retrying when the provider is busy
    (429 rate limit, 5xx overloaded). Gives up after 5 tries (~2.5 min)."""
    import time
    waits = [5, 10, 20, 40, 80]
    for attempt, wait in enumerate(waits, start=1):
        try:
            return _call_once(prompt)
        except Exception as err:
            status = getattr(err, "status_code", None)
            text = str(err)
            if status == 429 and ("PerDay" in text or "exceeded your current quota" in text):
                raise RuntimeError(
                    "Daily quota used up for model '" + MODEL + "'. Waiting won't help today.\n"
                    "  Options: set LLM_MODEL in .env to another free model (each model has its own\n"
                    "  daily limit), try again tomorrow, or switch to a paid key."
                ) from None
            busy = status in (429, 500, 502, 503, 529)
            if not busy or attempt == len(waits):
                raise
            print(f"    provider busy ({status}); retrying in {wait}s (try {attempt + 1}/{len(waits)})")
            time.sleep(wait)


def _call_once(prompt: str) -> str:
    if not MODEL:
        raise RuntimeError("Set LLM_MODEL in your .env file (see .env.example).")

    if PROVIDER == "openai":
        from openai import OpenAI
        client = OpenAI()  # reads OPENAI_API_KEY from the environment
        resp = client.chat.completions.create(
            model=MODEL,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": SYSTEM},
                      {"role": "user", "content": prompt}],
        )
        return resp.choices[0].message.content

    if PROVIDER == "gemini":
        # Free tier via Google's OpenAI-compatible endpoint.
        # Note: free-tier prompts may be used by Google - test data only, no real client info.
        from openai import OpenAI
        client = OpenAI(api_key=os.getenv("GEMINI_API_KEY"),
                        base_url="https://generativelanguage.googleapis.com/v1beta/openai/")
        resp = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": SYSTEM},
                      {"role": "user", "content": prompt}],
        )
        return resp.choices[0].message.content

    if PROVIDER == "anthropic":
        import anthropic
        client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        resp = client.messages.create(
            model=MODEL,
            max_tokens=8000,
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
        return resp.content[0].text

    raise RuntimeError(f"Unknown LLM_PROVIDER: {PROVIDER}")


def _extract_json(text: str) -> dict:
    """Pull the JSON object out of the reply, even if the model wrapped it."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object found in model reply")
    return json.loads(text[start:end + 1])


def ask_json(prompt: str, model_cls: type[BaseModel]) -> BaseModel:
    schema = json.dumps(model_cls.model_json_schema(), indent=2)
    full_prompt = f"{prompt}\n\nReturn JSON that matches this schema exactly:\n{schema}"

    reply = _call(full_prompt)
    try:
        return model_cls.model_validate(_extract_json(reply))
    except (ValidationError, ValueError) as err:
        # One retry, telling the model exactly what was wrong.
        retry_prompt = (f"{full_prompt}\n\nYour previous reply failed validation:\n{err}\n"
                        "Fix it and return the corrected JSON only.")
        reply = _call(retry_prompt)
        return model_cls.model_validate(_extract_json(reply))

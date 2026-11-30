"""Optional LLM backup for sentences the Hinglish rules can't understand.

Only used when the rules return "unknown" or miss a name, and only if an
LLM key is set. The LLM just extracts fields as JSON. Balances, replies
and saving always stay in our own code, so the LLM can never invent a
number in the khata. Any OpenAI-compatible chat API works.
"""
from __future__ import annotations

import datetime as dt
import json
import re

import httpx

from . import config
from .parser import Parsed

INTENTS = {"credit", "payment", "balance", "list_dues", "reminder", "change_due", "undo"}

PROMPT = """You read one voice command from an Indian shop owner about their udhaar khata
(credit ledger). It can be Hindi, Hinglish or English, in Devanagari or Latin script,
and may contain speech-recognition mistakes.

Known people in the khata: {names}
Today's date: {today}

Reply with JSON only, no other text:
{{"intent": "credit|payment|balance|list_dues|reminder|change_due|undo|unknown",
  "person": "name or null", "amount": integer or null,
  "due_date": "YYYY-MM-DD or null", "confidence": number between 0 and 1}}

Meanings:
- credit: the shop GAVE goods or money on udhaar ("Mohan ko 500 diye", "Mohan ne udhaar liya")
- payment: the person PAID back ("Mohan ne 500 diye", "Mohan se 500 mile")
- balance: how much one person owes
- list_dues: who owes money, or totals
- reminder: remind someone to pay
- change_due: the person promised to pay by a new date
- undo: the last entry was wrong
Use the closest known person name if one fits. Never guess an amount that was not said."""


def available() -> bool:
    return config.llm_settings() is not None


async def extract(text: str, names: list[str], today: dt.date) -> Parsed | None:
    """Return a Parsed result from the LLM, or None if it isn't set up or fails."""
    settings = config.llm_settings()
    if not settings or not text.strip():
        return None
    base_url, api_key, model, _label = settings
    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": 300,
        "messages": [
            {"role": "system", "content": PROMPT.format(names=", ".join(names) or "none",
                                                        today=today.isoformat())},
            {"role": "user", "content": text},
        ],
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(f"{base_url}/chat/completions", json=body, headers=headers)
            if r.status_code == 400:  # some providers reject response_format; retry without it
                body.pop("response_format")
                r = await client.post(f"{base_url}/chat/completions", json=body, headers=headers)
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"] or ""
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None
    return _to_parsed(content)


def _to_parsed(content: str) -> Parsed | None:
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S)  # reasoning models
    match = re.search(r"\{.*\}", content, flags=re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    intent = str(data.get("intent") or "unknown")
    if intent not in INTENTS:
        return None
    amount = data.get("amount")
    try:
        amount = int(float(amount)) if amount not in (None, "", "null") else None
    except (TypeError, ValueError):
        amount = None
    due = None
    if data.get("due_date") not in (None, "", "null"):
        try:
            due = dt.date.fromisoformat(str(data["due_date"])[:10])
        except ValueError:
            due = None
    person = data.get("person")
    person = str(person).strip() if person not in (None, "", "null") else None
    try:
        confidence = float(data.get("confidence") or 0.6)
    except (TypeError, ValueError):
        confidence = 0.6
    return Parsed(intent, name=person, amount=amount if amount and amount > 0 else None,
                  due_date=due, confidence=min(confidence, 0.85), cues=["llm"])

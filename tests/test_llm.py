"""The LLM backup: reading its JSON safely, and only using it when the rules need help."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import config, llm
from app.parser import Parsed


def test_reads_json_even_with_reasoning_text():
    content = '<think>owner paid back</think>\n{"intent": "payment", "person": "Mohan", ' \
              '"amount": "1500", "due_date": null, "confidence": 0.9}'
    p = llm._to_parsed(content)
    assert p.intent == "payment" and p.name == "Mohan" and p.amount == 1500
    assert p.confidence <= 0.85  # never fully trusted


def test_rejects_unknown_intent_and_bad_json():
    assert llm._to_parsed('{"intent": "delete_everything"}') is None
    assert llm._to_parsed("sorry, I can't") is None


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "SARVAM_API_KEY", "")
    monkeypatch.setattr(config, "LLM_API_KEY", "test-key")
    from app.main import app
    with TestClient(app) as c:
        c.post("/api/setup", json={"language": "hinglish", "owner_name": "Kunal", "demo": True})
        yield c


def test_llm_helps_only_when_rules_fail(client, monkeypatch):
    calls = []

    async def fake_extract(text, names, today):
        calls.append(text)
        return Parsed("payment", name="Mohan", amount=700, confidence=0.8, cues=["llm"])

    monkeypatch.setattr(llm, "extract", fake_extract)
    clear = client.post("/api/command", json={"text": "Mohan ne 2000 diye"}).json()
    assert clear["engine"] == "rules" and not calls  # rules were enough

    odd = client.post("/api/command", json={"text": "woh press wale bhaiya ka saat sau aa gaya"}).json()
    assert calls and odd["engine"] == "llm"
    assert odd["type"] == "confirm" and odd["action"]["amount"] == 700

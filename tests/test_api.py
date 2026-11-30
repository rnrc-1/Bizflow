"""End-to-end checks of the core flow through the API, with no API keys set."""
import pytest
from fastapi.testclient import TestClient

from app import config


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "SARVAM_API_KEY", "")
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    from app.main import app
    with TestClient(app) as c:
        c.post("/api/setup", json={"language": "hinglish", "owner_name": "Kunal", "demo": True})
        yield c


def say(client, text, **extra):
    r = client.post("/api/command", json={"text": text, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def balance_of(client, name):
    people = client.get("/api/summary").json()["people"]
    return next(p for p in people if p["name"] == name)["balance"]


def test_home_page_and_status_work_without_keys(client):
    r = client.get("/")
    assert r.status_code == 200 and "BiZFlow" in r.text
    s = client.get("/api/status").json()
    assert s["stt"] == "browser" and s["understanding"] == "rules"
    assert any("not set" in n for n in s["notes"])


def test_credit_needs_confirmation_then_saves(client):
    before = balance_of(client, "Sunil")
    res = say(client, "Sunil ko 4000 udhaar diye, 10 December tak")
    assert res["type"] == "confirm" and res["card"]["direction"] == "DIYA"
    assert balance_of(client, "Sunil") == before  # nothing saved yet
    done = client.post("/api/confirm", json={"action": res["action"]}).json()
    assert done["type"] == "done"
    assert balance_of(client, "Sunil") == before + 4000
    assert "4,000" in done["reply_text"]


def test_payment_reduces_balance(client):
    res = say(client, "मोहन ने 2000 दे दिए")
    assert res["type"] == "confirm" and res["card"]["direction"] == "MILA"
    done = client.post("/api/confirm", json={"action": res["action"]}).json()
    assert balance_of(client, "Mohan") == 3000
    assert "3,000" in done["reply_text"]


def test_balance_question(client):
    res = say(client, "Mohan ka kitna baaki hai?")
    assert res["type"] == "answer" and "5,000" in res["reply_text"]


def test_list_dues_mentions_overdue(client):
    res = say(client, "Kiska paisa due hai?")
    assert res["type"] == "answer" and "Rakesh Sharma" in res["reply_text"]


def test_missing_amount_is_asked_then_filled(client):
    res = say(client, "Mohan ko udhaar diye")
    assert res["type"] == "ask" and res["pending"]["missing"] == "amount"
    res2 = say(client, "paanch sau", pending=res["pending"])
    assert res2["type"] == "confirm" and res2["action"]["amount"] == 500


def test_ambiguous_name_asks_to_choose(client):
    res = say(client, "Sharma ji ne 500 diye")
    assert res["type"] == "choose" and len(res["choices"]) == 2
    chosen = res["choices"][0]["person_id"]
    res2 = say(client, res["text"], person_id=chosen)
    assert res2["type"] == "confirm" and res2["action"]["person_id"] == chosen


def test_new_person_is_created_on_confirm(client):
    res = say(client, "Suresh ko 700 udhaar diye")
    assert res["card"]["flags"]["person"] == "new"
    client.post("/api/confirm", json={"action": res["action"]})
    assert balance_of(client, "Suresh") == 700


def test_misheard_name_is_learned(client):
    res = say(client, "Mohun ne 100 diye")
    assert res["action"]["person_id"] and res["card"]["flags"]["person"] == "low"
    client.post("/api/confirm", json={"action": res["action"]})
    res2 = say(client, "Mohun ne 100 diye")
    assert "person" not in res2["card"]["flags"]  # now an exact match via the learned alias


def test_big_amount_needs_tap(client):
    res = say(client, "Ramesh Traders ko 15000 diye")
    assert res["card"]["big"] is True and "button" in res["reply_text"]


def test_amount_without_direction(client):
    res = say(client, "Mohan 2000")
    assert res["type"] == "direction"
    res2 = say(client, "Mohan 2000", direction="payment")
    assert res2["type"] == "confirm" and res2["card"]["direction"] == "MILA"


def test_undo_last_entry(client):
    res = say(client, "Mohan ne 1000 diye")
    client.post("/api/confirm", json={"action": res["action"]})
    assert balance_of(client, "Mohan") == 4000
    undo = say(client, "Galat ho gaya")
    assert undo["type"] == "done"
    assert balance_of(client, "Mohan") == 5000


def test_change_due_date(client):
    res = say(client, "Mohan 20 tarikh tak dega")
    assert res["type"] == "confirm" and res["action"]["kind"] == "change_due"
    done = client.post("/api/confirm", json={"action": res["action"]}).json()
    assert done["type"] == "done"


def test_reminder_draft_is_polite_and_shareable(client):
    res = say(client, "Mohan ko yaad dilao")
    assert res["type"] == "reminder"
    rem = res["reminder"]
    assert rem["message"].startswith("Namaste Mohan ji") and "5,000" in rem["message"]
    assert rem["wa_link"].startswith("https://wa.me/")
    assert "not set" in rem["audio_note"]  # no Sarvam key: text only, says so
    ok = client.post(f"/api/reminders/{rem['id']}", json={"status": "sent"}).json()
    assert ok["ok"]
    again = say(client, "Mohan ko yaad dilao")
    assert again["reminder"]["warning"]  # too soon to remind again


def test_noise_and_nonsense(client):
    assert say(client, "")["type"] == "retry"
    assert say(client, "uh")["type"] == "retry"
    assert "Samajh nahi" in say(client, "aaj mausam kaisa hai bhai")["reply_text"]


def test_voice_endpoints_say_key_not_set(client):
    r = client.post("/api/speak", json={"text": "नमस्ते"})
    assert r.status_code == 503 and "not set" in r.json()["detail"]
    r = client.post("/api/stt", files={"audio": ("a.webm", b"123", "audio/webm")})
    assert r.status_code == 503


def test_confirm_rejects_bad_amount(client):
    r = client.post("/api/confirm", json={"action": {"kind": "credit", "person_id": 1,
                                                       "amount": 0}})
    assert r.status_code == 422

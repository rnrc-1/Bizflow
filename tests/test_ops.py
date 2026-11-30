"""Orders, stock, suppliers and the daily briefing, end to end through the API."""
import pytest
from fastapi.testclient import TestClient

from app import config, ops, store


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


def confirm(client, res):
    r = client.post("/api/confirm", json={"action": res["action"]})
    assert r.status_code == 200, r.text
    return r.json()


def item(name):
    return next(i for i in store.list_items() if i["name"] == name)


@pytest.mark.parametrize("text, intent", [
    ("Ramesh Traders ka order likho, 20 kilo cheeni aur 10 packet Parle-G, udhaar pe", "order"),
    ("रमेश का ऑर्डर 5 किलो चीनी और 2 पैकेट मैगी", "order"),
    ("Sunil ko do kilo dal", "order"),
    ("Gupta ji ne bola 2 bori cheeni Thursday ko aayegi", "promise"),
    ("Gupta ji ki cheeni aa gayi", "arrival"),
    ("Bansal ka maal aa gaya", "arrival"),
    ("50 kilo chawal aa gaya", "stock_add"),
    ("Cheeni kitni hai?", "stock_query"),
    ("Kya khatam ho raha hai?", "low_stock"),
    ("Kaunse order pending hain?", "orders_list"),
    ("Ramesh ka order deliver ho gaya", "deliver"),
    ("Mohan ka order cancel karo", "cancel_order"),
    ("Aaj ka hisaab batao", "briefing"),
    ("Jain ji ko yaad dilao", "supplier_reminder"),
])
def test_ops_intents(client, text, intent):
    p = ops.parse(text, store.list_items(), store.list_suppliers())
    assert p and p.intent == intent, (text, p)


@pytest.mark.parametrize("text", ["Mohan ne 2000 de diye", "Mohan ka kitna baaki hai?",
                                  "Kiska paisa due hai?", "Mohan ko yaad dilao",
                                  "Sunil ko 4000 udhaar diye, 10 December tak", "Galat ho gaya"])
def test_khata_sentences_are_left_to_the_khata(client, text):
    assert ops.parse(text, store.list_items(), store.list_suppliers()) is None


def test_order_checks_stock_before_accepting(client):
    res = say(client, "Ramesh Traders ka order likho, 20 kilo cheeni aur 10 packet Parle-G, udhaar pe")
    assert res["type"] == "confirm" and res["card"]["direction"] == "ORDER"
    assert "sirf 15 kilo" in res["reply_text"]           # shortage told BEFORE saving
    before = item("Cheeni")["qty"]
    confirm(client, res)
    assert item("Cheeni")["qty"] == 0 and before == 15     # 15 reserved for Ramesh
    assert item("Parle-G")["qty"] == 70


def test_bori_converts_to_kilo_and_fills_waiting_order(client):
    order = say(client, "Ramesh Traders ka order 20 kilo cheeni")
    confirm(client, order)                                 # 15 now, 5 short
    promise = say(client, "Gupta ji ne bola 2 bori cheeni kal aayegi")
    assert "100 kilo" in promise["reply_text"]
    confirm(client, promise)
    arrival = say(client, "Gupta ji ki cheeni aa gayi")
    assert arrival["card"]["direction"] == "ARRIVAL"
    done = confirm(client, arrival)
    assert "Ramesh Traders ka order ab poora" in done["reply_text"]
    assert item("Cheeni")["qty"] == 95                     # 100 in, 5 went to Ramesh


def test_deliver_udhaar_order_goes_to_khata(client):
    people = client.get("/api/summary").json()["people"]
    before = next(p for p in people if p["name"] == "Ramesh Traders")["balance"]
    res = say(client, "Ramesh ka order deliver ho gaya")       # demo order: 10 kg atta + 5 chai, udhaar
    assert res["card"]["direction"] == "DELIVER"
    confirm(client, res)
    people = client.get("/api/summary").json()["people"]
    after = next(p for p in people if p["name"] == "Ramesh Traders")["balance"]
    assert after - before == 10 * 34 + 5 * 110


def test_short_order_creates_backorder_on_delivery(client):
    # demo: Mohan ordered 12 Maggi, only 8 were in stock
    res = say(client, "Mohan ka order deliver ho gaya")
    assert "naya order" in " ".join(l["note"] for l in res["card"]["lines"])
    confirm(client, res)
    pending = client.get("/api/summary").json()["orders"]
    assert any(o["customer"] == "Mohan" and o["short"] for o in pending)


def test_cancel_returns_stock(client):
    before = item("Atta")["qty"]
    res = say(client, "Ramesh Traders ka order cancel karo")
    confirm(client, res)
    assert item("Atta")["qty"] == before + 10


def test_stock_add_and_query(client):
    confirm(client, say(client, "50 kilo chawal aa gaya"))
    assert item("Chawal")["qty"] == 110
    assert "110 kilo" in say(client, "Chawal kitna bacha hai?")["reply_text"]


def test_new_supplier_promise(client):
    res = say(client, "Agarwal Dairy ne bola 20 packet chai patti kal bhejega")
    assert res["card"]["flags"].get("person") == "new"
    confirm(client, res)
    assert any(s["name"] == "Agarwal Dairy" for s in store.list_suppliers())


def test_supplier_reminder_for_late_goods(client):
    res = say(client, "Jain ji ko yaad dilao")
    assert res["type"] == "reminder" and "aana tha" in res["reminder"]["message"]


def test_briefing_and_buttons(client):
    b = client.get("/api/briefing").json()
    assert "order pending" in b["text"] and "Late" in b["text"]
    s = client.get("/api/summary").json()
    order_id = s["orders"][0]["id"]
    assert client.post(f"/api/orders/{order_id}/deliver").json()["type"] == "confirm"
    promise_id = s["promises"][0]["id"]
    assert client.post(f"/api/promises/{promise_id}/arrived").json()["type"] == "confirm"


def test_reset_brings_everything_back(client):
    confirm(client, say(client, "50 kilo chawal aa gaya"))
    s = client.post("/api/demo/reset").json()
    assert len(s["orders"]) == 2 and len(s["promises"]) == 3


def test_first_open_is_empty_and_asks_for_setup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "fresh.db")
    from app.main import app
    with TestClient(app) as c:
        s = c.get("/api/summary").json()
        assert s["shop"]["onboarded"] == "" and s["shop"]["language"] == ""
        assert s["people"] == [] and s["orders"] == [] and s["items"] == [] and s["promises"] == []
        s = c.post("/api/setup", json={"language": "hi", "owner_name": "Kunal",
                                       "shop_name": "Maheshwari Kirana"}).json()
        assert s["shop"]["onboarded"] == "1" and s["shop"]["owner_name"] == "Kunal"
        assert s["people"] == [] and s["items"] == []
        assert "Namaste Kunal ji" in s["briefing"]["text"]
        # items are still understood from the word list, and appear once used
        r = c.post("/api/command", json={"text": "50 kilo cheeni aa gayi"}).json()
        c.post("/api/confirm", json={"action": r["action"]})
        items = c.get("/api/summary").json()["items"]
        assert [i["name"] for i in items] == ["Cheeni"] and items[0]["qty"] == 50
        # a new customer's order on an empty shop creates the khata
        r = c.post("/api/command", json={"text": "Sunil ka order 5 kilo cheeni"}).json()
        assert r["type"] == "confirm"
        c.post("/api/confirm", json={"action": r["action"]})
        assert [p["name"] for p in c.get("/api/summary").json()["people"]] == ["Sunil"]
        # own item and rate edit
        s = c.post("/api/items", json={"name": "Bhujia Special", "unit": "packet", "price": 20}).json()
        kid = next(i["id"] for i in s["items"] if i["name"] == "Bhujia Special")
        c.put(f"/api/items/{kid}", json={"qty": 30, "price": 22})
        assert "30 packet" in c.post("/api/command", json={"text": "Bhujia Special kitna hai"}).json()["reply_text"]
        # start over wipes everything
        s = c.post("/api/start-over").json()
        assert s["shop"]["onboarded"] == "" and s["people"] == [] and s["items"] == []


# ---- reported from real use: new items, several items, spoken rates, the current tab

def test_new_item_added_to_stock_by_voice(client):
    res = say(client, "20 packet yipiiee ke stock me add karo", tab="khata")
    assert res["type"] == "confirm" and res["card"]["direction"] == "STOCK"
    confirm(client, res)
    assert item("Yippee")["qty"] == 20
    res = say(client, "25 packet Bikaji Bhujia stock mein daalo")
    assert "naya item" in res["card"]["lines"][0]["note"]
    confirm(client, res)
    assert item("Bikaji Bhujia")["qty"] == 25


def test_every_item_in_one_sentence_is_kept(client):
    res = say(client, "गुप्ता जी का ऑर्डर लिखो पांच पैकेट चीनी के दो पैकेट अजवाइन")
    names = [l["text"] for l in res["card"]["lines"]]
    assert any("Cheeni" in n for n in names) and any("Ajwain" in n for n in names)
    assert res["card"]["person"] == "Gupta"


def test_spoken_rate_is_saved(client):
    res = say(client, "50 packet maggi aaya 10 rupaye per packet")
    assert "₹10" in res["card"]["lines"][0]["note"]
    confirm(client, res)
    assert item("Maggi")["price"] == 10 and item("Maggi")["qty"] == 46   # 4 went to Mohan's waiting order first
    confirm(client, say(client, "50 पैकेट मैगी आया 12 रुपये पर पैकेट"))
    assert item("Maggi")["price"] == 12


def test_tab_decides_unclear_sentences(client):
    stock = say(client, "30 packet Haldiram Bhujia 15 rupaye wala", tab="stock")
    assert stock["card"]["direction"] == "STOCK"
    promise = say(client, "Gupta ji 20 packet yippee aur 10 kilo cheeni kal", tab="suppliers")
    assert promise["card"]["direction"] == "PROMISE" and len(promise["card"]["lines"]) == 2
    confirm(client, promise)
    assert sum(1 for p in store.list_promises() if p["supplier"].startswith("Gupta")) == 3
    # clear khata sentences stay khata sentences on any tab
    assert say(client, "Mohan ne 2000 de diye", tab="stock")["card"]["direction"] == "MILA"


def test_order_with_new_item_creates_it(client):
    res = say(client, "Sunil ka order 2 packet maggi aur 3 packet Good Day biscuit")
    assert [l["text"] for l in res["card"]["lines"]] == ["2 packet Maggi", "3 packet Good Day Biscuit"]
    confirm(client, res)
    assert item("Good Day Biscuit")["qty"] == 0


# ---- sentences are matched by sound and verb root, not by a list of exact sentences

@pytest.mark.parametrize("text, tab, intent, expect", [
    ("गुप्ता जी ने बोला है, दो बोतल हार्पिक की भेजेंगे।", "suppliers", "promise", [("Harpik", 2, "bottle")]),
    ("गुप्ता जी ने बोला है, दो बोतल हार्पिक की भेजेंगे।", "aaj", "promise", [("Harpik", 2, "bottle")]),
    ("Gupta ji 3 Lizol aur 2 dabba Dettol pahunchayenge parso", "khata", "promise",
     [("Lizol", 3, "packet"), ("Dettol", 2, "box")]),
    ("Gupta 10 packet chips laayega", "aaj", "promise", [("Chips", 10, "packet")]),
    ("Bansal se 6 bottle Harpic mil gayi", "aaj", "arrival", [("Harpic", 6, "bottle")]),
    ("Sunil 5 Harpic lega", "khata", "order", [("Harpic", 5, "packet")]),
    ("सुनील 3 बोतल हार्पिक मंगवाएगा", "aaj", "order", [("Harpik", 3, "bottle")]),
    ("Sunil ko 2 packet maggi do", "stock", "order", [("Maggi", 2, "packet")]),
    ("Omega 3 packet bhejenge kal", "suppliers", "promise", [("Omega", 3, "packet")]),
])
def test_sentences_not_seen_before(client, text, tab, intent, expect):
    p = ops.parse(text, store.list_items(), store.list_suppliers(), tab=tab)
    assert p and p.intent == intent, (text, p)
    assert [(l.item["name"], l.qty, l.item["unit"]) for l in p.lines] == expect


@pytest.mark.parametrize("text", ["मोहन 20 तारीख तक देगा", "Mohan 2000 dega", "Mohan 20 tarikh tak dega",
                                  "Rakesh ne 500 diye"])
def test_customer_money_is_never_read_as_goods(client, text):
    assert ops.parse(text, store.list_items(), store.list_suppliers(), tab="suppliers") is None


def test_unclear_hint_fits_the_tab(client):
    res = say(client, "haan bhai theek hai dekhte hain", tab="suppliers")
    assert res["type"] == "retry" and "Supplier" in res["reply_text"]


def test_hindi_promise_end_to_end(client):
    res = say(client, "गुप्ता जी ने बोला है, दो बोतल हार्पिक की भेजेंगे।", tab="suppliers")
    confirm(client, res)
    promises = client.get("/api/summary").json()["promises"]
    assert any(p["goods"] == "2 bottle Harpik" and p["supplier"].startswith("Gupta") for p in promises)
    # later, "Harpic" said in English is the same item
    p = ops.parse("Gupta ka 2 bottle Harpic aa gaya", store.list_items(), store.list_suppliers())
    assert p.lines[0].item["name"] == "Harpik" and p.lines[0].item["id"]


# ---- several people in one sentence: each person gets their own part

def _groups(res):
    assert res["type"] == "confirm" and res["card"]["direction"] == "BATCH", res
    return [(g["direction"], g["person"], [l["text"] for l in g.get("lines", [])] or g["amount_text"])
            for g in res["card"]["groups"]]


def test_two_suppliers_in_one_sentence(client):
    res = say(client, "Gupta Ji ke paas se bees packet bisleri. Aur bansal Ji ke paas se pachas packet Maggie.",
              tab="suppliers")
    assert _groups(res) == [("PROMISE", "Gupta Traders", "20 packet Bisleri"),
                            ("PROMISE", "Bansal Agencies", "50 packet Maggi")]
    done = confirm(client, res)
    assert done["type"] == "done"
    mine = {(p["supplier"], p["goods"]) for p in done["summary"]["promises"]}
    assert ("Gupta Traders", "20 packet Bisleri") in mine and ("Bansal Agencies", "50 packet Maggi") in mine
    assert not any(i["name"] == "Maggie" for i in store.list_items())   # same item, not a new one


def test_shared_verb_at_the_end(client):
    res = say(client, "Gupta ji 20 packet Bisleri aur Bansal ji 50 packet Maggi kal bhejenge", tab="aaj")
    assert [g[0] for g in _groups(res)] == ["PROMISE", "PROMISE"]
    res = say(client, "Mohan ne 500 aur Rakesh ne 300 diye", tab="khata")
    assert _groups(res) == [("MILA", "Mohan", "₹500"), ("MILA", "Rakesh Sharma", "₹300")]


def test_two_people_in_khata_and_orders(client):
    res = say(client, "Mohan ne 500 diye aur Sunil ko 300 udhaar diye", tab="khata")
    assert _groups(res) == [("MILA", "Mohan", "₹500"), ("DIYA", "Sunil", "₹300")]
    confirm(client, res)
    people = {p["name"]: p["balance"] for p in client.get("/api/summary").json()["people"]}
    assert people["Mohan"] == 4500 and people["Sunil"] == 300
    res = say(client, "Ramesh ka order 5 kilo atta, Sunil ka 2 packet maggi", tab="orders")
    assert _groups(res) == [("ORDER", "Ramesh Traders", ["5 kilo Atta"]), ("ORDER", "Sunil", ["2 packet Maggi"])]


def test_two_people_question(client):
    res = say(client, "Mohan ka kitna baaki hai aur Rakesh ka kitna", tab="khata")
    assert res["type"] == "answer" and "Mohan" in res["reply_text"] and "Rakesh" in res["reply_text"]


@pytest.mark.parametrize("text, tab", [
    ("Ramesh Traders ka order likho, 20 kilo cheeni aur 10 packet Parle-G, udhaar pe", "orders"),
    ("Sunil ko 4000 udhaar diye, 10 December tak", "khata"),
    ("Gupta ji ne bola. 2 bori cheeni Thursday ko aayegi", "suppliers"),
    ("Gupta ji ne bola 2 bori cheeni aur 20 packet bisleri kal aayegi", "suppliers"),
    ("50 packet maggi aaya, 10 rupaye per packet", "stock"),
])
def test_one_person_stays_one_card(client, text, tab):
    res = say(client, text, tab=tab)
    assert res["type"] == "confirm" and res["card"]["direction"] != "BATCH"

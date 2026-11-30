"""SQLite storage for the shop side: stock items, customer orders, suppliers and
their delivery promises. (The udhaar khata itself lives in db.py.)

Stock rule: an item's `qty` is the FREE stock. When an order is saved, what is
available is reserved for it straight away (taken out of `qty`), so a second
order can never be promised the same goods. Anything not available stays on the
order as "short" and is filled automatically when new stock arrives.
"""
from __future__ import annotations

import datetime as dt
import json

from .db import connect, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    aliases     TEXT NOT NULL DEFAULT '[]',
    unit        TEXT NOT NULL DEFAULT 'packet',   -- kg | packet | litre | piece
    qty         REAL NOT NULL DEFAULT 0,          -- free stock, in `unit`
    low_level   REAL NOT NULL DEFAULT 0,
    price       INTEGER NOT NULL DEFAULT 0,       -- rupees per unit
    case_size   INTEGER NOT NULL DEFAULT 12,      -- units in one peti / box
    active      INTEGER NOT NULL DEFAULT 1        -- 0 = only in the word list, not in the shop yet
);
CREATE TABLE IF NOT EXISTS orders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id    INTEGER NOT NULL REFERENCES people(id),
    source       TEXT NOT NULL DEFAULT 'voice',   -- voice | whatsapp | counter
    status       TEXT NOT NULL DEFAULT 'pending', -- pending | delivered | cancelled
    on_credit    INTEGER NOT NULL DEFAULT 0,
    spoken_text  TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    closed_at    TEXT
);
CREATE TABLE IF NOT EXISTS order_lines (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id  INTEGER NOT NULL REFERENCES orders(id),
    item_id   INTEGER NOT NULL REFERENCES items(id),
    qty       REAL NOT NULL,          -- what the customer asked for
    reserved  REAL NOT NULL DEFAULT 0 -- what we have set aside for it
);
CREATE TABLE IF NOT EXISTS suppliers (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT NOT NULL,
    aliases   TEXT NOT NULL DEFAULT '[]',
    phone     TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS promises (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id  INTEGER NOT NULL REFERENCES suppliers(id),
    item_id      INTEGER REFERENCES items(id),
    qty          REAL NOT NULL DEFAULT 0,
    due_date     TEXT,
    status       TEXT NOT NULL DEFAULT 'pending', -- pending | received
    spoken_text  TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    received_at  TEXT
);
"""

UNIT_LABEL = {"kg": "kilo", "packet": "packet", "litre": "litre", "piece": "piece", "bottle": "bottle", "box": "dabba"}
UNITS = tuple(UNIT_LABEL)


def fmt_qty(qty: float, unit: str) -> str:
    q = round(qty, 2)
    q = int(q) if q == int(q) else q
    return f"{q} {UNIT_LABEL.get(unit, unit)}"


def _row(row) -> dict:
    d = dict(row)
    if "aliases" in d:
        d["aliases"] = json.loads(d["aliases"] or "[]")
    return d


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(items)")]
        if "active" not in cols:   # databases from before the item word list
            conn.execute("ALTER TABLE items ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
    seed_catalog()   # also adds words introduced in an update


def seed_catalog() -> None:
    """Common kirana items with their spoken names, all at zero stock.

    This is vocabulary, not shop data: an item only shows in the Stock tab once
    the owner adds stock, orders it or edits it.
    """
    with connect() as conn:
        have = {r["name"].lower() for r in conn.execute("SELECT name FROM items")}
        for name, aliases, unit, low, price in CATALOG:
            if name.lower() in have:
                continue
            conn.execute("INSERT INTO items (name, aliases, unit, qty, low_level, price, active) "
                         "VALUES (?, ?, ?, 0, ?, ?, 0)",
                         (name, json.dumps(aliases, ensure_ascii=False), unit, low, price))


def activate(item_id: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE items SET active = 1 WHERE id = ?", (item_id,))


def add_item(name: str, unit: str, price: int, low_level: float, aliases: list | None = None) -> int:
    names = list(dict.fromkeys([name.lower(), *[str(a).lower() for a in (aliases or []) if a]]))
    with connect() as conn:
        return conn.execute(
            "INSERT INTO items (name, aliases, unit, qty, low_level, price, active) "
            "VALUES (?, ?, ?, 0, ?, ?, 1)",
            (name, json.dumps(names, ensure_ascii=False), unit, low_level, price)).lastrowid


def update_item(item_id: int, qty: float | None = None, price: int | None = None,
                low_level: float | None = None) -> list[dict]:
    filled = []
    with connect() as conn:
        if price is not None:
            conn.execute("UPDATE items SET price = ? WHERE id = ?", (price, item_id))
        if low_level is not None:
            conn.execute("UPDATE items SET low_level = ? WHERE id = ?", (low_level, item_id))
        conn.execute("UPDATE items SET active = 1 WHERE id = ?", (item_id,))
    if qty is not None:
        with connect() as conn:
            conn.execute("UPDATE items SET qty = ? WHERE id = ?", (max(qty, 0), item_id))
        filled = fill_short_orders(item_id)
    return filled


def list_items() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM items ORDER BY name").fetchall()  # word list included
    return [_row(r) for r in rows]


def get_item(item_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    return _row(row) if row else None


def add_stock(item_id: int, qty: float) -> list[dict]:
    """Add stock, then fill waiting (short) orders first come, first served."""
    with connect() as conn:
        conn.execute("UPDATE items SET qty = qty + ?, active = 1 WHERE id = ?", (qty, item_id))
    return fill_short_orders(item_id)


def fill_short_orders(item_id: int) -> list[dict]:
    filled = []
    with connect() as conn:
        free = conn.execute("SELECT qty FROM items WHERE id = ?", (item_id,)).fetchone()["qty"]
        lines = conn.execute(
            "SELECT l.id, l.order_id, l.qty, l.reserved, p.name AS customer "
            "FROM order_lines l JOIN orders o ON o.id = l.order_id "
            "JOIN people p ON p.id = o.person_id "
            "WHERE l.item_id = ? AND o.status = 'pending' AND l.reserved < l.qty "
            "ORDER BY o.id", (item_id,)).fetchall()
        for line in lines:
            if free <= 0:
                break
            take = min(free, line["qty"] - line["reserved"])
            free -= take
            conn.execute("UPDATE order_lines SET reserved = reserved + ? WHERE id = ?",
                         (take, line["id"]))
            filled.append({"order_id": line["order_id"], "customer": line["customer"],
                           "qty": take, "complete": line["reserved"] + take >= line["qty"]})
        conn.execute("UPDATE items SET qty = ? WHERE id = ?", (free, item_id))
    return filled


# ------------------------------------------------------------------ orders

def create_order(person_id: int, lines: list[dict], source: str, on_credit: bool,
                 spoken: str) -> int:
    """lines: [{item_id, qty}]. Reserves what is in stock right now."""
    with connect() as conn:
        order_id = conn.execute(
            "INSERT INTO orders (person_id, source, on_credit, spoken_text, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (person_id, source, int(on_credit), spoken[:300], now())).lastrowid
        for line in lines:
            free = conn.execute("SELECT qty FROM items WHERE id = ?",
                                (line["item_id"],)).fetchone()["qty"]
            reserved = max(0.0, min(free, line["qty"]))
            conn.execute("UPDATE items SET active = 1 WHERE id = ?", (line["item_id"],))
            conn.execute("INSERT INTO order_lines (order_id, item_id, qty, reserved) "
                         "VALUES (?, ?, ?, ?)", (order_id, line["item_id"], line["qty"], reserved))
            conn.execute("UPDATE items SET qty = qty - ? WHERE id = ?", (reserved, line["item_id"]))
    return order_id


def _order_lines(conn, order_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT l.item_id, l.qty, l.reserved, i.name, i.unit, i.price FROM order_lines l "
        "JOIN items i ON i.id = l.item_id WHERE l.order_id = ? ORDER BY l.id",
        (order_id,)).fetchall()
    return [dict(r) for r in rows]


def list_orders(status: str = "pending", limit: int = 30) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT o.*, p.name AS customer FROM orders o JOIN people p ON p.id = o.person_id "
            "WHERE o.status = ? ORDER BY o.id DESC LIMIT ?", (status, limit)).fetchall()
        out = []
        for r in rows:
            order = dict(r)
            order["lines"] = _order_lines(conn, r["id"])
            out.append(order)
    return out


def get_order(order_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT o.*, p.name AS customer FROM orders o JOIN people p ON p.id = o.person_id "
            "WHERE o.id = ?", (order_id,)).fetchone()
        if row is None:
            return None
        order = dict(row)
        order["lines"] = _order_lines(conn, order_id)
    return order


def latest_pending_order(person_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT id FROM orders WHERE person_id = ? AND status = 'pending' "
                           "ORDER BY id DESC LIMIT 1", (person_id,)).fetchone()
    return get_order(row["id"]) if row else None


def deliver_order(order_id: int) -> dict:
    """Mark delivered. What was short moves to a new pending order. Returns bill info."""
    order = get_order(order_id)
    bill = sum(round(l["reserved"] * l["price"]) for l in order["lines"])
    short = [{"item_id": l["item_id"], "qty": l["qty"] - l["reserved"]}
             for l in order["lines"] if l["reserved"] < l["qty"]]
    with connect() as conn:
        conn.execute("UPDATE orders SET status = 'delivered', closed_at = ? WHERE id = ?",
                     (now(), order_id))
        new_id = None
        if short:
            new_id = conn.execute(
                "INSERT INTO orders (person_id, source, on_credit, spoken_text, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (order["person_id"], order["source"], order["on_credit"],
                 "baaki maal (pichle order se)", now())).lastrowid
            for s in short:
                conn.execute("INSERT INTO order_lines (order_id, item_id, qty, reserved) "
                             "VALUES (?, ?, ?, 0)", (new_id, s["item_id"], s["qty"]))
    return {"order": order, "bill": bill, "backorder_id": new_id}


def cancel_order(order_id: int) -> dict:
    order = get_order(order_id)
    with connect() as conn:
        for l in order["lines"]:
            conn.execute("UPDATE items SET qty = qty + ? WHERE id = ?", (l["reserved"], l["item_id"]))
        conn.execute("UPDATE orders SET status = 'cancelled', closed_at = ? WHERE id = ?",
                     (now(), order_id))
    for l in order["lines"]:
        fill_short_orders(l["item_id"])  # freed stock can fill someone else's order
    return order


# ------------------------------------------------------------------ suppliers

def list_suppliers() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM suppliers ORDER BY name").fetchall()
    return [_row(r) for r in rows]


def get_supplier(supplier_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM suppliers WHERE id = ?", (supplier_id,)).fetchone()
    return _row(row) if row else None


def add_supplier(name: str) -> int:
    with connect() as conn:
        return conn.execute("INSERT INTO suppliers (name) VALUES (?)", (name.strip(),)).lastrowid


def create_promise(supplier_id: int, item_id: int | None, qty: float, due: dt.date | None,
                   spoken: str) -> int:
    with connect() as conn:
        if item_id:
            conn.execute("UPDATE items SET active = 1 WHERE id = ?", (item_id,))
        return conn.execute(
            "INSERT INTO promises (supplier_id, item_id, qty, due_date, spoken_text, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (supplier_id, item_id, qty, due.isoformat() if due else None, spoken[:300], now())
        ).lastrowid


def list_promises(status: str = "pending") -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT pr.*, s.name AS supplier, s.phone AS supplier_phone, i.name AS item, "
            "i.unit AS unit FROM promises pr JOIN suppliers s ON s.id = pr.supplier_id "
            "LEFT JOIN items i ON i.id = pr.item_id WHERE pr.status = ? "
            "ORDER BY pr.due_date IS NULL, pr.due_date, pr.id", (status,)).fetchall()
    return [dict(r) for r in rows]


def get_promise(promise_id: int) -> dict | None:
    return next((p for p in list_promises("pending") + list_promises("received")
                 if p["id"] == promise_id), None)


def receive_promise(promise_id: int, qty: float | None = None) -> dict:
    promise = get_promise(promise_id)
    with connect() as conn:
        conn.execute("UPDATE promises SET status = 'received', received_at = ? WHERE id = ?",
                     (now(), promise_id))
    filled = []
    got = qty if qty is not None else promise["qty"]
    if promise["item_id"] and got:
        filled = add_stock(promise["item_id"], got)
    return {"promise": promise, "qty": got, "filled": filled}


# ------------------------------------------------------------------ today

def today_numbers() -> dict:
    day = dt.date.today().isoformat()
    with connect() as conn:
        def one(sql):
            return conn.execute(sql, (day + "%",)).fetchone()[0] or 0
        return {
            "orders_today": one("SELECT COUNT(*) FROM orders WHERE created_at LIKE ?"),
            "collected_today": one("SELECT SUM(amount) FROM entries WHERE kind='payment' "
                                   "AND undone=0 AND created_at LIKE ?"),
            "credit_today": one("SELECT SUM(amount) FROM entries WHERE kind='credit' "
                                "AND undone=0 AND created_at LIKE ?"),
        }


# ------------------------------------------------------------------ demo data

CATALOG = [
    # name, spoken names (Hindi and English), unit, low-stock level, usual rate (owner can edit)
    ("Cheeni", ["cheeni", "chini", "sugar", "shakkar", "चीनी", "शक्कर"], "kg", 10, 44),
    ("Chawal", ["chawal", "rice", "चावल"], "kg", 20, 52),
    ("Atta", ["atta", "aata", "flour", "आटा"], "kg", 20, 34),
    ("Maida", ["maida", "मैदा"], "kg", 5, 40),
    ("Besan", ["besan", "बेसन"], "kg", 5, 90),
    ("Suji", ["suji", "sooji", "rava", "सूजी"], "kg", 5, 45),
    ("Poha", ["poha", "पोहा"], "kg", 5, 60),
    ("Tata Namak", ["namak", "salt", "tata namak", "नमक"], "packet", 10, 28),
    ("Parle-G", ["parle", "parle g", "parleg", "पारले"], "packet", 24, 10),
    ("Maggi", ["maggi", "मैगी"], "packet", 24, 14),
    ("Sarson Tel", ["tel", "oil", "sarson tel", "sarso tel", "तेल"], "litre", 10, 160),
    ("Refined Tel", ["refined", "refined tel", "refined oil", "रिफाइंड"], "litre", 10, 140),
    ("Ghee", ["ghee", "घी"], "litre", 3, 600),
    ("Toor Dal", ["dal", "daal", "toor dal", "arhar", "दाल"], "kg", 10, 130),
    ("Moong Dal", ["moong", "moong dal", "मूंग"], "kg", 5, 120),
    ("Chana Dal", ["chana dal", "chana", "चना"], "kg", 5, 90),
    ("Rajma", ["rajma", "राजमा"], "kg", 5, 140),
    ("Chai Patti", ["chai patti", "chai", "tea", "चाय", "चायपत्ती"], "packet", 8, 110),
    ("Haldi", ["haldi", "turmeric", "हल्दी"], "packet", 5, 30),
    ("Lal Mirch", ["mirch", "lal mirch", "chilli", "मिर्च"], "packet", 5, 35),
    ("Dhaniya", ["dhaniya", "dhania", "coriander", "धनिया"], "packet", 5, 30),
    ("Jeera", ["jeera", "zeera", "cumin", "जीरा"], "packet", 5, 60),
    ("Doodh", ["doodh", "dudh", "milk", "दूध"], "litre", 10, 66),
    ("Dahi", ["dahi", "curd", "दही"], "packet", 5, 35),
    ("Anda", ["anda", "ande", "egg", "eggs", "अंडा", "अंडे"], "piece", 30, 7),
    ("Bread", ["bread", "pav", "ब्रेड"], "packet", 5, 45),
    ("Sabun", ["sabun", "soap", "साबुन"], "piece", 24, 35),
    ("Surf", ["surf", "detergent", "washing powder", "सर्फ"], "packet", 6, 120),
    ("Colgate", ["colgate", "toothpaste", "manjan", "कोलगेट"], "piece", 6, 95),
    ("Machis", ["machis", "matchbox", "माचिस"], "packet", 10, 10),
    ("Ajwain", ["ajwain", "ajvain", "ajavaain", "ajwaain", "carom", "अजवाइन", "अजवायन"], "packet", 5, 25),
    ("Yippee", ["yippee", "yipee", "yippie", "yipiiee", "यिप्पी", "यिप्पे"], "packet", 24, 15),
    ("Kurkure", ["kurkure", "kurkurey", "कुरकुरे"], "packet", 20, 20),
    ("Lays", ["lays", "lay's", "लेज़", "लेस"], "packet", 20, 20),
    ("Hing", ["hing", "heeng", "asafoetida", "हींग"], "packet", 5, 50),
    ("Rai", ["rai", "sarson dana", "mustard seeds", "राई"], "packet", 5, 25),
    ("Saunf", ["saunf", "sounf", "fennel", "सौंफ"], "packet", 5, 40),
    ("Elaichi", ["elaichi", "ilaichi", "cardamom", "इलायची"], "packet", 5, 60),
    ("Garam Masala", ["garam masala", "गरम मसाला"], "packet", 5, 60),
    ("Shampoo", ["shampoo", "शैम्पू"], "packet", 20, 2),
]
DEMO_STOCK = {"Cheeni": 15, "Chawal": 60, "Atta": 40, "Tata Namak": 30, "Parle-G": 80, "Maggi": 8,
              "Sarson Tel": 25, "Toor Dal": 18, "Chai Patti": 20, "Sabun": 48}
SUPPLIERS = [("Gupta Traders", ["gupta", "gupta ji"]), ("Bansal Agencies", ["bansal"]),
             ("Jain Oil Mill", ["jain", "jain ji"])]


def seed() -> None:
    """Demo shop: some stock, three suppliers with promises, two open orders."""
    t = dt.date.today()
    with connect() as conn:
        for name, qty in DEMO_STOCK.items():
            conn.execute("UPDATE items SET qty = ?, active = 1 WHERE name = ?", (qty, name))
        for name, aliases in SUPPLIERS:
            conn.execute("INSERT INTO suppliers (name, aliases) VALUES (?, ?)",
                         (name, json.dumps(aliases)))
        ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM items")}
        sup = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM suppliers")}
        promises = [("Gupta Traders", "Cheeni", 100, 2), ("Bansal Agencies", "Maggi", 48, 0),
                    ("Jain Oil Mill", "Sarson Tel", 20, -2)]
        for s, item, qty, days in promises:
            conn.execute("INSERT INTO promises (supplier_id, item_id, qty, due_date, spoken_text, "
                         "created_at) VALUES (?, ?, ?, ?, 'demo data', ?)",
                         (sup[s], ids[item], qty, (t + dt.timedelta(days=days)).isoformat(), now()))
    people = {r["name"]: r["id"] for r in _people()}
    if "Ramesh Traders" in people:
        create_order(people["Ramesh Traders"], [{"item_id": ids["Atta"], "qty": 10},
                                                {"item_id": ids["Chai Patti"], "qty": 5}],
                     "whatsapp", True, "demo data")
    if "Mohan" in people:
        create_order(people["Mohan"], [{"item_id": ids["Maggi"], "qty": 12}], "voice", False,
                     "demo data")


def _people():
    with connect() as conn:
        return conn.execute("SELECT id, name FROM people").fetchall()


def wipe() -> None:
    """Delete shop data (call before db.reset_demo, since orders point at people)."""
    with connect() as conn:
        conn.executescript("DELETE FROM order_lines; DELETE FROM orders; DELETE FROM promises; "
                           "DELETE FROM suppliers; DELETE FROM items;")
    seed_catalog()

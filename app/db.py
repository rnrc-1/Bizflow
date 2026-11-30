"""SQLite storage for the khata.

Tables:
  people     - everyone with a khata (name, spoken aliases, phone, due date)
  entries    - every credit given (udhaar) and every payment received
  reminders  - reminder drafts and whether they were sent or skipped
  activity   - the "Abhi abhi" feed on the home screen
  settings   - shop name and UPI ID used in reminders

A person's balance is never stored. It is always worked out from entries:
credits minus payments, ignoring entries that were undone.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    aliases     TEXT NOT NULL DEFAULT '[]',
    phone       TEXT NOT NULL DEFAULT '',
    due_date    TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id   INTEGER NOT NULL REFERENCES people(id),
    kind        TEXT NOT NULL CHECK (kind IN ('credit', 'payment')),
    amount      INTEGER NOT NULL CHECK (amount > 0),
    spoken_text TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    undone      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reminders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id   INTEGER NOT NULL REFERENCES people(id),
    message     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'draft',
    created_at  TEXT NOT NULL,
    sent_at     TEXT
);
CREATE TABLE IF NOT EXISTS activity (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    text        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {"shop_name": "", "upi_id": "", "owner_name": "", "language": "", "onboarded": ""}
LANGUAGES = {"hi": "हिंदी", "hinglish": "Hinglish", "en": "English"}

BALANCE_SQL = """
SELECT p.id, p.name, p.aliases, p.phone, p.due_date,
       COALESCE(SUM(CASE WHEN e.kind = 'credit' THEN e.amount
                         WHEN e.kind = 'payment' THEN -e.amount END), 0) AS balance,
       MAX(e.created_at) AS last_entry_at
FROM people p
LEFT JOIN entries e ON e.person_id = p.id AND e.undone = 0
"""


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def today() -> dt.date:
    return dt.date.today()


@contextmanager
def connect():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Create the tables. A new shop starts empty; the owner sets it up on first open."""
    with connect() as conn:
        conn.executescript(SCHEMA)


def _person_row(row: sqlite3.Row) -> dict:
    person = dict(row)
    person["aliases"] = json.loads(person.get("aliases") or "[]")
    return person


# ---------------------------------------------------------------- people

def list_people() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(BALANCE_SQL + " GROUP BY p.id ORDER BY p.name").fetchall()
    return [_person_row(r) for r in rows]


def get_person(person_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(BALANCE_SQL + " WHERE p.id = ? GROUP BY p.id", (person_id,)).fetchone()
        if row is None:
            return None
        person = _person_row(row)
        entries = conn.execute(
            "SELECT id, kind, amount, spoken_text, created_at, undone FROM entries "
            "WHERE person_id = ? ORDER BY id DESC LIMIT 50",
            (person_id,),
        ).fetchall()
        last_sent = conn.execute(
            "SELECT sent_at FROM reminders WHERE person_id = ? AND status = 'sent' "
            "ORDER BY sent_at DESC LIMIT 1",
            (person_id,),
        ).fetchone()
    person["entries"] = [dict(e) for e in entries]
    person["last_reminder_at"] = last_sent["sent_at"] if last_sent else None
    return person


def add_person(name: str) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO people (name, created_at) VALUES (?, ?)", (name.strip(), now())
        )
        return cur.lastrowid


def add_alias(person_id: int, alias: str) -> None:
    """Remember a spoken form of a name, so a mishearing is fixed for next time."""
    alias = alias.strip().lower()
    if not alias:
        return
    with connect() as conn:
        row = conn.execute("SELECT aliases FROM people WHERE id = ?", (person_id,)).fetchone()
        if row is None:
            return
        aliases = json.loads(row["aliases"] or "[]")
        if alias not in aliases:
            aliases.append(alias)
            conn.execute(
                "UPDATE people SET aliases = ? WHERE id = ?", (json.dumps(aliases), person_id)
            )


def set_phone(person_id: int, phone: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE people SET phone = ? WHERE id = ?", (phone.strip(), person_id))


def set_due_date(person_id: int, due: dt.date | None) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE people SET due_date = ? WHERE id = ?",
            (due.isoformat() if due else None, person_id),
        )


# ---------------------------------------------------------------- entries

def add_entry(person_id: int, kind: str, amount: int, spoken_text: str = "",
              due: dt.date | None = None) -> dict:
    """Save a credit or payment and return the person's new balance."""
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO entries (person_id, kind, amount, spoken_text, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (person_id, kind, int(amount), spoken_text[:300], now()),
        )
        entry_id = cur.lastrowid
        if kind == "credit" and due:
            conn.execute(
                "UPDATE people SET due_date = ? WHERE id = ?", (due.isoformat(), person_id)
            )
    person = get_person(person_id)
    if kind == "payment" and person["balance"] <= 0 and person["due_date"]:
        set_due_date(person_id, None)  # fully paid, nothing is due any more
        person["due_date"] = None
    return {"entry_id": entry_id, "person": person}


def undo_last() -> dict | None:
    """Mark the most recent entry as undone. Returns what was undone."""
    with connect() as conn:
        row = conn.execute(
            "SELECT e.id, e.kind, e.amount, e.person_id, p.name FROM entries e "
            "JOIN people p ON p.id = e.person_id WHERE e.undone = 0 "
            "ORDER BY e.id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE entries SET undone = 1 WHERE id = ?", (row["id"],))
    undone = dict(row)
    undone["person"] = get_person(row["person_id"])
    return undone


# ---------------------------------------------------------------- reminders

def create_reminder(person_id: int, message: str) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO reminders (person_id, message, created_at) VALUES (?, ?, ?)",
            (person_id, message, now()),
        )
        return cur.lastrowid


def update_reminder(reminder_id: int, status: str, message: str | None = None) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT r.id, r.person_id, p.name FROM reminders r "
            "JOIN people p ON p.id = r.person_id WHERE r.id = ?",
            (reminder_id,),
        ).fetchone()
        if row is None:
            return None
        if message:
            conn.execute("UPDATE reminders SET message = ? WHERE id = ?", (message, reminder_id))
        conn.execute(
            "UPDATE reminders SET status = ?, sent_at = ? WHERE id = ?",
            (status, now() if status == "sent" else None, reminder_id),
        )
    return dict(row)


# ---------------------------------------------------------------- activity feed

def log(kind: str, text: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO activity (kind, text, created_at) VALUES (?, ?, ?)", (kind, text, now())
        )


def feed(limit: int = 8) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT kind, text, created_at FROM activity ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- settings

def get_settings() -> dict:
    with connect() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    settings = dict(DEFAULT_SETTINGS)
    settings.update({r["key"]: r["value"] for r in rows})
    return settings


def save_settings(**values: str) -> dict:
    with connect() as conn:
        for key, value in values.items():
            if key in DEFAULT_SETTINGS and value is not None:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value.strip()),
                )
    return get_settings()


# ---------------------------------------------------------------- demo data

def seed_demo() -> None:
    """Fill an empty khata with a few realistic accounts so the demo works at once.

    Dates are relative to today, so one account is always overdue and the
    rest are due soon, whenever the app is started.
    """
    t = today()

    def ago(days: int) -> str:
        return (dt.datetime.now() - dt.timedelta(days=days)).isoformat(timespec="seconds")

    people = [
        # name, due date (days from today), entries: (kind, amount, days ago)
        ("Ramesh Traders", 6, [("credit", 12500, 12), ("payment", 2500, 5)]),
        ("Mohan", 16, [("credit", 5000, 10)]),
        ("Rakesh Sharma", -4, [("credit", 3000, 25), ("payment", 1000, 15)]),
        ("Vinod Sharma", 21, [("credit", 1500, 3)]),
        ("Sunil", None, []),
    ]
    with connect() as conn:
        for name, due_in, entries in people:
            due = (t + dt.timedelta(days=due_in)).isoformat() if due_in is not None else None
            pid = conn.execute(
                "INSERT INTO people (name, due_date, created_at) VALUES (?, ?, ?)",
                (name, due, ago(30)),
            ).lastrowid
            for kind, amount, days in entries:
                conn.execute(
                    "INSERT INTO entries (person_id, kind, amount, spoken_text, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (pid, kind, amount, "demo data", ago(days)),
                )
        conn.execute(
            "INSERT INTO activity (kind, text, created_at) VALUES (?, ?, ?)",
            ("info", "Demo dukaan ready. Mic dabaiye aur boliye.", now()),
        )


def wipe_khata(keep_settings: bool = True) -> None:
    with connect() as conn:
        conn.executescript(
            "DELETE FROM reminders; DELETE FROM entries; DELETE FROM activity; DELETE FROM people;")
        if not keep_settings:
            conn.execute("DELETE FROM settings")


def reset_demo() -> None:
    """Demo data for a quick look. Keeps the owner's name and language."""
    wipe_khata()
    seed_demo()
    settings = get_settings()
    save_settings(shop_name=settings["shop_name"] or "Agarwal Traders",
                  upi_id=settings["upi_id"] or "bizflow.demo@upi", onboarded="1")

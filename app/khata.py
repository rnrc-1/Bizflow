"""The core flow: what the owner said -> a reply, a question, or a card to confirm.

Nothing that changes money is saved straight from speech. Credits, payments
and date changes always come back as a confirmation card first; the entry
is written only when the owner says "haan" or taps the button.
"""
from __future__ import annotations

import datetime as dt

from . import config, db, llm, multi, ops, parser, replies, sarvam, store

BIG_AMOUNT = 10_000  # needs a tap, a spoken "haan" isn't enough
SURE_NAME = 0.86     # below this, the name is shown in yellow on the card
REMINDER_GAP_DAYS = 3


def _resp(kind: str, said: dict, **extra) -> dict:
    return {"type": kind, "reply_text": said["text"], "reply_speech": said["speech"], **extra}


def _people() -> list[dict]:
    return db.list_people()


def _resolve(name: str | None, person_id: int | None, people: list[dict]):
    """Return (person, score, candidates)."""
    if person_id:
        for person in people:
            if person["id"] == person_id:
                return person, 1.0, []
        return None, 0.0, []
    if not name:
        return None, 0.0, []
    return parser.match_person(name, people)


def _choices(candidates: list[dict]) -> list[dict]:
    return [{"person_id": c["id"], "label": c["name"]} for c in candidates]


def _merge_pending(pending: dict, parsed: parser.Parsed) -> parser.Parsed | None:
    """Fill in what BiZFlow asked for ("Kitne rupaye?") from the next answer."""
    # A full new command overrides the old question.
    if parsed.intent in ("credit", "payment") and parsed.name and parsed.amount:
        return None
    if parsed.intent in ("list_dues", "undo", "change_due"):
        return None
    missing = pending.get("missing")
    merged = parser.Parsed(
        pending.get("intent", "unknown"),
        name=pending.get("name"),
        amount=pending.get("amount"),
        due_date=replies.to_date(pending.get("due_date")),
        confidence=0.8,
        cues=["answer to question"],
    )
    if missing == "amount":
        if parsed.amount is None:
            return None
        merged.amount, merged.amount_risky = parsed.amount, parsed.amount_risky
        merged.due_date = merged.due_date or parsed.due_date
    elif missing == "name":
        merged.name = parsed.name or None
        if not merged.name:
            return None
    else:
        return None
    return merged


TAB_HINTS = {
    "orders": ('Order aise boliye: "Sunil ka order, 2 packet maggi aur 1 kilo cheeni".',
               'Order ऐसे बोलिए: सुनील का order, 2 पैकेट मैगी और 1 किलो चीनी।'),
    "stock": ('Stock aise boliye: "20 packet Yippee aa gaya, 15 rupaye wala".',
              'Stock ऐसे बोलिए: 20 पैकेट Yippee आ गया, 15 रुपये वाला।'),
    "suppliers": ('Supplier ki baat aise boliye: "Gupta ji 2 bottle Harpic kal bhejenge".',
                  'Supplier की बात ऐसे बोलिए: गुप्ता जी 2 बोतल हार्पिक कल भेजेंगे।'),
}


async def handle_command(text: str, stt_confidence: float | None = None,
                         pending: dict | None = None, person_id: int | None = None,
                         direction: str | None = None, learn: bool = False,
                         tab: str | None = None) -> dict:
    """Run a command; if nothing was understood, the hint fits the screen the owner is on."""
    if not pending and person_id is None and not direction and text:
        parts = multi.split(text)
        if parts:
            many = await _handle_many(parts, text, stt_confidence, tab)
            if many:
                return many
    res = await _handle_command(text, stt_confidence, pending, person_id, direction, learn, tab)
    if res.get("type") == "retry" and tab in TAB_HINTS and res.get("reply_text") == replies.UNKNOWN["text"]:
        hint, hint_hi = TAB_HINTS[tab]
        res["reply_text"], res["reply_speech"] = f"Samajh nahi aaya. {hint}", f"समझ नहीं आया। {hint_hi}"
    return res


async def _handle_many(parts: list[tuple[str, str]], text: str, stt_confidence, tab) -> dict | None:
    """Several people in one sentence: one part each, shown on one card, saved together."""
    tail = multi.shared_tail(text)
    results = []
    for person, part in parts:
        # "Gupta 20 Bisleri aur Bansal 50 Maggi kal bhejenge": the first part borrows the verb
        if tail and not multi.has_own_verb(part):
            part = f"{part} {tail}"
        res = await _handle_command(part, stt_confidence, None, None, None, False, tab)
        results.append((person, part, res))
    confirms = [(p, r) for p, _, r in results if r.get("type") == "confirm"]
    answers = [(p, r) for p, _, r in results if r.get("type") == "answer"]
    if not confirms and len(answers) == len(results):
        return {"type": "answer", "engine": "rules",
                "reply_text": " ".join(r["reply_text"] for _, r in answers),
                "reply_speech": " ".join(r["reply_speech"] for _, r in answers)}
    if not confirms:
        return None
    notes = [f"{p}: {r['reply_text']}" for p, _, r in results if r.get("type") != "confirm"]
    groups = [dict(r["card"], say=multi.without_question(r["reply_text"])) for _, r in confirms]
    said = " ".join(multi.without_question(r["reply_text"]) for _, r in confirms)
    said_hi = " ".join(multi.without_question(r["reply_speech"]) for _, r in confirms)
    n = len(confirms)
    reply = f"{n} alag kaam: {said} Sab save karun?"
    speech = f"{n} अलग काम। {said_hi} सब सेव करूँ?"
    if notes:
        reply += " (" + " ".join(notes) + ")"
    card = {"direction": "BATCH", "title": f"{n} alag kaam", "groups": groups, "notes": notes,
            "person": "", "lines": [], "rows": [], "flags": {}, "headline": f"{n} kaam"}
    action = {"kind": "batch", "spoken_text": text, "actions": [r["action"] for _, r in confirms]}
    return {"type": "confirm", "engine": "rules", "reply_text": reply, "reply_speech": speech,
            "card": card, "action": action}


async def _handle_command(text: str, stt_confidence: float | None = None,
                         pending: dict | None = None, person_id: int | None = None,
                         direction: str | None = None, learn: bool = False,
                         tab: str | None = None) -> dict:
    today = dt.date.today()
    text = (text or "").strip()[:500]
    people = _people()
    # Orders, stock, suppliers and the daily briefing are tried first.
    if not pending and not direction and text:
        shop_reply = await ops.handle(text, people, person_id, tab)
        if shop_reply:
            return shop_reply
    parsed = parser.parse(text, today)
    engine = "rules"

    if pending:
        merged = _merge_pending(pending, parsed)
        if merged:
            parsed = merged
            person_id = person_id or pending.get("person_id")
    if direction in ("credit", "payment"):
        parsed.intent = direction

    needs_help = parsed.intent in ("unknown", "unclear") or (
        parsed.intent in ("credit", "payment", "balance", "reminder")
        and not parsed.name and not person_id
    )
    if needs_help and llm.available() and text:
        better = await llm.extract(text, [p["name"] for p in people], today)
        if better and (parsed.intent in ("unknown", "unclear") or better.name):
            if better.amount is None:
                better.amount = parsed.amount
            parsed, engine = better, "llm"

    noisy = stt_confidence is not None and 0 < stt_confidence < 0.5
    intent = parsed.intent

    if intent == "empty" or (intent == "unknown" and (noisy or len(text) < 4)):
        return _resp("retry", replies.NOISE, engine=engine)
    if intent == "unknown":
        return _resp("retry", replies.UNKNOWN, engine=engine)
    if intent == "list_dues":
        rows = summary()["people"]
        return _resp("answer", replies.list_dues(rows), engine=engine, highlight="dues")
    if intent == "undo":
        return undo_last()

    person, score, candidates = _resolve(parsed.name, person_id, people)
    if candidates:
        names = [c["name"] for c in candidates]
        return _resp("choose", replies.choose_person(names), choices=_choices(candidates),
                     text=text, engine=engine)

    if intent == "balance":
        if not person and parsed.confidence <= 0.6:
            return _resp("retry", replies.NOISE, engine=engine)  # a stray word, not a question
        if not person:
            said = replies.not_found(parsed.name) if parsed.name else replies.ASK_NAME
            return _resp("answer" if parsed.name else "ask", said, engine=engine,
                         pending=None if parsed.name else {"intent": "balance", "missing": "name"})
        due = replies.to_date(person["due_date"])
        return _resp("answer", replies.balance_line(person["name"], person["balance"], due),
                     person_id=person["id"], engine=engine)

    if intent == "reminder":
        if not person:
            if parsed.name:
                return _resp("answer", replies.not_found(parsed.name), engine=engine)
            return _resp("ask", replies.ASK_REMINDER_NAME, engine=engine,
                         pending={"intent": "reminder", "missing": "name"})
        return await draft_reminder(person["id"])

    if intent == "change_due":
        if not person:
            return _resp("answer", replies.not_found(parsed.name or "Is"), engine=engine)
        action = {"kind": "change_due", "person_id": person["id"],
                  "due_date": parsed.due_date.isoformat(), "spoken_text": text}
        card = {"direction": "DATE", "title": "Nayi date", "person": person["name"],
                "amount": None, "due_text": replies.date_text(parsed.due_date),
                "flags": {}, "big": False}
        return _resp("confirm", replies.confirm_due(person["name"], parsed.due_date),
                     action=action, card=card, engine=engine)

    if intent == "unclear":
        if parsed.amount and (person or parsed.name):
            shown = person["name"] if person else parsed.name
            return _resp("direction", replies.ask_direction(shown, parsed.amount), text=text,
                         person_id=person["id"] if person else None, engine=engine)
        return _resp("retry", replies.UNKNOWN, engine=engine)

    # ---- credit or payment
    if parsed.amount is None:
        return _resp("ask", replies.ASK_AMOUNT, engine=engine, pending={
            "intent": intent, "missing": "amount", "name": parsed.name,
            "person_id": person["id"] if person else None,
            "due_date": parsed.due_date.isoformat() if parsed.due_date else None})
    if not person and not parsed.name:
        return _resp("ask", replies.ASK_NAME, engine=engine, pending={
            "intent": intent, "missing": "name", "amount": parsed.amount,
            "due_date": parsed.due_date.isoformat() if parsed.due_date else None})

    new_person = person is None
    name = person["name"] if person else parsed.name
    flags = {}
    if new_person:
        flags["person"] = "new"
    elif score < SURE_NAME:
        flags["person"] = "low"
    if parsed.amount_risky or noisy:
        flags["amount"] = "low"
    big = parsed.amount >= BIG_AMOUNT
    due = parsed.due_date if intent == "credit" else None

    said = (replies.confirm_credit(name, parsed.amount, due, new_person) if intent == "credit"
            else replies.confirm_payment(name, parsed.amount, new_person))
    if big:
        extra = replies.big_amount()
        said = {"text": said["text"] + extra["text"], "speech": said["speech"] + extra["speech"]}

    # Learn the spoken form when the name was a fuzzy match, or the owner picked
    # the right person by hand, so the same mishearing is fixed next time.
    alias = None
    if person and parsed.name and (learn or score < 0.95):
        if parser.name_key(parsed.name) != parser.name_key(person["name"]):
            alias = parsed.name
    action = {"kind": intent, "person_id": person["id"] if person else None,
              "new_person_name": name if new_person else None, "amount": parsed.amount,
              "due_date": due.isoformat() if due else None, "spoken_text": text,
              "learn_alias": alias}
    card = {"direction": "DIYA" if intent == "credit" else "MILA",
            "title": "Udhaar diya" if intent == "credit" else "Paisa mila",
            "person": name, "amount": parsed.amount, "amount_text": replies.inr(parsed.amount),
            "due_text": replies.date_text(due), "flags": flags, "big": big}
    return _resp("confirm", said, action=action, card=card, engine=engine,
                 confidence=round(parsed.confidence, 2))


def confirm(action: dict) -> dict:
    """Save a confirmed action. Returns what to say and the fresh home screen."""
    kind = action.get("kind")
    if kind == "batch":
        subs = action.get("actions") or []
        if not subs:
            raise ValueError("Nothing to save")
        done = [confirm(sub) for sub in subs]
        return {"type": "done", "reply_text": " ".join(d["reply_text"] for d in done),
                "reply_speech": " ".join(d["reply_speech"] for d in done),
                "person_id": next((d.get("person_id") for d in done if d.get("person_id")), None),
                "summary": summary()}
    if kind in ops.OPS_KINDS:
        return ops.confirm(action)
    person_id = action.get("person_id")
    spoken = str(action.get("spoken_text") or "")[:300]

    if not person_id:
        name = str(action.get("new_person_name") or "").strip()
        if not name:
            raise ValueError("No person given")
        person_id = db.add_person(name[:60])
        db.log("person", f"Naya khata: {name}")
    person = db.get_person(person_id)
    if person is None:
        raise ValueError("Person not found")

    if action.get("learn_alias"):
        db.add_alias(person_id, str(action["learn_alias"])[:60])

    if kind == "change_due":
        due = replies.to_date(action.get("due_date"))
        if not due:
            raise ValueError("No date given")
        db.set_due_date(person_id, due)
        db.log("date", f"{person['name']}: nayi date {replies.date_text(due)}")
        said = replies.saved_due(person["name"], due)
    elif kind in ("credit", "payment"):
        amount = int(action.get("amount") or 0)
        if amount <= 0 or amount > 10_000_000:
            raise ValueError("Amount looks wrong")
        due = replies.to_date(action.get("due_date")) if kind == "credit" else None
        saved = db.add_entry(person_id, kind, amount, spoken, due)
        person = saved["person"]
        new_due = replies.to_date(person["due_date"])
        if kind == "credit":
            db.log("credit", f"DIYA {replies.inr(amount)} · {person['name']}")
            said = replies.saved_credit(person["name"], person["balance"], new_due)
        else:
            db.log("payment", f"MILA {replies.inr(amount)} · {person['name']}")
            said = replies.saved_payment(person["name"], amount, person["balance"], new_due)
    else:
        raise ValueError("Unknown action")
    return _resp("done", said, person_id=person_id, summary=summary())


def undo_last() -> dict:
    undone = db.undo_last()
    if not undone:
        return _resp("answer", replies.NOTHING_TO_UNDO)
    db.log("undo", f"Hataya: {undone['name']} {replies.inr(undone['amount'])}")
    return _resp("done", replies.undone(undone["name"], undone["amount"], undone["kind"]),
                 person_id=undone["person_id"], summary=summary())


async def draft_reminder(person_id: int) -> dict:
    person = db.get_person(person_id)
    if not person:
        return _resp("answer", replies.not_found("Is"))
    if person["balance"] <= 0:
        return _resp("answer", replies.nothing_due(person["name"]), person_id=person_id)
    settings = db.get_settings()
    due = replies.to_date(person["due_date"])
    message = replies.reminder_message(person["name"], person["balance"], due,
                                       settings["shop_name"] or "hamari dukaan", settings["upi_id"])
    speech = replies.reminder_speech(person["name"], person["balance"], due,
                                     settings["shop_name"] or "hamari dukaan", settings["upi_id"])
    reminder_id = db.create_reminder(person_id, message)

    warning = None
    if person.get("last_reminder_at"):
        last = dt.datetime.fromisoformat(person["last_reminder_at"])
        days = (dt.datetime.now() - last).days
        if days < REMINDER_GAP_DAYS:
            when = "aaj hi" if days == 0 else f"{days} din pehle"
            warning = (f"{person['name']} ko {when} reminder gaya tha. Baar baar bhejne se "
                       f"rishta bigad sakta hai, thoda ruk sakte hain.")

    audio, audio_note = None, None
    if config.SARVAM_API_KEY:
        try:
            audio = await sarvam.synthesize(speech)
        except Exception as exc:  # network or API problem: still share the text
            audio_note = f"Voice note nahi ban paya ({exc.__class__.__name__}). Text bhej sakte hain."
    else:
        audio_note = ("SARVAM_API_KEY not set: voice note file can't be made. "
                      "Preview uses your browser's voice, and the reminder goes as text.")
    reminder = {
        "id": reminder_id, "person_id": person_id, "name": person["name"],
        "balance_text": replies.inr(person["balance"]), "due_text": replies.date_text(due),
        "message": message, "speech": speech, "audio": audio, "audio_note": audio_note,
        "wa_link": replies.whatsapp_link(person.get("phone", ""), message),
        "phone": person.get("phone", ""), "warning": warning,
    }
    return _resp("reminder", replies.reminder_ready(person["name"]), reminder=reminder,
                 person_id=person_id)


def mark_reminder(reminder_id: int, status: str, message: str | None = None) -> dict:
    row = db.update_reminder(reminder_id, status, message)
    if row is None:
        raise ValueError("Reminder not found")
    if status == "sent":
        db.log("reminder", f"Reminder bheja · {row['name']}")
    return {"ok": True, "summary": summary()}


def summary() -> dict:
    today = dt.date.today()
    rows, total, due_week, overdue = [], 0, 0, 0
    order = {"overdue": 0, "today": 1, "soon": 2, "later": 3, None: 4, "clear": 5, "advance": 6}
    for p in _people():
        balance = p["balance"]
        due = replies.to_date(p["due_date"])
        if balance > 0:
            status = replies.due_status(due, today)
            total += balance
            if due and (due - today).days <= 7:
                due_week += balance
            if status == "overdue":
                overdue += 1
        else:
            status = "clear" if balance == 0 else "advance"
        rows.append({
            "id": p["id"], "name": p["name"], "phone": p["phone"], "balance": balance,
            "balance_text": replies.inr(balance), "due_date": p["due_date"],
            "due_text": replies.date_text(due, today) if balance > 0 else "",
            "status": status,
        })
    rows.sort(key=lambda r: (order.get(r["status"], 4), -r["balance"], r["name"]))
    orders = []
    for o in store.list_orders("pending"):
        lines = [{"name": l["name"], "qty_text": store.fmt_qty(l["qty"], l["unit"]),
                  "short_text": store.fmt_qty(l["qty"] - l["reserved"], l["unit"])
                  if l["reserved"] < l["qty"] else "", "short": l["reserved"] < l["qty"]}
                 for l in o["lines"]]
        orders.append({"id": o["id"], "customer": o["customer"], "person_id": o["person_id"],
                       "source": o["source"], "on_credit": bool(o["on_credit"]),
                       "created_at": o["created_at"], "lines": lines,
                       "short": any(l["short"] for l in lines)})
    promises = store.list_promises()
    coming = {}
    for p in promises:
        coming.setdefault(p["item_id"], p)
    items = []
    for i in store.list_items():
        if not i.get("active"):
            continue   # word-list item the shop hasn't stocked yet
        c = coming.get(i["id"])
        items.append({"id": i["id"], "name": i["name"], "qty_text": store.fmt_qty(i["qty"], i["unit"]),
                      "qty": i["qty"], "low_level": i["low_level"],
                      "low": i["qty"] <= i["low_level"], "price": i["price"], "unit": i["unit"],
                      "coming": f"{c['supplier']} · {replies.date_text(replies.to_date(c['due_date'])) or 'jaldi'}"
                      if c else ""})
    items.sort(key=lambda i: (not i["low"], i["name"]))
    promise_rows = []
    for p in promises:
        d = replies.to_date(p["due_date"])
        promise_rows.append({"id": p["id"], "supplier": p["supplier"],
                             "goods": f"{store.fmt_qty(p['qty'], p['unit'] or 'packet')} {p['item'] or 'maal'}",
                             "due_text": replies.date_text(d, today) or "date nahi",
                             "status": replies.due_status(d, today) or "later"})
    return {
        "orders": orders, "items": items, "promises": promise_rows,
        "suppliers": [{"id": s["id"], "name": s["name"]} for s in store.list_suppliers()],
        "briefing": ops.briefing(),
        "shop": db.get_settings(), "today": today.isoformat(),
        "total": total, "total_text": replies.inr(total),
        "due_week": due_week, "due_week_text": replies.inr(due_week),
        "overdue": overdue, "people": rows, "feed": db.feed(),
    }

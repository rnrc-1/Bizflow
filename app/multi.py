"""One sentence, several people.

  "Gupta ji ke paas se 20 packet Bisleri. Aur Bansal ji ke paas se 50 packet Maggi."
  "Mohan ne 500 diye aur Sunil ko 300 udhaar diye"
  "Ramesh ka order 5 kilo atta, Suresh ka 2 packet maggi"

Each person gets their own part of the sentence, and each part goes through the
normal rules on its own. The owner then sees ONE card with a section per person and
confirms them together, so goods or money never land in the wrong person's name.

How a sentence is split:
  1. cut at full stops, commas and joining words (aur, and, phir, और ...)
  2. a piece without a person belongs to the piece before it ("... 20 kilo cheeni aur
     10 packet maggi" stays one person's order)
  3. a piece with a person but nothing else ("Gupta ji ne bola.") joins the next piece
  4. only if two or more DIFFERENT people remain is it treated as several commands
A person counts only if they are already known, or are spoken like a person
("Bansal ji", "Sunil ko", "Mohan ne"), so a date like "10 December tak" never splits.
"""
from __future__ import annotations

import re

from . import db, ops, parser, store
from .parser import Token, name_key

_SPLIT = re.compile(r"[.?!।;,]+|\s+(?:aur|and|phir|fir|tatha|also|plus|और|फिर|तथा)\s+", re.IGNORECASE)
PERSON_MARKERS = {"ji", "jee", "ko", "ne", "se", "ka", "ki", "ke", "sahab", "saheb", "bhai", "bhaiya",
                  "uncle", "aunty", "didi", "wale", "wala", "traders", "store", "agencies"}


def _person_in(piece: str, people: list[dict], items: list[dict]) -> str | None:
    toks = ops._tokens(piece)
    if not toks:
        return None
    _, used = ops.find_lines(toks, items, bare=True, people=people)
    name = ops._name(toks, used)
    if not name:
        return None
    if parser.match_person(name, people)[0]:
        return name
    # an unknown name must be said like a person: "Bansal ji", "Sunil ko", "Mohan ne"
    first = name.split()[0].lower()
    for i, t in enumerate(toks):
        if ops.wk(t.norm) == ops.wk(first) or t.norm == first:
            after = {x.norm for x in toks[i + 1:i + 1 + len(name.split()) + 1]}
            if after & PERSON_MARKERS:
                return name
    return None


_ASKING = {"kitna", "kitni", "kitne", "baaki", "balance", "hisaab", "kab", "kya", "due"}


def _has_content(piece: str, items: list[dict], people: list[dict]) -> bool:
    """Does this piece say something (a quantity, an item, a question) beyond a name?"""
    toks = ops._tokens(piece)
    if parser.find_numbers(toks) or {t.norm for t in toks} & _ASKING:
        return True
    lines, _ = ops.find_lines(toks, items, bare=True, people=people)
    return bool(lines)


def split(text: str) -> list[tuple[str, str]] | None:
    """Return [(person, part of the sentence)] when the sentence is about 2+ people, else None."""
    pieces = [p.strip() for p in _SPLIT.split(text or "") if p and p.strip()]
    if len(pieces) < 2:
        return None
    people = db.list_people() + store.list_suppliers()
    items = store.list_items()
    marked = [(_person_in(p, people, items), p) for p in pieces]

    groups: list[list] = []          # [person, text, has_content]
    carry = ""                        # a "Gupta ji ne bola." waiting for its content
    for person, piece in marked:
        content = _has_content(piece, items, people)
        if person and not content:
            carry = f"{carry} {piece}".strip()
            pending_person = person
            continue
        if not person and carry:
            person, piece = pending_person, f"{carry} {piece}"
            carry = ""
        elif person and carry:
            groups.append([pending_person, carry, False])
            carry = ""
        if person:
            groups.append([person, piece, content])
        elif groups:
            groups[-1][1] += f", {piece}"
            groups[-1][2] = groups[-1][2] or content
        else:
            groups.append([None, piece, content])
    if carry:
        if groups:
            groups[-1][1] += f", {carry}"
        else:
            return None

    # a leading piece with no person belongs to the first person ("20 kilo cheeni, Ramesh ka")
    if groups and groups[0][0] is None and len(groups) > 1:
        groups[1][1] = f"{groups[0][1]}, {groups[1][1]}"
        groups.pop(0)
    # the same person twice in a row is one part
    merged: list[list] = []
    for g in groups:
        if merged and g[0] and merged[-1][0] and name_key(g[0]) == name_key(merged[-1][0]):
            merged[-1][1] += f", {g[1]}"
        else:
            merged.append(g)
    distinct = {name_key(g[0]) for g in merged if g[0]}
    if len(distinct) < 2 or any(not g[0] for g in merged):
        return None
    return [(g[0], g[1]) for g in merged]


def shared_tail(text: str) -> str:
    """Words after the last quantity, which often belong to every part:
    "Gupta 20 Bisleri aur Bansal 50 Maggi KAL BHEJENGE" / "Mohan ne 500 aur Sunil ne 300 DIYE"."""
    toks = ops._tokens(text)
    spans = parser.find_numbers(toks)
    if not spans:
        return ""
    last = spans[-1].end
    items = store.list_items()
    lines, used = ops.find_lines(toks, items, bare=True)
    last = max([last] + [i + 1 for i in used])
    return " ".join(t.orig for t in toks[last:])


_VERB_WORDS = (parser.GIVE | parser.TAKE | parser.CREDIT_WORDS | parser.BALANCE_WORDS
               | {"jama", "wapas", "lautaye", "chukaye", "paid", "received"})


def has_own_verb(part: str) -> bool:
    """Does this part say what happened, or does it borrow the verb said at the end?"""
    for t in ops._tokens(part):
        k = ops.wk(t.norm)
        if (t.norm in _VERB_WORDS or k in ops.ORDER_WORDS or k in ops.STOCK_ADD or k in ops.ADD_WORDS
                or k in ops.CREDIT_WORDS or k in ops.ARRIVE or k in ops.GOT or k in ops.COMING
                or ops.is_coming(k) or ops.is_arrived(k) or ops.is_taking(k) or ops._is_verb(k)):
            return True
    return False


_ASK = re.compile(r"\s*[^.?!।]*\?\s*$")


def without_question(text: str) -> str:
    """'Gupta se 20 packet Bisleri. Yaad rakhun?' -> 'Gupta se 20 packet Bisleri.'"""
    return _ASK.sub("", text or "").strip()

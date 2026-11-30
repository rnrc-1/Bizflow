"""Shop operations by voice: orders, stock, suppliers and the daily briefing.

  "Ramesh Traders ka order likho, 20 kilo cheeni aur 10 packet Parle-G, udhaar pe"
      -> order card that checks stock BEFORE accepting ("Cheeni sirf 15 kilo hai")
  "Ramesh ka order deliver ho gaya"         -> delivered; udhaar orders go to the khata
  "Gupta ji ne bola 2 bori cheeni Thursday ko aayegi"  -> supplier promise with a date
  "Gupta ji ki cheeni aa gayi"              -> stock goes up, waiting orders are filled
  "Cheeni kitni hai?", "Kya khatam ho raha hai?", "Kaunse order pending hain?"
  "Aaj ka hisaab batao"                     -> the whole day in one spoken briefing

Like the khata, nothing is changed straight from speech: every change is a card
the owner confirms with "haan" or a tap.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from . import config, db, parser, replies, sarvam, store
from .parser import Token, extract_name, find_date, find_numbers, name_key, similarity, tokenize

OPS_KINDS = {"order", "deliver", "cancel_order", "stock_add", "promise", "arrival"}

UNIT_HI = {"kg": "किलो", "packet": "पैकेट", "litre": "लीटर", "piece": "पीस", "bottle": "बोतल", "box": "डब्बा"}
UNIT_WORD = {"kg": "kilo", "packet": "packet", "litre": "litre", "piece": "piece", "bottle": "bottle", "box": "dabba"}

# spoken unit -> canonical unit word
_UNIT_WORDS = {
    "kilo": ["kilo", "kg", "kgs", "kilogram", "kilos", "किलो"],
    "gram": ["gram", "grams", "gm", "ग्राम"],
    "bori": ["bori", "bora", "boriya", "बोरी", "बोरा"],
    "quintal": ["quintal", "kuntal", "क्विंटल"],
    "packet": ["packet", "packets", "pkt", "pack", "paket", "pouch", "पैकेट", "पैकेट्स"],
    "piece": ["piece", "pieces", "pcs", "pc", "nag", "नग", "पीस"],
    "darjan": ["darjan", "dozen", "दर्जन"],
    "peti": ["peti", "carton", "case", "dibba", "पेटी", "डिब्बा"],
    "litre": ["litre", "liter", "ltr", "litres", "लीटर"],
    "ml": ["ml"],
    "bottle": ["bottle", "bottles", "botal", "bottal", "बोतल"],
    "box": ["jar", "tin", "dabba", "dabbe", "box", "boxes", "डब्बा", "डब्बे", "जार"],
    "sachet": ["sachet", "pudiya", "puriya", "पुड़िया"],
    "bundle": ["bundle", "gaddi", "गड्डी"],
    "dozen_tray": ["tray", "crate", "ट्रे"],
}

def wk(word: str) -> str:
    """Sound key for one word, so spellings from Hindi and English speech match:
    बोला -> "bolaa" and "bola" -> "bola"; "aayegi", "aaegi", "aayegee" -> "aegi"."""
    key = name_key(word).replace(" ", "")
    return re.sub(r"(?<=[aeiou])i(?=[aeiou])", "", key)


def K(*words: str) -> frozenset:
    return frozenset(wk(w) for w in words)


# Hindi verbs by root + ending, not by listing every form.
_FUTURE = re.compile(r"^(.*?)(eg[ai]?|egi|eng[ei]?|engai|ung[ai]?|ong[ae]?|ogi|oge)$")
_PAST = re.compile(r"^(.*?)(i?a|i?e|i|ia|gai?a|gai|gae|gie|ge)$")
INCOMING_ROOTS = K("aa", "a", "bhej", "pahunch", "pahuch", "la", "laa", "de", "di", "dila", "bhijwa",
                   "bhejwa", "supply", "deliver")
ARRIVED_ROOTS = K("aa", "a", "pahunch", "pahuch", "mil", "utar", "utr", "aagay", "receiv")


def _root(key: str, pattern: re.Pattern) -> str | None:
    m = pattern.match(key)
    return m.group(1) if m and m.group(1) else None


def is_coming(key: str) -> bool:
    """Future of a verb of sending/arriving: aayega, bhejenge, pahunchayegi, de denge..."""
    root = _root(key, _FUTURE)
    return bool(root) and any(_root_in(r, INCOMING_ROOTS) for r in (root, root + "e", root.rstrip("aeiouy")))


def is_arrived(key: str) -> bool:
    """Past of a verb of arriving: aaya, aayi, pahuncha, mil gaya, utar gaye..."""
    root = _root(key, _PAST)
    return bool(root) and any(_root_in(r, ARRIVED_ROOTS) for r in (root, root.rstrip("aeiouy")))


UNIT_KEYS = {wk(v): unit for unit, vs in _UNIT_WORDS.items() for v in vs}

ARRIVE = K(*{"aa", "aaya", "aayi", "aaye", "pahuncha", "pahunchi", "pahunche", "received",
          "arrived", "utra", "utri", "utar", "aagaya", "aagayi"})
GOT = K(*{"mil", "mila", "mili", "mile"})
COMING = K(*{"aayega", "aayegi", "aayenge", "aaega", "aaegi", "aaenge", "bhejega", "bhejegi",
          "bhejenge", "dega", "degi", "denge", "will", "pahunchega", "pahunchegi", "aayegaa"})
DELIVER = K(*{"deliver", "delivered", "delivery", "pahuncha", "pahunch", "bhej", "bheja", "bheji",
           "de", "diya", "di", "gaya", "chala"})
CANCEL = K(*{"cancel", "radd", "cancelled"})
STOCK_Q = K(*{"kitna", "kitni", "kitne", "bacha", "bachi", "bache", "stock", "check", "hai"})
ADD_WORDS = K(*{"jodo", "joda", "jod", "daalo", "dalo", "add", "badhao"})
OPS_MASK = K(*{"order", "orders", "whatsapp", "maal", "saman", "samaan", "stock", "chahiye",
            "bhejna", "pe", "par", "aur", "bola", "boli", "bole", "keh", "kaha", "supplier"})

_DEV_MAP = {"ऑर्डर": "order", "आर्डर": "order", "ऑडर": "order", "डिलीवर": "deliver",
            "डिलीवरी": "delivery", "पहुंचा": "pahuncha", "पहुँचा": "pahuncha", "आएगी": "aayegi",
            "आएगा": "aayega", "आयेगी": "aayegi", "आयेगा": "aayega", "आ": "aa", "गई": "gayi",
            "स्टॉक": "stock", "खत्म": "khatam", "ख़त्म": "khatam", "बची": "bachi", "बचा": "bacha",
            "भेजेगा": "bhejega", "भेजेंगे": "bhejenge", "मंगाना": "mangana"}


@dataclass
class Line:
    item: dict              # a known item, or {"id": None, "new": True, ...} for a new one
    qty: float | None
    price: int | None = None   # "10 rupaye per packet"
    pos: int = 0               # where it was said, to attach a price to the right item


@dataclass
class Ops:
    intent: str
    name: str | None = None
    lines: list[Line] = field(default_factory=list)
    due: dt.date | None = None
    on_credit: bool = False
    source: str = "voice"


# ================================================================ parsing

def _tokens(text: str) -> list[Token]:
    toks = tokenize(text)
    for t in toks:
        if t.orig in _DEV_MAP:
            t.norm = _DEV_MAP[t.orig]
    # "do kilo", "aadha kilo", "paav kilo": small amounts count when a unit follows
    small = {"do": "2", "ek": "1", "aadha": "0.5", "adha": "0.5", "aadhi": "0.5", "paav": "0.25",
             "pav": "0.25", "आधा": "0.5", "पाव": "0.25"}
    for i, t in enumerate(toks[:-1]):
        key = t.orig if t.orig in small else t.norm
        if key in small and wk(toks[i + 1].norm) in UNIT_KEYS:
            t.norm = small[key]
    return toks


def _unit(tok: Token) -> str | None:
    return UNIT_KEYS.get(wk(tok.norm))


def _item_keys(items: list[dict]) -> list[tuple[str, int, dict]]:
    keys = []
    for item in items:
        for alias in {item["name"].lower(), *item["aliases"]}:
            k = name_key(alias)
            if k:
                keys.append((k, len(k.split()), item))
    return keys


def _item_mentions(toks: list[Token], items: list[dict], people: list[dict] | None = None):
    keys = _item_keys(items)
    found, used = [], set()
    person_keys = {name_key(a) for p in (people or []) for a in [p["name"], *p.get("aliases", [])]}
    person_words = {w for k in person_keys for w in k.split()}
    for i in range(len(toks)):
        if i in used:
            continue
        for n in (2, 1):
            if i + n > len(toks):
                continue
            phrase = name_key(" ".join(t.norm for t in toks[i:i + n]))
            if not phrase or (phrase in person_keys or (n == 1 and phrase in person_words)) and not any(
                    phrase == k for k, _, _ in keys):
                continue
            best = None
            for k, words, item in keys:
                if words != n:
                    continue
                close = len(k) > 4 and phrase[:1] == k[:1] and abs(len(phrase) - len(k)) <= 2
                score = 1.0 if phrase == k else (similarity(phrase, k) if close else 0)
                # same consonants, only vowels differ: "maggie"/"maggi", "bisleri"/"bislery"
                if not score and len(k) >= 4 and len(phrase) >= 4 and _skeleton(phrase) == _skeleton(k) \
                        and len(_skeleton(k)) >= 2:
                    score = 0.9
                need = 0.8 if len(k) >= 6 else 0.85      # "harpik" ~ "harpic", "yipiie" ~ "yippee"
                if score >= need and (best is None or score > best[0]):
                    best = (score, item)
            if best:
                found.append((i, i + n, best[1]))
                used.update(range(i, i + n))
                break
    return found


def _factor(unit: str | None, item: dict) -> float:
    if unit is None:
        return 1
    if item["unit"] == "kg":
        return {"gram": 0.001, "bori": 50, "quintal": 100}.get(unit, 1)
    if item["unit"] == "litre":
        return {"ml": 0.001, "peti": item["case_size"]}.get(unit, 1)
    return {"darjan": 12, "peti": item["case_size"]}.get(unit, 1)


def _quantities(toks: list[Token]):
    """Number spans with fractions kept: "2.5 kilo", "dedh kilo", "aadha kilo"."""
    spans = find_numbers(toks)
    for sp in spans:
        if sp.end - sp.start == 1:
            word = toks[sp.start].norm
            if word in parser.FRACTIONS:
                sp.value = parser.FRACTIONS[word]
            else:
                try:
                    sp.value = float(word)
                except ValueError:
                    pass
    return spans


RUPEE = {"rupaye", "rupay", "rupee", "rupees", "rupiya", "rupaiya", "₹", "rs"}
PER = {"per", "prati", "ka", "ki", "ke", "wala", "wali", "wale", "ek", "har", "a", "each"}
NEW_UNIT = {"kilo": "kg", "gram": "kg", "bori": "kg", "quintal": "kg", "litre": "litre",
            "ml": "litre", "piece": "piece", "darjan": "piece", "packet": "packet", "peti": "packet",
            "bottle": "bottle", "box": "box", "sachet": "packet", "bundle": "piece", "dozen_tray": "piece"}
NAME_STOP = ({"aur", "ke", "ka", "ki", "ko", "se", "ne", "and", "stock", "me", "mein", "main", "add",
              "karo", "kar", "kardo", "karna", "kariye", "kijiye", "likho", "likh", "likhiye", "bhejo",
              "chahiye", "udhaar", "hai", "hain", "tha", "thi", "the", "do", "dena", "diya", "diye",
              "kal", "aaj", "parso", "order", "maal", "saman", "samaan", "ji", "jee", "bola", "boli",
              "bole", "hua", "ho", "bhi", "sab", "is", "of", "in", "to", "for", "please", "plz",
              "naya", "nayi", "new", "item", "wala", "wali", "wale", "pe", "par", "tak", "abhi", "gaya",
              "gayi", "gaye", "gya", "gyi", "whatsapp", "credit", "khata", "khate", "liye", "liya"}
             | RUPEE | PER | ARRIVE | GOT | COMING | ADD_WORDS | DELIVER | CANCEL
             | set(parser.WEEKDAYS) | set(parser.MONTHS))


def _new_item(words: list[Token], unit: str | None) -> dict:
    """An item the shop hasn't used before, named the way the owner said it."""
    # Devanagari comes out with long vowels (हार्पिक -> "haarpik"); show it the short way
    name = " ".join(re.sub(r"aa", "a", re.sub(r"ee", "i", w.norm)) if w.orig != w.norm else w.norm
                    for w in words).title()
    aliases = [name.lower()] + [w.orig for w in words if w.orig != w.norm]
    return {"id": None, "new": True, "name": name, "aliases": aliases,
            "unit": NEW_UNIT.get(unit, "packet"), "qty": 0, "low_level": 0, "price": 0,
            "case_size": 12, "active": 1}


NAME_STOP_KEYS = K(*NAME_STOP, "tarikh", "tareekh", "date", "tak", "baad", "pehle") | {"din", "hafte", "hafta", "mahine", "mahina", "baje", "minute", "ghante"}


VERB_ROOTS = INCOMING_ROOTS | K("le", "l", "kar", "k", "ja", "j", "ho", "h", "rakh", "rak", "bol", "dek",
                                 "dekh", "mang", "manga", "mangva", "bhar", "chuka", "lauta", "bata",
                                 "likh", "bec", "bech", "kharid", "uth", "pakad", "pak")
TAKE_ROOTS = K("le", "l", "mang", "manga", "mangva", "mangwa", "kharid")


def _skeleton(word: str) -> str:
    """Consonants only (first letter kept): "mangava" and "mangva" -> "mngv"."""
    return word[:1] + re.sub(r"[aeiouy]", "", word[1:])


def _root_in(root: str, roots: frozenset) -> bool:
    if root in roots:
        return True
    # vowel-insensitive only for longer roots, so "la" (bring) and "le" (take) stay apart
    return len(root) >= 4 and _skeleton(root) in {_skeleton(r) for r in roots if len(r) >= 3}


def _verb_root(key: str) -> str | None:
    root = _root(key, _FUTURE)
    if root is None:
        return None
    return next((r for r in (root, root + "e", root.rstrip("aeiouy")) if _root_in(r, VERB_ROOTS)), None)


def _is_verb(key: str) -> bool:
    """A future form of a real Hindi verb (lega, denge, karenge...) or a past form of arriving.
    "Omega" ends like a verb but has no verb root, so it stays a possible item name."""
    return _verb_root(key) is not None or is_arrived(key)


def is_taking(key: str) -> bool:
    """The customer will take / is asking for: lega, lenge, mangayenge, kharidega."""
    root = _verb_root(key)
    return root is not None and _root_in(root, TAKE_ROOTS)


def _is_name_word(t: Token) -> bool:
    w, key = t.norm, wk(t.norm)
    return (len(w) >= 2 and w.isalpha() and w not in NAME_STOP and key not in NAME_STOP_KEYS
            and key not in COMING and key not in ARRIVE and not _is_verb(key)
            and not _unit(t) and w not in parser.SMALL and w not in parser.MULTIPLIERS)


def find_lines(toks: list[Token], items: list[dict], bare: bool = False,
               people: list[dict] | None = None):
    """Return (lines, token indexes used by items, units, quantities and prices).

    Handles several items in one sentence, items the shop has never sold before
    ("20 packet Yippee"), and spoken rates ("10 rupaye per packet").
    """
    spans = _quantities(toks)
    # "20 tarikh", "10 December", "kal": a date is never a quantity
    _, date_tokens = find_date(toks, find_numbers(toks), dt.date.today())
    spans = [sp for sp in spans if not set(range(sp.start, sp.end)) & date_tokens]
    if bare:
        taken = {i for sp in spans for i in range(sp.start, sp.end)}
        for i, t in enumerate(toks[:-1]):
            if i not in taken and t.norm in ("do", "ek", "teen", "chaar") and _is_name_word(toks[i + 1]):
                value = {"do": 2, "ek": 1, "teen": 3, "chaar": 4}[t.norm]
                spans.append(parser.NumberSpan(i, i + 1, value, True, False))
        spans.sort(key=lambda sp: sp.start)
    used_spans: set[int] = set()
    lines, used = [], set()

    # 1. prices: a number right before "rupaye", or right after "₹"
    prices = []
    for idx, sp in enumerate(spans):
        after = toks[sp.end].norm if sp.end < len(toks) else ""
        before = toks[sp.start - 1].norm if sp.start > 0 else ""
        if after in RUPEE or before in ("₹", "rs"):
            used_spans.add(idx)
            used.update(range(sp.start, sp.end))
            k = sp.end + (1 if after in RUPEE else 0)
            if before in ("₹", "rs"):
                used.add(sp.start - 1)
            if after in RUPEE:
                used.add(sp.end)
            # "per packet", "ka ek", "wala": the rest of the rate phrase
            while k < len(toks) and (toks[k].norm in PER or _unit(toks[k])) and k - sp.end <= 3:
                used.add(k)
                k += 1
            prices.append((sp.start, int(round(sp.value))))

    # 2. items the shop knows
    for start, end, item in _item_mentions(toks, items, people):
        if any(i in used for i in range(start, end)):
            continue
        used.update(range(start, end))
        unit, qty_span = None, None
        j = start - 1
        if j >= 0 and _unit(toks[j]):           # "20 kilo cheeni"
            unit = _unit(toks[j])
            used.add(j)
            j -= 1
        for idx, sp in enumerate(spans):
            if idx not in used_spans and sp.end == j + 1:
                qty_span = (idx, sp)
                break
        if qty_span is None:                    # "cheeni 20 kilo"
            for idx, sp in enumerate(spans):
                if idx not in used_spans and sp.start == end:
                    qty_span = (idx, sp)
                    if sp.end < len(toks) and _unit(toks[sp.end]):
                        unit = _unit(toks[sp.end])
                        used.add(sp.end)
                    break
        qty = None
        if qty_span:
            used_spans.add(qty_span[0])
            used.update(range(qty_span[1].start, qty_span[1].end))
            if unit in ("gram", "kilo", "ml", "litre") and item["unit"] in ("packet", "piece"):
                qty = 1   # "500 gram chai patti" names the pack size: one packet
            else:
                qty = round(qty_span[1].value * _factor(unit, item), 3)
        lines.append(Line(item, qty, pos=(qty_span[1].start if qty_span else start)))

    # 3. new items: "<number> <unit> <name>" or "<name> <number> <unit>". Without a unit
    #    ("2 Harpic") only in a clear shop sentence, and never a supplier's or customer's name.
    for idx, sp in enumerate(spans):
        if idx in used_spans or sp.end > len(toks):
            continue
        unit = _unit(toks[sp.end]) if sp.end < len(toks) else None
        if not unit and (not bare or sp.end >= len(toks)):
            continue
        words, k = [], sp.end + (1 if unit else 0)
        while k < len(toks) and k not in used and _is_name_word(toks[k]) and len(words) < 3:
            words.append(k)
            k += 1
        if not words and unit:                   # "yippee 20 packet"
            k = sp.start - 1
            while k >= 0 and k not in used and _is_name_word(toks[k]) and len(words) < 2:
                words.insert(0, k)
                k -= 1
        if not words:
            continue
        phrase = " ".join(toks[w].norm for w in words)
        if not unit and people and parser.match_person(phrase, people)[0]:
            continue                             # "2 ... Gupta": a person, not an item
        item = _new_item([toks[w] for w in words], unit)
        # it may be a known item after all, said a little differently
        key = name_key(item["name"])
        known = next((i for i in items if name_key(i["name"]) == key or (
            len(key) >= 6 and key[:1] == name_key(i["name"])[:1]
            and similarity(name_key(i["name"]), key) >= 0.8) or (
            len(key) >= 4 and len(_skeleton(key)) >= 2 and _skeleton(key) == _skeleton(name_key(i["name"])))),
            None)
        item = known or item
        qty = round(sp.value * (_factor(unit, item) if known else
                                {"gram": 0.001, "bori": 50, "quintal": 100, "ml": 0.001,
                                 "darjan": 12}.get(unit, 1)), 3)
        used_spans.add(idx)
        used.update(range(sp.start, sp.end + 1))
        used.update(words)
        lines.append(Line(item, qty, pos=sp.start))

    lines.sort(key=lambda l: l.pos)
    # 4. a price belongs to the item said just before it (or the only item)
    for at, value in prices:
        before = [l for l in lines if l.pos <= at]
        target = before[-1] if before else (lines[0] if lines else None)
        if target:
            target.price = value

    # one item said twice ("cheeni ... cheeni") counts once
    merged: dict = {}
    for line in lines:
        key = line.item["id"] or name_key(line.item["name"])
        prev = merged.get(key)
        if not prev or prev.qty is None:
            if prev and prev.price and not line.price:
                line.price = prev.price
            merged[key] = line
    return list(merged.values()), used


def _tidy(word: str) -> str:
    # Devanagari names transliterate with long vowels: गुप्ता -> "Guptaa", सुनील -> "Suneel"
    word = word[:-1] if len(word) > 4 and word.lower().endswith("aa") else word
    return re.sub(r"ee", "i", word)


def _name(toks: list[Token], masked: set[int]) -> str | None:
    clean = [Token(t.orig, "₹") if i in masked or wk(t.norm) in OPS_MASK or _is_verb(wk(t.norm))
             or is_coming(wk(t.norm)) else t for i, t in enumerate(toks)]
    name = extract_name(clean)
    return " ".join(_tidy(w) for w in name.split()) if name else None


ORDER_WORDS = K("order", "orders", "chahiye", "bhejna", "bhejo", "likho", "mangaya", "mangwaya")
STOCK_ADD = K("stock", "add", "jodo", "daalo", "dalo", "badhao")
CREDIT_WORDS = K("udhaar", "udhar", "credit", "khate", "khata")
QUESTION = K("kab", "kitna", "kitni", "kitne", "kya", "kaunsa", "kaunse", "konse")
OPS_TABS = {"orders", "stock", "suppliers"}


def parse(text: str, items: list[dict], suppliers: list[dict],
          today: dt.date | None = None, tab: str | None = None) -> Ops | None:
    """Return an Ops command, or None so the khata rules handle the sentence.

    Words are compared by sound key (so Devanagari and Roman spellings match) and verbs
    by root + ending (aayega, bhejenge, pahunchayegi, de denge...). Clear words always
    win; `tab`, the screen the owner is on, decides sentences that could go either way.
    """
    today = today or dt.date.today()
    toks = _tokens(text)
    if not toks:
        return None
    has = {wk(t.norm) for t in toks}
    on = lambda *words: bool(has & K(*words))          # noqa: E731
    coming = any(is_coming(k) for k in has) or bool(has & COMING)
    arrived = (any(is_arrived(k) for k in has) or bool(has & ARRIVE) or bool(has & GOT)) and not coming
    order_words = bool(has & ORDER_WORDS) or any(is_taking(k) for k in has)
    # A clear shop sentence (or a shop tab) lets an item be named without a unit: "do Harpic bhejenge"
    shop_context = coming or arrived or order_words or bool(has & STOCK_ADD) or tab in OPS_TABS
    customers = db.list_people()
    lines, used = find_lines(toks, items, bare=shop_context, people=suppliers + customers)  # names are never items
    name = _name(toks, used)
    supplier = parser.match_person(name, suppliers)[0] if name else None
    customer = parser.match_person(name, customers)[0] if name and not supplier else None
    # "Mohan 2000 dega": a customer who "will give" is paying, not supplying goods.
    if customer and coming and not order_words and all(not l.item["id"] for l in lines) and not any(
            _unit(t) for t in toks):
        return None

    # the whole day at once
    if (on("aaj") and on("hisaab", "plan", "kaam", "report")) or on("briefing") or (
            on("din") and on("hisaab")):
        return Ops("briefing")

    # remind a supplier about goods that are late
    if supplier and on("yaad", "reminder", "remind"):
        return Ops("supplier_reminder", name=name)

    has_qty = any(l.qty for l in lines)
    if not lines:
        if on("khatam", "shortage", "mangana", "mangwana", "reorder") or (
                on("kam", "low") and on("stock", "maal", "saman", "samaan", "item")):
            return Ops("low_stock")
        if on("order", "orders"):
            if has & CANCEL:
                return Ops("cancel_order", name=name)
            if has & DELIVER and name:
                return Ops("deliver", name=name)
            if on("pending", "baaki", "kaunse", "konse", "kitne", "list", "dikhao", "batao", "bache", "sab"):
                return Ops("orders_list")
        if supplier and arrived:
            return Ops("arrival", name=name)
        if on("supplier", "suppliers", "aana") or (on("aane") and on("wala", "wali")):
            return Ops("promises_list")
        return None

    if has & STOCK_ADD and on("stock", "add") and not order_words and has_qty:
        return Ops("stock_add", lines=lines)
    if supplier and arrived:
        return Ops("arrival", name=name, lines=lines)
    if coming and has & QUESTION and not has_qty:
        return Ops("stock_query", lines=lines)      # "Gupta ji se cheeni kab aayegi?"
    if coming:
        due, _ = find_date(toks, find_numbers(toks), today)
        return Ops("promise", name=name, lines=lines, due=due)
    if (arrived and not order_words) or (has & ADD_WORDS and not name):
        return Ops("stock_add", lines=lines)
    if tab == "suppliers" and name and has_qty and not order_words:
        due, _ = find_date(toks, find_numbers(toks), today)
        return Ops("promise", name=name, lines=lines, due=due)
    if tab == "stock" and has_qty and not order_words and not has & CREDIT_WORDS and not (
            name and not supplier):   # "Sunil ko 2 packet maggi do" names a customer
        return Ops("stock_add", lines=lines)
    if not has_qty:
        if has & STOCK_Q or len(toks) <= 3:
            return Ops("stock_query", lines=lines)
        return None
    if on("order", "orders") and has & CANCEL:
        return Ops("cancel_order", name=name)
    return Ops("order", name=name, lines=[l for l in lines if l.qty], on_credit=bool(has & CREDIT_WORDS),
               source="whatsapp" if on("whatsapp") else "voice")


# ================================================================ helpers

def _resp(kind: str, text: str, speech: str, **extra) -> dict:
    return {"type": kind, "reply_text": text, "reply_speech": speech, "engine": "rules", **extra}


def _q(qty: float, item: dict) -> str:
    return store.fmt_qty(qty, item["unit"])


def _q_hi(qty: float, item: dict) -> str:
    q = round(qty, 2)
    q = int(q) if q == int(q) else q
    return f"{q} {UNIT_HI.get(item['unit'], item['unit'])}"


def _join(parts: list[str], word: str = "aur") -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + f" {word} " + parts[-1]


def _payload(l: Line) -> dict:
    out = {"item_id": l.item["id"], "qty": l.qty, "price": l.price}
    if not l.item["id"]:
        out["new_item"] = {"name": l.item["name"], "unit": l.item["unit"], "aliases": l.item["aliases"]}
    return out


def _rate(l: Line) -> int:
    return l.price if l.price is not None else (l.item.get("price") or 0)


def _ensure_item(line: dict) -> int:
    """Item id for a confirmed line: creates a new item, saves a spoken rate."""
    price = line.get("price")
    if line.get("item_id"):
        item_id = int(line["item_id"])
        if price is not None:
            store.update_item(item_id, price=int(price))
        return item_id
    new = line.get("new_item") or {}
    name = str(new.get("name") or "").strip()[:40]
    if not name:
        raise ValueError("No item name")
    same = next((i for i in store.list_items() if i["name"].lower() == name.lower()), None)
    if same:
        if price is not None:
            store.update_item(same["id"], price=int(price))
        return same["id"]
    unit = new.get("unit") if new.get("unit") in store.UNITS else "packet"
    return store.add_item(name, unit, int(price or 0), 0, aliases=new.get("aliases"))


def _pending_promise_for(item_id: int):
    if not item_id:
        return None
    return next((p for p in store.list_promises() if p["item_id"] == item_id), None)


def _filled_text(filled: list[dict]) -> tuple[str, str]:
    done = [f for f in filled if f["complete"]]
    if not done:
        return "", ""
    names = _join(sorted({f["customer"] for f in done}))
    return (f" {names} ka order ab poora ho gaya, bhej sakte hain.",
            f" {names} का order अब पूरा हो गया, भेज सकते हैं।")


def _card(direction: str, title: str, headline: str, person: str = "", lines=None, rows=None,
          flags=None) -> dict:
    return {"direction": direction, "title": title, "headline": headline, "person": person,
            "lines": lines or [], "rows": rows or [], "flags": flags or {}, "big": False,
            "due_text": "", "amount_text": headline}


# ================================================================ handling

async def handle(text: str, people: list[dict], person_id: int | None = None,
                 tab: str | None = None) -> dict | None:
    items, suppliers = store.list_items(), store.list_suppliers()
    ops = parse(text, items, suppliers, tab=tab)
    if ops is None:
        return None
    i = ops.intent
    if i == "briefing":
        b = briefing()
        return _resp("answer", b["text"], b["speech"], highlight="today")
    if i == "low_stock":
        return low_stock_reply(items)
    if i == "orders_list":
        return orders_reply()
    if i == "promises_list":
        return promises_reply()
    if i == "stock_query":
        return stock_reply(ops.lines)
    if i == "supplier_reminder":
        sup = parser.match_person(ops.name, suppliers)[0]
        promise = next((p for p in store.list_promises() if p["supplier_id"] == sup["id"]), None)
        if not promise:
            return _resp("answer", f"{sup['name']} se abhi koi maal aana baaki nahi.",
                         f"{sup['name']} से अभी कोई माल आना बाकी नहीं।")
        return await supplier_reminder(promise["id"])
    if i == "stock_add":
        return stock_add_card(ops, text)
    if i == "promise":
        return promise_card(ops, text, suppliers)
    if i == "arrival":
        return arrival_card(ops, text, suppliers)
    if i in ("deliver", "cancel_order", "order"):
        person, score, candidates = (parser.match_person(ops.name, people) if not person_id
                                     else (next((p for p in people if p["id"] == person_id), None), 1.0, []))
        if candidates:
            names = [c["name"] for c in candidates]
            return _resp("choose", " ya ".join(names) + "?", " या ".join(names) + "?",
                         choices=[{"person_id": c["id"], "label": c["name"]} for c in candidates],
                         text=text)
        if i == "order":
            return order_card(ops, text, person, score)
        if not person:
            return _resp("retry", "Kiska order? Naam ke saath boliye, jaise \"Ramesh ka order deliver ho gaya\".",
                         "किसका order? नाम के साथ बोलिए।")
        order = store.latest_pending_order(person["id"])
        if not order:
            return _resp("answer", f"{person['name']} ka koi order pending nahi.",
                         f"{person['name']} का कोई order pending नहीं।")
        return deliver_card(order["id"]) if i == "deliver" else cancel_card(order["id"])
    return None


# ---------------------------------------------------------------- orders

def order_card(ops: Ops, text: str, person: dict | None, score: float) -> dict:
    if not ops.lines:
        return _resp("retry", "Kitna chahiye? Jaise: \"Ramesh ka order, 20 kilo cheeni\".",
                     "कितना चाहिए? जैसे: Ramesh का order, 20 किलो चीनी।")
    if not person and not ops.name:
        return _resp("retry", "Order kiska hai? Naam ke saath boliye: \"Ramesh ka order, 20 kilo cheeni\".",
                     "Order किसका है? नाम के साथ बोलिए।")
    name = person["name"] if person else ops.name
    said, said_hi, short, short_hi, card_lines, bill = [], [], [], [], [], 0
    for line in ops.lines:
        item, qty, rate = line.item, line.qty, _rate(line)
        free = item["qty"]
        said.append(f"{_q(qty, item)} {item['name']}")
        said_hi.append(f"{_q_hi(qty, item)} {item['name']}")
        tag = " (naya item)" if not item["id"] else ""
        if free >= qty:
            note, warn = "stock mein hai", False
            bill += round(qty * rate)
        else:
            have = max(free, 0)
            note = (f"sirf {_q(have, item)} hai, {_q(qty - have, item)} baad mein" if have
                    else f"stock mein nahi{tag}, baad mein")
            warn = True
            bill += round(have * rate)
            coming = _pending_promise_for(item["id"])
            if coming:
                note += f" ({coming['supplier']} se {replies.date_text(replies.to_date(coming['due_date'])) or 'aane wala'})"
            short.append(f"{item['name']} sirf {_q(have, item)} hai, {_q(qty - have, item)} baad mein" if have
                         else f"{item['name']} stock mein nahi hai")
            short_hi.append(f"{item['name']} सिर्फ़ {_q_hi(have, item)} है, {_q_hi(qty - have, item)} बाद में" if have
                            else f"{item['name']} stock में नहीं है")
        if line.price is not None:
            note += f" · ₹{line.price}/{UNIT_WORD.get(item['unit'], item['unit'])}"
        card_lines.append({"text": f"{_q(qty, item)} {item['name']}", "note": note, "warn": warn})
    head = f"{name} ka order: {_join(said)}."
    head_hi = f"{name} का order: {_join(said_hi, 'और')}।"
    tail = (" " + ". ".join(short) + ". Baaki save karun?") if short else " Sab stock mein hai. Save karun?"
    tail_hi = (" " + "। ".join(short_hi) + "। बाकी सेव करूँ?") if short_hi else " सब stock में है। सेव करूँ?"
    flags = {}
    if not person:
        flags["person"] = "new"
    elif score < 0.86:
        flags["person"] = "low"
    rows = [{"k": "Bill (abhi ka maal)", "v": replies.inr(bill)},
            {"k": "Udhaar pe", "v": "Haan, deliver par khate mein" if ops.on_credit else "Nahi"},
            {"k": "Kahan se", "v": "WhatsApp" if ops.source == "whatsapp" else "Call / counter"}]
    action = {"kind": "order", "person_id": person["id"] if person else None,
              "new_person_name": None if person else name, "spoken_text": text,
              "ops": {"lines": [_payload(l) for l in ops.lines],
                      "on_credit": ops.on_credit, "source": ops.source}}
    card = _card("ORDER", "Naya order", f"{len(ops.lines)} item", name, card_lines, rows, flags)
    return _resp("confirm", head + tail, head_hi + tail_hi, action=action, card=card)


def deliver_card(order_id: int) -> dict:
    order = store.get_order(order_id)
    if not order or order["status"] != "pending":
        return _resp("answer", "Ye order pending nahi hai.", "ये order pending नहीं है।")
    bill = sum(round(l["reserved"] * l["price"]) for l in order["lines"])
    lines, short = [], []
    for l in order["lines"]:
        item = {"unit": l["unit"]}
        lines.append({"text": f"{_q(l['reserved'], item)} {l['name']}",
                      "note": "jayega" if l["reserved"] >= l["qty"]
                      else f"{_q(l['qty'] - l['reserved'], item)} baad mein (naya order banega)",
                      "warn": l["reserved"] < l["qty"]})
        if l["reserved"] < l["qty"]:
            short.append(l["name"])
    rows = [{"k": "Bill", "v": replies.inr(bill)}]
    if order["on_credit"]:
        rows.append({"k": "Udhaar", "v": f"{replies.inr(bill)} {order['customer']} ke khate mein"})
    text = f"{order['customer']} ka order deliver mark karun? Bill {replies.inr(bill)}"
    speech = f"{order['customer']} का order deliver mark करूँ? Bill {bill} रुपये"
    if order["on_credit"]:
        text += ", udhaar khate mein jayega"
        speech += ", उधार खाते में जाएगा"
    text += "."
    speech += "।"
    action = {"kind": "deliver", "person_id": order["person_id"], "spoken_text": "",
              "ops": {"order_id": order_id}}
    card = _card("DELIVER", "Order deliver", replies.inr(bill), order["customer"], lines, rows)
    return _resp("confirm", text, speech, action=action, card=card)


def cancel_card(order_id: int) -> dict:
    order = store.get_order(order_id)
    if not order or order["status"] != "pending":
        return _resp("answer", "Ye order pending nahi hai.", "ये order pending नहीं है।")
    lines = [{"text": f"{_q(l['qty'], {'unit': l['unit']})} {l['name']}", "note": "", "warn": False}
             for l in order["lines"]]
    action = {"kind": "cancel_order", "person_id": order["person_id"], "spoken_text": "",
              "ops": {"order_id": order_id}}
    card = _card("CANCEL", "Order cancel", "Cancel", order["customer"], lines,
                 [{"k": "Rakha hua maal", "v": "wapas stock mein jayega"}])
    return _resp("confirm", f"{order['customer']} ka order cancel karun? Maal wapas stock mein jayega.",
                 f"{order['customer']} का order cancel करूँ? माल वापस stock में जाएगा।",
                 action=action, card=card)


# ---------------------------------------------------------------- stock

def stock_add_card(ops: Ops, text: str) -> dict:
    lines = [l for l in ops.lines if l.qty]
    if not lines:
        return _resp("retry", "Kitna maal aaya? Jaise: \"50 kilo cheeni aa gayi\".",
                     "कितना माल आया? जैसे: 50 किलो चीनी आ गई।")
    card_lines = []
    for l in lines:
        note = f"ab {_q(l.item['qty'] + l.qty, l.item)}" if l.item["id"] else "naya item judega"
        if l.price is not None:
            note += f" · rate ₹{l.price}/{UNIT_WORD.get(l.item['unit'], l.item['unit'])}"
        card_lines.append({"text": f"+{_q(l.qty, l.item)} {l.item['name']}", "note": note, "warn": False})
    said = _join([f"{_q(l.qty, l.item)} {l.item['name']}" + (f" ({l.price} rupaye {UNIT_WORD.get(l.item['unit'])})" if l.price is not None else "") for l in lines])
    said_hi = _join([f"{_q_hi(l.qty, l.item)} {l.item['name']}" + (f", {l.price} रुपये {UNIT_HI.get(l.item['unit'])}" if l.price is not None else "") for l in lines], "और")
    action = {"kind": "stock_add", "spoken_text": text, "ops": {"lines": [_payload(l) for l in lines]}}
    card = _card("STOCK", "Stock aaya", f"+{len(lines)} item", "", card_lines)
    return _resp("confirm", f"Stock mein {said} jodun?", f"Stock में {said_hi} जोड़ूँ?",
                 action=action, card=card)


def stock_reply(lines: list[Line]) -> dict:
    texts, speech = [], []
    for l in lines:
        item = l.item
        t = f"{item['name']} {_q(item['qty'], item)} bacha hai"
        s = f"{item['name']} {_q_hi(item['qty'], item)} बचा है"
        if item["qty"] <= item["low_level"]:
            t += ", kam hai"
            s += ", कम है"
        coming = _pending_promise_for(item["id"])
        if coming:
            d = replies.to_date(coming["due_date"])
            t += f". {coming['supplier']} se {_q(coming['qty'], item)} {replies.date_text(d) or 'jaldi'} aana hai"
            s += f"। {coming['supplier']} से {_q_hi(coming['qty'], item)} {replies.date_hi(d) or 'जल्दी'} आना है"
        texts.append(t + ".")
        speech.append(s + "।")
    return _resp("answer", " ".join(texts), " ".join(speech), highlight="stock")


def low_stock_reply(items: list[dict]) -> dict:
    low = [i for i in items if i.get("active") and i["qty"] <= i["low_level"]]
    if not low:
        return _resp("answer", "Sab item theek stock mein hain.", "सब item ठीक stock में हैं।",
                     highlight="stock")
    t = "Kam stock: " + _join([f"{i['name']} ({_q(i['qty'], i)})" for i in low]) + "."
    s = "कम stock: " + _join([f"{i['name']} {_q_hi(i['qty'], i)}" for i in low], "और") + "।"
    missing = [i["name"] for i in low if not _pending_promise_for(i["id"])]
    if missing:
        t += f" Inka koi supplier order nahi hai: {_join(missing)}."
        s += f" इनका कोई supplier order नहीं है: {_join(missing, 'और')}।"
    return _resp("answer", t, s, highlight="stock")


# ---------------------------------------------------------------- orders list

def orders_reply() -> dict:
    orders = store.list_orders("pending")
    if not orders:
        return _resp("answer", "Koi order pending nahi.", "कोई order pending नहीं।", highlight="orders")
    short = [o for o in orders if any(l["reserved"] < l["qty"] for l in o["lines"])]
    names = _join([o["customer"] for o in orders[:4]])
    t = f"{len(orders)} order pending: {names}."
    s = f"{len(orders)} order pending हैं: {_join([o['customer'] for o in orders[:4]], 'और')}।"
    if short:
        t += f" {_join([o['customer'] for o in short])} ke order mein maal kam hai."
        s += f" {_join([o['customer'] for o in short], 'और')} के order में माल कम है।"
    return _resp("answer", t, s, highlight="orders")


# ---------------------------------------------------------------- suppliers

def promise_card(ops: Ops, text: str, suppliers: list[dict]) -> dict:
    if not ops.name:
        return _resp("retry", "Kaun sa supplier? Jaise: \"Gupta ji ne bola 2 bori cheeni Thursday ko aayegi\".",
                     "कौन सा supplier? नाम के साथ बोलिए।")
    supplier = parser.match_person(ops.name, suppliers)[0]
    name = supplier["name"] if supplier else ops.name
    lines = ops.lines
    goods = _join([f"{_q(l.qty, l.item)} {l.item['name']}" if l.qty else l.item["name"] for l in lines])
    goods_hi = _join([f"{_q_hi(l.qty, l.item)} {l.item['name']}" if l.qty else l.item["name"] for l in lines], "और")
    when = replies.date_text(ops.due) if ops.due else "date nahi batayi"
    when_hi = replies.date_hi(ops.due) if ops.due else "बिना तारीख़"
    action = {"kind": "promise", "spoken_text": text,
              "ops": {"supplier_id": supplier["id"] if supplier else None,
                      "new_supplier_name": None if supplier else name,
                      "lines": [_payload(l) for l in lines],
                      "due_date": ops.due.isoformat() if ops.due else None}}
    rows = [{"k": "Supplier", "v": name}, {"k": "Kab", "v": when}]
    flags = {} if supplier else {"person": "new"}
    card_lines = [{"text": f"{_q(l.qty, l.item)} {l.item['name']}" if l.qty else l.item["name"],
                   "note": "naya item" if not l.item["id"] else "", "warn": False} for l in lines]
    card = _card("PROMISE", "Supplier ka vaada", goods, name, card_lines if len(lines) > 1 else [], rows, flags)
    return _resp("confirm", f"{name} se {goods}, {when}. Yaad rakhun?",
                 f"{name} से {goods_hi}, {when_hi}। याद रखूँ?", action=action, card=card)


def arrival_card(ops: Ops, text: str, suppliers: list[dict]) -> dict:
    supplier = parser.match_person(ops.name, suppliers)[0]
    pending = [p for p in store.list_promises() if p["supplier_id"] == supplier["id"]]
    line = ops.lines[0] if ops.lines else None
    promise = None
    if line:
        promise = next((p for p in pending if p["item_id"] == line.item["id"]), None)
    elif pending:
        promise = pending[0]
    if not promise and not (line and line.qty):
        return _resp("answer", f"{supplier['name']} se koi maal aana baaki nahi tha. Kitna aaya, boliye: \"50 kilo cheeni aa gayi\".",
                     f"{supplier['name']} से कोई माल आना बाकी नहीं था।")
    item = line.item if line else store.get_item(promise["item_id"])
    qty = line.qty if (line and line.qty) else promise["qty"]
    rows = [{"k": "Supplier", "v": supplier["name"]},
            {"k": "Stock", "v": f"{_q(item['qty'], item)} se {_q(item['qty'] + qty, item)}"}]
    waiting = [o["customer"] for o in store.list_orders("pending")
               if any(l["item_id"] == item["id"] and l["reserved"] < l["qty"] for l in o["lines"])]
    if waiting:
        rows.append({"k": "Rukke order", "v": _join(waiting) + " ke liye pehle jayega"})
    action = {"kind": "arrival", "spoken_text": text,
              "ops": {"promise_id": promise["id"] if promise else None, "item_id": item["id"],
                      "qty": qty, "supplier": supplier["name"]}}
    card = _card("ARRIVAL", "Maal aa gaya", f"+{_q(qty, item)}", item["name"], [], rows)
    return _resp("confirm", f"{supplier['name']} se {_q(qty, item)} {item['name']} aa gaya. Stock mein jodun?",
                 f"{supplier['name']} से {_q_hi(qty, item)} {item['name']} आ गया। Stock में जोड़ूँ?",
                 action=action, card=card)


def arrival_from_promise(promise_id: int) -> dict:
    p = store.get_promise(promise_id)
    if not p or p["status"] != "pending":
        return _resp("answer", "Ye maal pehle hi aa chuka hai.", "ये माल पहले ही आ चुका है।")
    supplier = store.get_supplier(p["supplier_id"])
    item = store.get_item(p["item_id"]) if p["item_id"] else None
    if not item:
        return _resp("answer", "Is vaade mein item nahi likha tha.", "इस वादे में item नहीं लिखा था।")
    return arrival_card(Ops("arrival", name=supplier["name"], lines=[Line(item, p["qty"])]),
                        "button", [supplier])


def promises_reply() -> dict:
    promises = store.list_promises()
    if not promises:
        return _resp("answer", "Kisi supplier se maal aana baaki nahi.", "किसी supplier से माल आना बाकी नहीं।",
                     highlight="suppliers")
    t, s = [], []
    for p in promises[:4]:
        d = replies.to_date(p["due_date"])
        status = replies.due_status(d)
        goods = f"{store.fmt_qty(p['qty'], p['unit'] or 'packet')} {p['item'] or 'maal'}"
        if status == "overdue":
            late = (dt.date.today() - d).days
            t.append(f"{p['supplier']} ka {goods} {late} din late hai")
            s.append(f"{p['supplier']} का {p['item'] or 'माल'} {late} दिन late है")
        else:
            t.append(f"{p['supplier']} se {goods} {'aaj' if status == 'today' else replies.date_text(d) or 'jaldi'}")
            s.append(f"{p['supplier']} से {p['item'] or 'माल'} {'आज' if status == 'today' else replies.date_hi(d) or 'जल्दी'}")
    return _resp("answer", "Maal aana hai: " + "; ".join(t) + ".", "माल आना है: " + "; ".join(s) + "।",
                 highlight="suppliers")


async def supplier_reminder(promise_id: int) -> dict:
    p = store.get_promise(promise_id)
    supplier = store.get_supplier(p["supplier_id"])
    shop = db.get_settings()["shop_name"] or "hamari dukaan"
    d = replies.to_date(p["due_date"])
    goods = f"{store.fmt_qty(p['qty'], p['unit'] or 'packet')} {p['item'] or 'maal'}"
    first = supplier["name"].split()[0]
    if replies.due_status(d) == "overdue":
        msg = (f"Namaste {first} ji, {shop} se: {goods} {replies.date_text(d)} tak aana tha. "
               f"Kab tak bhej payenge? Bata dijiye to dukaan ka plan bana lein. Dhanyavaad!")
        speech = (f"नमस्ते {first} जी, {shop} से: {p['item'] or 'माल'} {replies.date_hi(d)} तक आना था। "
                  f"कब तक भेज पाएंगे? धन्यवाद!")
    else:
        when = replies.date_text(d) or "jaldi"
        msg = f"Namaste {first} ji, {shop} se: {goods} {when} ko aana hai, bas confirm kar dijiye. Dhanyavaad!"
        speech = f"नमस्ते {first} जी, {shop} से: {p['item'] or 'माल'} {replies.date_hi(d) or 'जल्दी'} को आना है, बस confirm कर दीजिए। धन्यवाद!"
    audio, note = None, None
    if config.SARVAM_API_KEY:
        try:
            audio = await sarvam.synthesize(speech)
        except Exception as exc:
            note = f"Voice note nahi ban paya ({exc.__class__.__name__}). Text bhej sakte hain."
    else:
        note = "SARVAM_API_KEY not set: message goes as text."
    reminder = {"id": None, "person_id": None, "name": supplier["name"], "balance_text": goods,
                "due_text": replies.date_text(d), "message": msg, "speech": speech, "audio": audio,
                "audio_note": note, "wa_link": replies.whatsapp_link(supplier["phone"], msg),
                "phone": supplier["phone"], "warning": None, "supplier": True}
    return _resp("reminder", f"{supplier['name']} ke liye message taiyaar hai.",
                 f"{supplier['name']} के लिए message तैयार है।", reminder=reminder)


# ================================================================ confirming

def confirm(action: dict) -> dict:
    kind, o = action["kind"], action.get("ops") or {}
    spoken = str(action.get("spoken_text") or "")
    if kind == "order":
        person_id = action.get("person_id")
        if not person_id:
            name = str(action.get("new_person_name") or "").strip()
            if not name:
                raise ValueError("No customer given")
            person_id = db.add_person(name[:60])
            db.log("person", f"Naya khata: {name}")
        lines = [l for l in o.get("lines", []) if float(l.get("qty") or 0) > 0]
        if not lines:
            raise ValueError("No items")
        order_id = store.create_order(person_id, [{"item_id": _ensure_item(l), "qty": float(l["qty"])}
                                                  for l in lines], o.get("source", "voice"),
                                      bool(o.get("on_credit")), spoken)
        order = store.get_order(order_id)
        short = [l for l in order["lines"] if l["reserved"] < l["qty"]]
        db.log("order", f"ORDER · {order['customer']} · {len(order['lines'])} item")
        text, speech = "Order likh liya.", "Order लिख लिया।"
        if short:
            names = _join([l["name"] for l in short])
            text += f" {names} aate hi pehle {order['customer']} ke liye rakhenge."
            speech += f" {names} आते ही पहले {order['customer']} के लिए रखेंगे।"
        return _done(text, speech, person_id)
    if kind == "deliver":
        result = store.deliver_order(int(o["order_id"]))
        order, bill = result["order"], result["bill"]
        text = f"{order['customer']} ka order deliver ho gaya."
        speech = f"{order['customer']} का order deliver हो गया।"
        if order["on_credit"] and bill > 0:
            saved = db.add_entry(order["person_id"], "credit", bill, "order deliver (udhaar)")
            text += f" {replies.inr(bill)} udhaar likha, ab {replies.inr(saved['person']['balance'])} baaki."
            speech += f" {bill} रुपये उधार लिखा, अब {saved['person']['balance']} रुपये बाकी।"
        if result["backorder_id"]:
            text += " Baaki maal ka naya order bana diya."
            speech += " बाकी माल का नया order बना दिया।"
        db.log("order", f"DELIVERED · {order['customer']} · {replies.inr(bill)}")
        return _done(text, speech, order["person_id"])
    if kind == "cancel_order":
        order = store.cancel_order(int(o["order_id"]))
        db.log("order", f"CANCELLED · {order['customer']}")
        return _done(f"{order['customer']} ka order cancel kiya, maal wapas stock mein.",
                     f"{order['customer']} का order cancel किया।", order["person_id"])
    if kind == "stock_add":
        texts, speech, filled = [], [], []
        for l in o.get("lines", []):
            item = store.get_item(_ensure_item(l))
            filled += store.add_stock(item["id"], float(l["qty"]))
            item = store.get_item(item["id"])
            texts.append(f"{item['name']} ab {_q(item['qty'], item)}")
            speech.append(f"{item['name']} अब {_q_hi(item['qty'], item)}")
            db.log("stock", f"STOCK +{_q(float(l['qty']), item)} · {item['name']}")
        ft, fs = _filled_text(filled)
        return _done("Stock jod diya. " + ", ".join(texts) + "." + ft,
                     "Stock जोड़ दिया। " + ", ".join(speech) + "।" + fs)
    if kind == "promise":
        sid = o.get("supplier_id")
        if not sid:
            name = str(o.get("new_supplier_name") or "").strip()
            if not name:
                raise ValueError("No supplier")
            sid = store.add_supplier(name[:60])
        due = replies.to_date(o.get("due_date"))
        lines = o.get("lines") or [{"item_id": o.get("item_id"), "qty": o.get("qty")}]
        names = []
        for l in lines:
            item_id = _ensure_item(l) if (l.get("item_id") or l.get("new_item")) else None
            store.create_promise(int(sid), item_id, float(l.get("qty") or 0), due, spoken)
            names.append(store.get_item(item_id)["name"] if item_id else "maal")
        sup = store.get_supplier(int(sid))
        db.log("supplier", f"VAADA · {sup['name']} · {', '.join(names)}")
        when = f", {replies.date_text(due)} ko yaad dilaunga" if due else ""
        when_hi = f", {replies.date_hi(due)} को याद दिलाऊँगा" if due else ""
        return _done(f"Theek hai, {sup['name']} ka vaada likh liya{when}.",
                     f"ठीक है, {sup['name']} का वादा लिख लिया{when_hi}।")
    if kind == "arrival":
        if o.get("promise_id"):
            result = store.receive_promise(int(o["promise_id"]), float(o["qty"]))
            filled = result["filled"]
        else:
            filled = store.add_stock(int(o["item_id"]), float(o["qty"]))
        item = store.get_item(int(o["item_id"]))
        db.log("stock", f"MAAL AAYA · {o.get('supplier', '')} · {_q(float(o['qty']), item)} {item['name']}")
        ft, fs = _filled_text(filled)
        return _done(f"Stock jod diya. {item['name']} ab {_q(item['qty'], item)}.{ft}",
                     f"Stock जोड़ दिया। {item['name']} अब {_q_hi(item['qty'], item)}।{fs}")
    raise ValueError("Unknown action")


def _done(text: str, speech: str, person_id: int | None = None) -> dict:
    from .khata import summary  # late import: khata imports ops
    return {"type": "done", "reply_text": text, "reply_speech": speech, "person_id": person_id,
            "summary": summary()}


# ================================================================ daily briefing

def briefing() -> dict:
    """Everything the owner needs this morning, in one short spoken summary."""
    today = dt.date.today()
    orders = store.list_orders("pending")
    short_orders = [o for o in orders if any(l["reserved"] < l["qty"] for l in o["lines"])]
    items = store.list_items()
    low = [i for i in items if i.get("active") and i["qty"] <= i["low_level"]]
    promises = store.list_promises()
    due_today = [p for p in promises if replies.to_date(p["due_date"]) == today]
    late = [p for p in promises if p["due_date"] and replies.to_date(p["due_date"]) < today]
    people = db.list_people()
    overdue = [p for p in people if p["balance"] > 0 and p["due_date"]
               and replies.to_date(p["due_date"]) < today]
    week = [p for p in people if p["balance"] > 0 and p["due_date"]
            and 0 <= (replies.to_date(p["due_date"]) - today).days <= 7]
    nums = store.today_numbers()

    points = []  # (icon, text, speech)
    if orders:
        t = f"{len(orders)} order pending"
        s = f"{len(orders)} order pending हैं"
        if short_orders:
            t += f", {len(short_orders)} mein maal kam"
            s += f", {len(short_orders)} में माल कम है"
        points.append(("orders", t, s))
    if due_today:
        points.append(("suppliers", "Aaj aana hai: " + _join([f"{p['supplier']} ({p['item']})" for p in due_today]),
                       "आज आना है: " + _join([f"{p['supplier']} से {p['item']}" for p in due_today], "और")))
    if late:
        points.append(("suppliers", "Late: " + _join([f"{p['supplier']} ({p['item']})" for p in late]),
                       "Late है: " + _join([f"{p['supplier']} का {p['item']}" for p in late], "और")))
    if low:
        points.append(("stock", "Kam stock: " + _join([i["name"] for i in low[:4]]),
                       "कम stock: " + _join([i["name"] for i in low[:4]], "और")))
    if overdue:
        points.append(("khata", "Date nikal gayi: " + _join([f"{p['name']} {replies.inr(p['balance'])}" for p in overdue[:3]]),
                       "तारीख़ निकल गई: " + _join([f"{p['name']} {p['balance']} रुपये" for p in overdue[:3]], "और")))
    if week:
        total = sum(p["balance"] for p in week)
        points.append(("khata", f"7 din mein {replies.inr(total)} aana hai ({len(week)} log)",
                       f"सात दिन में {total} रुपये आने हैं"))
    if nums["collected_today"] or nums["credit_today"] or nums["orders_today"]:
        points.append(("today", f"Aaj: {nums['orders_today']} order, {replies.inr(nums['collected_today'])} mile, "
                                f"{replies.inr(nums['credit_today'])} udhaar diya",
                       f"आज: {nums['orders_today']} order, {nums['collected_today']} रुपये मिले, "
                       f"{nums['credit_today']} रुपये उधार दिए"))
    empty = not points
    if empty and not people and not store.list_orders("pending"):
        points.append(("today", "Abhi kuch likha nahi hai. Mic dabaiye aur pehla kaam boliye.",
                       "अभी कुछ लिखा नहीं है। Mic दबाइए और पहला काम बोलिए।"))
    elif empty:
        points.append(("today", "Sab theek hai, kuch pending nahi.", "सब ठीक है, कुछ pending नहीं।"))
    owner = db.get_settings().get("owner_name", "").strip()
    hello = f"Namaste {owner} ji. " if owner else ""
    return {
        "points": [{"icon": i, "text": t, "hi": sp} for i, t, sp in points],
        "empty": empty,
        "text": hello + "Aaj ka plan: " + ". ".join(t for _, t, _ in points) + ".",
        "speech": (f"नमस्ते {owner} जी। " if owner else "") + "आज का plan: " + "। ".join(s for _, _, s in points) + "।",
        "counts": {"orders": len(orders), "low_stock": len(low),
                   "coming": len(promises), "late": len(late)},
    }

"""Understands spoken khata commands in Hindi, Hinglish and English.

Chrome's Hindi speech recognition returns Devanagari ("मोहन ने 2000 दिए"),
while typed text or English speech comes out romanized ("Mohan ne 2000 diye").
Both are turned into the same romanized tokens first, then simple rules
pick out four things:

    intent   credit | payment | balance | list_dues | reminder | change_due | undo
    person   who the entry is about ("Mohan")
    amount   in rupees, from digits or Hindi number words ("dhai hazaar")
    due date for udhaar ("10 December tak", "kal tak", "15 tarikh")

No API key is needed. llm.py is only a backup for sentences these rules miss.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

# =============================================================== 1. Devanagari

_DEV_WORDS = {
    # particles and small words
    "को": "ko", "ने": "ne", "से": "se", "का": "ka", "की": "ki", "के": "ke",
    "में": "mein", "मे": "mein", "पर": "par", "और": "aur", "भी": "bhi", "है": "hai",
    "हैं": "hain", "था": "tha", "थे": "the", "थी": "thi", "तो": "to", "जी": "ji",
    "भाई": "bhai", "भैया": "bhaiya", "साहब": "sahab", "अंकल": "uncle", "दीदी": "didi",
    "अब": "ab", "अभी": "abhi", "अच्छा": "achha", "ठीक": "theek", "सही": "sahi",
    # money verbs
    "उधार": "udhaar", "उधारी": "udhaar", "दिए": "diye", "दिये": "diye", "दिया": "diya",
    "दी": "di", "दे": "de", "दो": "do", "दीजिए": "dijiye", "लिए": "liye", "लिये": "liye",
    "लिया": "liya", "ली": "li", "ले": "le", "लो": "lo", "मिले": "mile", "मिला": "mila",
    "मिली": "mili", "मिल": "mil", "गए": "gaye", "गये": "gaye", "गया": "gaya", "गई": "gayi",
    "लौटाए": "lautaye", "लौटाये": "lautaye", "लौटा": "lauta", "लौटाया": "lautaya",
    "जमा": "jama", "वापस": "wapas", "चुकाए": "chukaye", "चुका": "chuka", "चुकाया": "chukaya",
    "भेजे": "bheje", "भेजा": "bheja", "आए": "aaye", "आये": "aaye", "आया": "aaya",
    "खाता": "khata", "खाते": "khate", "लिखो": "likho", "लिख": "likh", "लिखिए": "likhiye",
    "लिखना": "likhna", "डालो": "dalo", "चढ़ाओ": "chadhao",
    # questions
    "कितना": "kitna", "कितने": "kitne", "कितनी": "kitni", "बाकी": "baaki", "बकाया": "baaki",
    "हिसाब": "hisaab", "बताओ": "batao", "बताइए": "bataiye", "बताइये": "bataiye",
    "बता": "bata", "दिखाओ": "dikhao", "सुनाओ": "sunao", "किसका": "kiska", "किसके": "kiske",
    "किसकी": "kiski", "किस": "kis", "किन": "kin", "कौन": "kaun", "सबका": "sabka", "सब": "sab",
    "कुल": "kul", "टोटल": "total", "पैसा": "paisa", "पैसे": "paise", "रुपये": "rupaye",
    "रुपए": "rupaye", "रूपये": "rupaye", "रूपए": "rupaye", "रुपया": "rupaye",
    "ड्यू": "due", "बैलेंस": "balance",
    # reminders
    "याद": "yaad", "दिलाओ": "dilao", "दिलाना": "dilana", "दिला": "dila", "दिलाइए": "dilaiye",
    "रिमाइंडर": "reminder", "भेजो": "bhejo", "भेज": "bhej", "भेजिए": "bhejiye",
    # dates
    "तक": "tak", "तारीख": "tarikh", "तारीक": "tarikh", "कल": "kal", "परसों": "parson",
    "आज": "aaj", "अगले": "agle", "अगली": "agli", "अगला": "agla", "हफ्ते": "hafte",
    "हफ्ता": "hafta", "महीने": "mahine", "महीना": "mahina", "दिन": "din", "बाद": "baad",
    "देगा": "dega", "देगी": "degi", "देंगे": "denge", "लौटाएगा": "lautayega",
    "लौटायेगा": "lautayega", "चुकाएगा": "chukayega", "करो": "karo", "कर": "kar",
    "सोमवार": "somvar", "मंगलवार": "mangalvar", "बुधवार": "budhvar", "गुरुवार": "guruvar",
    "बृहस्पतिवार": "guruvar", "शुक्रवार": "shukravar", "शनिवार": "shanivar",
    "रविवार": "ravivar", "इतवार": "ravivar",
    "जनवरी": "january", "फरवरी": "february", "मार्च": "march", "अप्रैल": "april",
    "मई": "may", "जून": "june", "जुलाई": "july", "अगस्त": "august", "सितंबर": "september",
    "सितम्बर": "september", "अक्टूबर": "october", "अक्तूबर": "october",
    "नवंबर": "november", "नवम्बर": "november", "दिसंबर": "december", "दिसम्बर": "december",
    # undo / yes / no
    "गलत": "galat", "गलती": "galti", "हो": "ho", "हटाओ": "hatao", "हटा": "hata",
    "कैंसल": "cancel", "मिटाओ": "mitao", "हाँ": "haan", "हां": "haan", "नहीं": "nahi",
    "नही": "nahi", "ना": "na",
    # numbers
    "एक": "ek", "तीन": "teen", "चार": "chaar", "पांच": "paanch", "पाँच": "paanch",
    "छह": "chhah", "छः": "chhah", "छे": "chhah", "सात": "saat", "आठ": "aath", "नौ": "nau",
    "दस": "das", "ग्यारह": "gyarah", "बारह": "barah", "तेरह": "terah", "चौदह": "chaudah",
    "पंद्रह": "pandrah", "पन्द्रह": "pandrah", "सोलह": "solah", "सत्रह": "satrah",
    "अठारह": "atharah", "उन्नीस": "unnis", "बीस": "bees", "पच्चीस": "pachchees",
    "तीस": "tees", "पैंतीस": "paintees", "चालीस": "chaalis", "पैंतालीस": "paintaalis",
    "पचास": "pachaas", "साठ": "saath", "सत्तर": "sattar", "पचहत्तर": "pachhattar",
    "अस्सी": "assi", "नब्बे": "nabbe", "सौ": "sau", "हजार": "hazaar", "हज़ार": "hazaar",
    "लाख": "lakh", "डेढ़": "dedh", "डेढ": "dedh", "ढाई": "dhai", "साढ़े": "saadhe",
    "साढे": "saadhe", "सवा": "sava", "पौने": "paune",
    "नया": "naya", "नई": "nayi", "ग्राहक": "grahak", "कस्टमर": "customer",
}
# Unicode stores some letters (like ज़) in two forms, so normalise the keys.
DEV_WORDS = {unicodedata.normalize("NFC", k): v for k, v in _DEV_WORDS.items()}

_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ए": "e",
           "ऐ": "ai", "ओ": "o", "औ": "au", "ऋ": "ri", "ऑ": "o", "ऍ": "e"}
_MATRAS = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "े": "e", "ै": "ai",
           "ो": "o", "ौ": "au", "ृ": "ri", "ॉ": "o", "ॅ": "e"}
_CONSONANTS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh",
               "ज": "j", "झ": "jh", "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh",
               "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p",
               "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l",
               "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h", "ळ": "l"}
_NUKTA_FORMS = {"क": "q", "ख": "kh", "ग": "g", "ज": "z", "ड": "r", "ढ": "rh", "फ": "f"}
_VIRAMA, _NUKTA = "्", "़"
_NASALS = {"ं": "n", "ँ": "n"}  # anusvara, chandrabindu
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_DEV_RE = re.compile(r"[ऀ-ॿ]")


def transliterate(word: str) -> str:
    """Rough Devanagari -> Latin, good enough to match names: सुनील -> suneel."""
    word = unicodedata.normalize("NFC", word)
    chars, out, i = list(word), [], 0
    while i < len(chars):
        c = chars[i]
        if c in _CONSONANTS:
            base = _CONSONANTS[c]
            if i + 1 < len(chars) and chars[i + 1] == _NUKTA:
                base = _NUKTA_FORMS.get(c, base)
                i += 1
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
            if nxt == _VIRAMA:
                out.append(base)
                i += 2
            elif nxt in _MATRAS:
                out.append(base + _MATRAS[nxt])
                i += 2
            else:
                out.append(base + "a")  # inherent vowel
                i += 1
        elif c in _VOWELS:
            out.append(_VOWELS[c])
            i += 1
        elif c in _NASALS:
            out.append(_NASALS[c])
            i += 1
        elif c == "ः":  # visarga
            out.append("h")
            i += 1
        else:
            i += 1  # stray marks
    text = "".join(out)
    # Hindi drops the inherent vowel at the end of a word: मोहन is "mohan", not "mohana".
    last = word[-1] if word else ""
    if len(text) > 2 and text.endswith("a") and not text.endswith("aa") and last in _CONSONANTS:
        text = text[:-1]
    return text


def is_devanagari(text: str) -> bool:
    return bool(_DEV_RE.search(text))


# =============================================================== 2. tokens

# Common spelling variants of romanized Hindi, mapped to one form.
_CANON = {
    "parso": "parson", "parsoon": "parson", "parsu": "parson", "parsön": "parson",
    "udhar": "udhaar", "udhari": "udhaar", "udhaari": "udhaar", "udaar": "udhaar",
    "baki": "baaki", "bakaya": "baaki", "baakee": "baaki", "hisab": "hisaab",
    "hazar": "hazaar", "hajar": "hazaar", "hajaar": "hazaar", "hazzar": "hazaar",
    "thousand": "hazaar", "rupees": "rupaye", "rupee": "rupaye", "rs": "rupaye",
    "rupaiya": "rupaye", "rupay": "rupaye", "rupye": "rupaye", "rupiya": "rupaye",
    "inr": "rupaye", "die": "diye", "dia": "diya", "diyaa": "diya", "lotaye": "lautaye",
    "kitana": "kitna", "tareekh": "tarikh", "tarik": "tarikh", "yad": "yaad",
    "dilaao": "dilao", "remind": "reminder", "nahin": "nahi", "nai": "nahi",
    "han": "haan", "haa": "haan", "chaar": "chaar", "char": "chaar", "panch": "paanch",
    "pachas": "pachaas", "pachees": "pachchees", "pachis": "pachchees", "chalis": "chaalis",
    "dhaai": "dhai", "sadhe": "saadhe", "hundred": "sau", "lac": "lakh", "lakhs": "lakh",
    "khaata": "khata", "khaate": "khate",
}


@dataclass
class Token:
    orig: str  # exactly as heard or typed
    norm: str  # romanized, lowercase, canonical spelling


_TOKEN_RE = re.compile(
    r"₹|\d[\d,]*(?:\.\d+)?(?:[kK](?![A-Za-z]))?|[ऀ-ॣ॰-ॿ]+|[A-Za-z]+"
)


def tokenize(text: str) -> list[Token]:
    text = unicodedata.normalize("NFC", text or "").translate(_DEV_DIGITS)
    tokens = []
    for m in _TOKEN_RE.finditer(text):
        raw = m.group(0)
        if is_devanagari(raw):
            norm = DEV_WORDS.get(raw) or transliterate(raw)
        else:
            norm = raw.lower()
        tokens.append(Token(raw, _CANON.get(norm, norm)))
    return tokens


# =============================================================== 3. numbers

SMALL = {
    "ek": 1, "one": 1, "do": 2, "two": 2, "teen": 3, "three": 3, "chaar": 4, "four": 4,
    "paanch": 5, "five": 5, "chhah": 6, "chhe": 6, "six": 6, "saat": 7, "seven": 7,
    "aath": 8, "eight": 8, "nau": 9, "nine": 9, "das": 10, "ten": 10, "gyarah": 11,
    "eleven": 11, "barah": 12, "twelve": 12, "terah": 13, "chaudah": 14, "pandrah": 15,
    "fifteen": 15, "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19, "bees": 20,
    "twenty": 20, "pachchees": 25, "tees": 30, "thirty": 30, "paintees": 35,
    "chaalis": 40, "forty": 40, "paintaalis": 45, "pachaas": 50, "fifty": 50,
    "saath": 60, "sixty": 60, "sattar": 70, "seventy": 70, "pachhattar": 75,
    "assi": 80, "eighty": 80, "nabbe": 90, "ninety": 90,
}
MULTIPLIERS = {"sau": 100, "hazaar": 1000, "k": 1000, "lakh": 100_000}
FRACTIONS = {"dedh": 1.5, "dhai": 2.5}
MODIFIERS = {"saadhe": 0.5, "sava": 0.25, "paune": -0.25}
# Words that sound alike in noisy audio: saat (7) / saath (60), pachchees / pachaas ...
SOUND_ALIKE = {"saat", "saath", "pachchees", "pachaas", "teen", "tees", "chaalis",
               "sattar", "satrah", "nabbe", "nau"}
# "do" and "ek" are also everyday words ("kar do", "ek baar"), so they only
# count as numbers next to sau/hazaar/rupaye.
WEAK_NUMBERS = {"do", "ek"}
NUMBER_WORDS = set(SMALL) | set(MULTIPLIERS) | set(FRACTIONS) | set(MODIFIERS)


@dataclass
class NumberSpan:
    start: int
    end: int  # exclusive
    value: int
    from_words: bool
    risky: bool


def _digit_value(norm: str) -> float | None:
    m = re.fullmatch(r"(\d[\d,]*(?:\.\d+)?)(k?)", norm)
    if not m:
        return None
    value = float(m.group(1).replace(",", ""))
    return value * 1000 if m.group(2) else value


def _starts_number(tokens: list[Token], i: int) -> bool:
    n = tokens[i].norm
    if _digit_value(n) is not None or n in FRACTIONS or n in MODIFIERS:
        return True
    if n in SMALL:
        if n not in WEAK_NUMBERS:
            return True
        nxt = tokens[i + 1].norm if i + 1 < len(tokens) else ""
        return nxt in MULTIPLIERS or nxt == "rupaye"
    return False


def _read_number(tokens: list[Token], i: int) -> NumberSpan | None:
    total, current, mod = 0.0, None, 0.0
    from_words = risky = False
    j = i
    while j < len(tokens):
        n = tokens[j].norm
        digits = _digit_value(n)
        if digits is not None:
            if current is not None and current >= 1000:
                break  # two separate numbers in a row ("2000 15")
            current = (current or 0) + digits + mod
            mod = 0.0
        elif n in MODIFIERS:
            mod += MODIFIERS[n]
            from_words = True
        elif n in FRACTIONS:
            current = (current or 0) + FRACTIONS[n]
            from_words = True
        elif n in SMALL and (n not in WEAK_NUMBERS or j > i or _starts_number(tokens, j)):
            current = (current or 0) + SMALL[n] + mod
            mod = 0.0
            from_words = True
            risky = risky or n in SOUND_ALIKE
        elif n in MULTIPLIERS:
            mult = MULTIPLIERS[n]
            base = current if current is not None else 1 + mod
            mod = 0.0
            if mult >= 1000:
                total += base * mult
                current = None
            else:
                current = base * mult
            from_words = True
        else:
            break
        j += 1
    if j == i:
        return None
    value = total + (current or 0)
    if value <= 0:
        return None
    return NumberSpan(i, j, int(round(value)), from_words, risky)


def find_numbers(tokens: list[Token]) -> list[NumberSpan]:
    spans, i = [], 0
    while i < len(tokens):
        if _starts_number(tokens, i):
            span = _read_number(tokens, i)
            if span:
                spans.append(span)
                i = span.end
                continue
        i += 1
    return spans


# =============================================================== 4. dates

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "april": 4, "may": 5,
    "june": 6, "july": 7, "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
    "disambar": 12, "navambar": 11, "aktubar": 10, "sitambar": 9, "agast": 8,
}
WEEKDAYS = {
    "monday": 0, "somvar": 0, "tuesday": 1, "mangalvar": 1, "wednesday": 2, "budhvar": 2,
    "thursday": 3, "guruvar": 3, "friday": 4, "shukravar": 4, "saturday": 5,
    "shanivar": 5, "sunday": 6, "ravivar": 6,
}


def _month_day(day: int, month: int, today: dt.date) -> dt.date | None:
    try:
        d = dt.date(today.year, month, day)
    except ValueError:
        return None
    if d < today - dt.timedelta(days=2):  # "10 January" said in December means next year
        try:
            d = dt.date(today.year + 1, month, day)
        except ValueError:
            return None
    return d


def _day_of_month(day: int, today: dt.date) -> dt.date | None:
    """ "15 tarikh" means the next 15th: this month or the next."""
    if not 1 <= day <= 31:
        return None
    year, month = today.year, today.month
    if day < today.day:
        month += 1
        if month == 13:
            year, month = year + 1, 1
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def find_date(tokens: list[Token], spans: list[NumberSpan], today: dt.date):
    """Return (due date or None, set of token indexes used by the date)."""
    norms = [t.norm for t in tokens]
    used: set[int] = set()

    for span in spans:  # "10 December", "15 tarikh", "20 tak"
        if span.value > 31 or span.end - span.start > 2:
            continue
        nxt = norms[span.end] if span.end < len(norms) else ""
        prev = norms[span.start - 1] if span.start > 0 else ""
        idx = set(range(span.start, span.end))
        if nxt in MONTHS:
            return _month_day(span.value, MONTHS[nxt], today), idx | {span.end}
        if prev in MONTHS:
            return _month_day(span.value, MONTHS[prev], today), idx | {span.start - 1}
        promise = bool(set(norms) & FUTURE_PAY)
        if nxt == "tarikh" or (nxt == "tak" and (len(spans) > 1 or promise)):
            return _day_of_month(span.value, today), idx | {span.end}

    for i, n in enumerate(norms):
        nxt = norms[i + 1] if i + 1 < len(norms) else ""
        if n in ("kal", "tomorrow"):
            return today + dt.timedelta(days=1), {i}
        if n == "parson":
            return today + dt.timedelta(days=2), {i}
        if n in ("agle", "agla", "agli", "next") and nxt in ("hafte", "hafta", "week"):
            return today + dt.timedelta(days=7), {i, i + 1}
        if n in ("agle", "agla", "agli", "next") and nxt in ("mahine", "mahina", "month"):
            month = today.month % 12 + 1
            year = today.year + (1 if today.month == 12 else 0)
            day = min(today.day, 28)
            return dt.date(year, month, day), {i, i + 1}
        if n in WEEKDAYS:
            ahead = (WEEKDAYS[n] - today.weekday()) % 7 or 7
            return today + dt.timedelta(days=ahead), {i}
    for span in spans:  # "10 din mein", "2 hafte mein"
        nxt = norms[span.end] if span.end < len(norms) else ""
        if nxt == "din" and span.value <= 365:
            return today + dt.timedelta(days=span.value), set(range(span.start, span.end + 1))
        if nxt in ("hafte", "hafta") and span.value <= 52:
            return today + dt.timedelta(weeks=span.value), set(range(span.start, span.end + 1))
    return None, used


# =============================================================== 5. intents

PARTICLES = {"ko", "ne", "se", "ka", "ki", "ke"}
HONORIFICS = {"ji", "jee", "bhai", "bhaiya", "bhaiyya", "sahab", "saheb", "sir", "madam",
              "didi", "uncle", "aunty", "seth", "babu", "mr", "mrs", "shri"}
GIVE = {"diye", "diya", "di", "de", "dijiye", "dena", "dediye", "dedo", "gave", "given"}
TAKE = {"liye", "liya", "li", "le", "lo", "lena", "took", "borrowed"}
RECEIVE = {"mile", "mila", "mili", "mil", "aaye", "aaya", "received", "got"}
RETURNED = {"lautaye", "lautaya", "lauta", "chukaye", "chukaya", "chuka", "jama", "wapas",
            "bheje", "bheja", "paid", "repaid", "returned", "payment", "upi", "gpay",
            "phonepe", "paytm"}
CREDIT_WORDS = {"udhaar", "credit", "loan", "lent", "lend", "khata", "khate", "likho",
                "likh", "likhna", "likhiye", "dalo", "chadhao"}
BALANCE_WORDS = {"kitna", "kitne", "kitni", "baaki", "balance", "hisaab", "owe", "owes",
                 "pending", "outstanding", "due"}
SHOW_WORDS = {"batao", "bataiye", "bata", "dikhao", "sunao", "show", "tell"}
LIST_WORDS = {"kiska", "kiske", "kiski", "kis", "kin", "kaun", "sabka", "sab", "kul",
              "total", "everyone", "all", "who", "list"}
REMIND_WORDS = {"yaad", "reminder", "remind", "yaadi"}
UNDO_WORDS = {"galat", "galti", "undo", "hatao", "hata", "mitao", "delete", "wrong", "cancel"}
FUTURE_PAY = {"dega", "degi", "denge", "lautayega", "lautaega", "chukayega", "will", "promise"}
DATE_WORDS = {"tak", "tarikh", "kal", "parson", "aaj", "agle", "agli", "agla", "hafte",
              "hafta", "mahine", "mahina", "din", "baad", "mein", "by", "till", "until",
              "next", "week", "month", "tomorrow", "today", "date"}
FILLERS = {"aur", "ok", "okay", "achha", "acha", "haan", "to", "toh", "ab", "abhi", "phir",
           "please", "plz", "zara", "suno", "arey", "are", "hello", "hey", "bhi", "hai",
           "hain", "tha", "the", "thi", "ho", "gaya", "gaye", "gayi", "karo", "kar", "kardo",
           "kijiye", "bhejo", "bhej", "bhejiye", "dilao", "dila", "dilana", "dilaiye", "paisa",
           "paise", "rupaye", "naya", "nayi", "customer", "grahak", "is", "a", "an", "from",
           "for", "of", "on", "my", "me", "i", "has", "have", "how", "much", "does", "what",
           "did", "in", "with", "and", "us", "unka", "uska", "mera", "meri", "humne", "maine",
           "bizflow", "theek", "sahi", "mujhe", "hamein", "bas", "wala", "wali", "bol",
           "bola", "boli", "bole", "raha", "rahi", "rahe", "keh", "kaha", "kehta", "bolta",
           "entry", "pichli", "last", "previous", "money", "amount",
           # sounds speech recognition picks up from background noise
           "uh", "um", "umm", "hmm", "hm", "ah", "aa", "oh", "huh", "mmm", "er", "ha", "hmmm"}
STOP = (PARTICLES | HONORIFICS | GIVE | TAKE | RECEIVE | RETURNED | CREDIT_WORDS
        | BALANCE_WORDS | SHOW_WORDS | LIST_WORDS | REMIND_WORDS | UNDO_WORDS | FUTURE_PAY
        | DATE_WORDS | FILLERS | NUMBER_WORDS | set(MONTHS) | set(WEEKDAYS) | {"₹"})


@dataclass
class Parsed:
    intent: str  # credit|payment|balance|list_dues|reminder|change_due|undo|unclear|unknown|empty
    name: str | None = None  # name as spoken, cleaned up for display ("Mohan")
    amount: int | None = None
    amount_risky: bool = False
    due_date: dt.date | None = None
    confidence: float = 0.0
    cues: list[str] = field(default_factory=list)


def _is_name_token(tok: Token) -> bool:
    n = tok.norm
    return len(n) >= 2 and n.isalpha() and n not in STOP and n not in _NOT_NAMES


_NOT_NAMES = {"kis", "sab", "rupaye", "paise", "kya", "kaun", "yeh", "ye", "woh", "wo", "vo"}


def _display(tokens: list[Token]) -> str:
    words = []
    for tok in tokens:
        word = transliterate(tok.orig) if is_devanagari(tok.orig) else tok.orig
        words.append(word[:1].upper() + word[1:])
    return " ".join(words)


def extract_name(tokens: list[Token]) -> str | None:
    """The person is usually the words just before ko/ne/se/ka ("Mohan ne ...")."""
    norms = [t.norm for t in tokens]
    for p, n in enumerate(norms):
        if n in PARTICLES:
            idx = [i for i in range(p) if _is_name_token(tokens[i])]
            if idx:
                run = [idx[-1]]
                for i in reversed(idx[:-1]):
                    if i == run[0] - 1:
                        run.insert(0, i)
                    else:
                        break
                return _display([tokens[i] for i in run])
    # No particle ("Mohan paid 500", "remind Mohan"): first run of name-like words.
    run: list[int] = []
    for i, tok in enumerate(tokens):
        if _is_name_token(tok):
            if run and i != run[-1] + 1:
                break
            run.append(i)
        elif run:
            break
    return _display([tokens[i] for i in run]) if run else None


def parse(text: str, today: dt.date | None = None) -> Parsed:
    today = today or dt.date.today()
    tokens = tokenize(text)
    if not tokens:
        return Parsed("empty")
    norms = [t.norm for t in tokens]
    has = set(norms)

    spans = find_numbers(tokens)
    due, date_idx = find_date(tokens, spans, today)
    money = [s for s in spans if not set(range(s.start, s.end)) & date_idx]
    amount_span = max(money, key=lambda s: s.value) if money else None
    amount = amount_span.value if amount_span else None
    name = extract_name(tokens)

    p = Parsed("unknown", name=name, amount=amount, due_date=due,
               amount_risky=bool(amount_span and amount_span.risky))

    def done(intent: str, confidence: float, *cues: str) -> Parsed:
        p.intent, p.confidence, p.cues = intent, confidence, list(cues)
        if intent not in ("credit", "change_due"):
            p.due_date = None
        return p

    # 1. Who owes money: "kiska paisa due hai", "aaj ka hisaab", "total kitna baaki".
    owed_words = BALANCE_WORDS | {"udhaar", "paisa", "paise", "hisaab"}
    who_words = LIST_WORDS - {"total", "kul", "all"}
    if (has & who_words and has & owed_words) or (
        not name and has & {"total", "kul", "all"} and has & owed_words
    ) or ("aaj" in has and "hisaab" in has and not name):
        p.name = None
        return done("list_dues", 0.9, "list words")

    # 2. Reminder: "Mohan ko yaad dilao", "remind Mohan".
    if has & REMIND_WORDS:
        return done("reminder", 0.9 if name else 0.7, "reminder word")

    # 3. Fixing a mistake: "galat ho gaya", "pichli entry hatao".
    if has & UNDO_WORDS and amount is None:
        return done("undo", 0.9, "undo word")

    # 4. A promise to pay later: "Mohan 20 tarikh tak dega".
    if has & FUTURE_PAY and due and name and not (has & (RECEIVE | RETURNED | GIVE | TAKE)):
        return done("change_due", 0.85, "future pay + date")
    if due and name and amount is None and (has & {"tarikh", "date"}) and (has & {"kar", "karo"}):
        return done("change_due", 0.8, "change date")

    # 5. Money moved: decide the direction from ko / ne / se and the verb.
    asks = has & (BALANCE_WORDS | SHOW_WORDS)
    write_words = {"likho", "likh", "likhiye", "likhna", "dalo", "chadhao"}
    money_verbs = GIVE | TAKE | RECEIVE | RETURNED | write_words
    if amount is not None or (has & money_verbs and not asks):
        ko, ne, se = "ko" in has, "ne" in has, "se" in has
        if ne and has & TAKE:
            return done("credit", 0.9, "ne + liya")  # "Mohan ne udhaar liya"
        if ne and has & (GIVE | RETURNED):
            return done("payment", 0.9, "ne + diye")  # "Mohan ne 2000 diye"
        if se and has & (RECEIVE | TAKE | RETURNED):
            return done("payment", 0.9, "se + mile")  # "Mohan se 2000 mile"
        if ko and has & (GIVE | CREDIT_WORDS):
            return done("credit", 0.9, "ko + diye")  # "Mohan ko 2000 diye"
        if has & RETURNED or has & RECEIVE:
            return done("payment", 0.75, "payment word")
        if has & CREDIT_WORDS or has & {"gave", "lent", "lend"}:
            return done("credit", 0.75, "credit word")
        if amount is not None:
            return done("unclear", 0.5, "amount without direction")

    # 6. Balance question: "Mohan ka kitna baaki hai", "Mohan ka hisaab batao".
    if name and (has & BALANCE_WORDS or has & SHOW_WORDS or "ka" in has):
        return done("balance", 0.85, "balance words")
    if name and len(tokens) <= 3:
        return done("balance", 0.6, "only a name")

    if all(n in STOP for n in norms):
        return done("empty", 0.0)
    return done("unknown", 0.2)


# =============================================================== 6. names

def name_key(name: str) -> str:
    """A loose sound-alike key, so 'Mohun', 'मोहन' and 'Mohan' all match."""
    words = []
    for w in re.findall(r"[ऀ-ॿ]+|[A-Za-z]+", name or ""):
        w = transliterate(w) if is_devanagari(w) else w.lower()
        if w in HONORIFICS:
            continue
        for a, b in (("aa", "a"), ("ee", "i"), ("oo", "u"), ("w", "v"), ("ph", "f"),
                     ("z", "j"), ("q", "k"), ("ck", "k"), ("sh", "s"), ("th", "t"),
                     ("dh", "d"), ("bh", "b"), ("kh", "k"), ("gh", "g"), ("jh", "j"),
                     ("chh", "c"), ("ch", "c"), ("y", "i")):
            w = w.replace(a, b)
        w = re.sub(r"(.)\1+", r"\1", w)
        if w:
            words.append(w)
    return " ".join(words)


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def match_person(spoken: str, people: list[dict]):
    """Find who the speaker meant.

    Returns (person or None, score, candidates). Several candidates with
    close scores means it's ambiguous ("Sharma ji": Rakesh or Vinod?).
    """
    q = name_key(spoken)
    if not q:
        return None, 0.0, []
    scored = []
    for person in people:
        best = 0.0
        for full in [person["name"], *person.get("aliases", [])]:
            key = name_key(full)
            best = max(best, similarity(q, key))
            parts = key.split()
            if len(parts) > 1:  # "Mohan" should match "Mohan Lal"; "Sharma" matches both Sharmas
                for part in parts:
                    best = max(best, similarity(q, part) * 0.97)
        scored.append((best, person))
    scored.sort(key=lambda s: s[0], reverse=True)
    top = scored[0][0] if scored else 0.0
    if top < 0.72:
        return None, top, []
    close = [person for score, person in scored if score >= 0.72 and score >= top - 0.04]
    if len(close) > 1:
        return None, top, close
    return scored[0][1], top, []

"""Everything BiZFlow says back, in two forms.

  text   romanized Hinglish, shown on screen ("Mohan ka ab ₹3,000 baaki hai")
  speech Devanagari with English words in Latin, read aloud
         ("Mohan का अब 3000 रुपये बाकी है"). Indian voices pronounce
         Devanagari far better than romanized Hindi.
"""
from __future__ import annotations

import datetime as dt
from urllib.parse import quote

MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July",
             "August", "September", "October", "November", "December"]
MONTHS_HI = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई",
             "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]


def inr(amount: int) -> str:
    """Indian digit grouping: 125000 -> ₹1,25,000."""
    n = abs(int(amount))
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return ("-" if amount < 0 else "") + "₹" + s


def rupees_hi(amount: int) -> str:
    return f"{int(amount)} रुपये"


def date_text(d: dt.date | None, today: dt.date | None = None) -> str:
    if not d:
        return ""
    today = today or dt.date.today()
    text = f"{d.day} {MONTHS_EN[d.month - 1]}"
    return text if d.year == today.year else f"{text} {d.year}"


def date_hi(d: dt.date | None) -> str:
    return f"{d.day} {MONTHS_HI[d.month - 1]}" if d else ""


def due_status(due: dt.date | None, today: dt.date | None = None) -> str | None:
    if not due:
        return None
    today = today or dt.date.today()
    if due < today:
        return "overdue"
    if due == today:
        return "today"
    if (due - today).days <= 7:
        return "soon"
    return "later"


def to_date(value) -> dt.date | None:
    if not value:
        return None
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def say(text: str, speech: str | None = None) -> dict:
    return {"text": text, "speech": speech or text}


def _due_bits(due):
    if not due:
        return "", ""
    return f", {date_text(due)} tak", f", {date_hi(due)} तक"


# ------------------------------------------------------------ confirmations

def confirm_credit(name: str, amount: int, due, new_person: bool = False) -> dict:
    t_due, s_due = _due_bits(due)
    if new_person:
        return say(
            f"{name} naya customer hai. Khata bana ke {inr(amount)} udhaar likhun{t_due}?",
            f"{name} नया customer है। खाता बनाकर {rupees_hi(amount)} उधार लिखूँ{s_due}?",
        )
    return say(
        f"{name} ko {inr(amount)} udhaar{t_due}. Save karun?",
        f"{name} को {rupees_hi(amount)} उधार{s_due}। सेव करूँ?",
    )


def confirm_payment(name: str, amount: int, new_person: bool = False) -> dict:
    if new_person:
        return say(
            f"{name} ka khata nahi mila. Naya khata bana ke {inr(amount)} jama karun?",
            f"{name} का खाता नहीं मिला। नया खाता बनाकर {rupees_hi(amount)} जमा करूँ?",
        )
    return say(
        f"{name} se {inr(amount)} mile. Save karun?",
        f"{name} से {rupees_hi(amount)} मिले। सेव करूँ?",
    )


def confirm_due(name: str, due) -> dict:
    return say(
        f"{name} ki nayi date {date_text(due)} kar dun?",
        f"{name} की नई तारीख़ {date_hi(due)} कर दूँ?",
    )


def big_amount() -> dict:
    return say(" Bada amount hai, button dabaiye.", " बड़ा amount है, बटन दबाइए।")


# ------------------------------------------------------------ after saving

def balance_line(name: str, balance: int, due) -> dict:
    t_due, s_due = _due_bits(due)
    if balance > 0:
        late = due_status(due) == "overdue"
        return say(
            f"{name} ka {inr(balance)} baaki hai{t_due}." + (" Date nikal gayi hai." if late else ""),
            f"{name} का {rupees_hi(balance)} बाकी है{s_due}।" + (" तारीख़ निकल गई है।" if late else ""),
        )
    if balance == 0:
        return say(f"{name} ka koi baaki nahi.", f"{name} का कोई बाकी नहीं।")
    return say(
        f"{name} ka {inr(-balance)} advance jama hai.",
        f"{name} का {rupees_hi(-balance)} advance जमा है।",
    )


def saved_credit(name: str, balance: int, due) -> dict:
    t_due, s_due = _due_bits(due)
    return say(
        f"Likh liya. {name} ka ab {inr(balance)} baaki hai{t_due}.",
        f"लिख लिया। {name} का अब {rupees_hi(balance)} बाकी है{s_due}।",
    )


def saved_payment(name: str, amount: int, balance: int, due) -> dict:
    got = say(f"{inr(amount)} mil gaye.", f"{rupees_hi(amount)} मिल गए।")
    if balance == 0:
        rest = say(f"{name} ka hisaab saaf ho gaya!", f"{name} का हिसाब साफ़ हो गया!")
    else:
        t_due, s_due = _due_bits(due)
        if balance > 0:
            rest = say(f"{name} ka ab {inr(balance)} baaki hai{t_due}.",
                       f"{name} का अब {rupees_hi(balance)} बाकी है{s_due}।")
        else:
            rest = balance_line(name, balance, due)
    return say(got["text"] + " " + rest["text"], got["speech"] + " " + rest["speech"])


def saved_due(name: str, due) -> dict:
    return say(
        f"Theek hai. {name} ki nayi date {date_text(due)}.",
        f"ठीक है। {name} की नई तारीख़ {date_hi(due)}।",
    )


def list_dues(rows: list[dict]) -> dict:
    owing = [r for r in rows if r["balance"] > 0]
    if not owing:
        return say("Kisi ka kuch baaki nahi.", "किसी का कुछ बाकी नहीं।")
    total = sum(r["balance"] for r in owing)
    late = [r for r in owing if r["status"] == "overdue"]
    soon = [r for r in owing if r["status"] in ("today", "soon")]
    text = f"Kul {inr(total)} baaki hai, {len(owing)} logon ka."
    speech = f"कुल {rupees_hi(total)} बाकी हैं, {len(owing)} लोगों के।"
    if late:
        names = ", ".join(f"{r['name']} {inr(r['balance'])}" for r in late[:3])
        names_hi = ", ".join(f"{r['name']} {rupees_hi(r['balance'])}" for r in late[:3])
        text += f" Date nikal gayi: {names}."
        speech += f" तारीख़ निकल गई: {names_hi}।"
    if soon:
        names = ", ".join(r["name"] for r in soon[:3])
        text += f" Is hafte due: {names}."
        speech += f" इस हफ़्ते due: {names}।"
    return say(text, speech)


# ------------------------------------------------------------ questions and problems

ASK_AMOUNT = say("Kitne rupaye?", "कितने रुपये?")
ASK_NAME = say("Kiske khate mein? Naam boliye.", "किसके खाते में? नाम बोलिए।")
ASK_REMINDER_NAME = say("Kisko reminder bhejna hai? Naam boliye.",
                        "किसको reminder भेजना है? नाम बोलिए।")
NOISE = say("Thoda shor hai, ek baar phir boliye.", "थोड़ा शोर है, एक बार फिर बोलिए।")
UNKNOWN = say(
    'Samajh nahi aaya. Aise boliye: "Mohan ne 2000 diye".',
    "समझ नहीं आया। ऐसे बोलिए: Mohan ने 2000 दिए।",
)
CANCELLED = say("Theek hai, kuch save nahi kiya.", "ठीक है, कुछ सेव नहीं किया।")
NOTHING_TO_UNDO = say("Hatane ke liye koi entry nahi hai.", "हटाने के लिए कोई entry नहीं है।")


def ask_direction(name: str, amount: int) -> dict:
    return say(
        f"{inr(amount)}: {name} ko diye, ya {name} se mile?",
        f"{rupees_hi(amount)}: {name} को दिए, या {name} से मिले?",
    )


def choose_person(names: list[str]) -> dict:
    joined = " ya ".join(names[:3])
    return say(f"{joined}?", " या ".join(names[:3]) + "?")


def not_found(name: str) -> dict:
    return say(f"{name} naam ka koi khata nahi mila.", f"{name} नाम का कोई खाता नहीं मिला।")


def undone(name: str, amount: int, kind: str) -> dict:
    label = "DIYA" if kind == "credit" else "MILA"
    return say(
        f"Pichli entry hata di: {name} {inr(amount)} {label}.",
        f"पिछली entry हटा दी: {name} {rupees_hi(amount)}।",
    )


def reminder_ready(name: str) -> dict:
    return say(
        f"{name} ke liye reminder taiyaar hai. Sun ke approve kijiye.",
        f"{name} के लिए reminder तैयार है। सुनकर approve कीजिए।",
    )


def nothing_due(name: str) -> dict:
    return say(
        f"{name} ka kuch baaki nahi, reminder ki zarurat nahi.",
        f"{name} का कुछ बाकी नहीं, reminder की ज़रूरत नहीं।",
    )


# ------------------------------------------------------------ the reminder itself

def reminder_message(name: str, balance: int, due, shop: str, upi: str) -> str:
    """Polite WhatsApp text. It never threatens and never mentions anyone else."""
    first = name.split()[0]
    pay = f" UPI: {upi}." if upi else ""
    status = due_status(due)
    if status == "overdue":
        body = (f"umeed hai sab badhiya hai. {shop} ka {inr(balance)} ka hisaab "
                f"{date_text(due)} se baaki hai. Jab suvidha ho, bhej dijiyega.{pay}")
    elif status == "today":
        body = (f"{shop} se ek chhota sa yaad dilana tha: {inr(balance)} ka bhugtaan "
                f"aaj due hai.{pay}")
    elif due:
        body = (f"{shop} se ek chhota sa yaad dilana tha: {inr(balance)} ka bhugtaan "
                f"{date_text(due)} ko due hai.{pay}")
    else:
        body = f"{shop} se ek chhota sa yaad dilana tha ki {inr(balance)} ka hisaab baaki hai.{pay}"
    return f"Namaste {first} ji, {body} Dhanyavaad!"


def reminder_speech(name: str, balance: int, due, shop: str, upi: str) -> str:
    """The same reminder for the voice note, written so an Indian voice reads it well."""
    first = name.split()[0]
    pay = " UPI ID मैसेज में है।" if upi else ""
    status = due_status(due)
    if status == "overdue":
        body = (f"उम्मीद है सब बढ़िया है। {shop} का {rupees_hi(balance)} का हिसाब "
                f"{date_hi(due)} से बाकी है। जब सुविधा हो, भेज दीजिएगा।{pay}")
    elif status == "today":
        body = f"{shop} से एक छोटा सा याद दिलाना था: {rupees_hi(balance)} का भुगतान आज due है।{pay}"
    elif due:
        body = (f"{shop} से एक छोटा सा याद दिलाना था: {rupees_hi(balance)} का भुगतान "
                f"{date_hi(due)} को due है।{pay}")
    else:
        body = f"{shop} से एक छोटा सा याद दिलाना था कि {rupees_hi(balance)} का हिसाब बाकी है।{pay}"
    return f"नमस्ते {first} जी, {body} धन्यवाद!"


def whatsapp_link(phone: str, message: str) -> str:
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    return f"https://wa.me/{digits}?text={quote(message)}" if digits else f"https://wa.me/?text={quote(message)}"

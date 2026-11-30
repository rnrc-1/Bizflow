"""Checks that common spoken commands are understood, in Latin and Devanagari script."""
import datetime as dt

import pytest

from app import parser

TODAY = dt.date(2026, 11, 29)


@pytest.mark.parametrize("text, intent, name, amount", [
    # credit: the shop gave udhaar
    ("Sunil ko 4000 udhaar diye, 10 December tak", "credit", "Sunil", 4000),
    ("सुनील को 4000 उधार दिए 10 दिसंबर तक", "credit", "Suneel", 4000),
    ("Mohan ko do hazaar de do", "credit", "Mohan", 2000),
    ("Ramesh Traders ko 2,500 ka maal diya", "credit", "Ramesh Traders", 2500),
    ("Mohan ne 500 udhaar liye", "credit", "Mohan", 500),
    ("I gave Suresh 500 on credit", "credit", "Suresh", 500),
    ("Vinod ka dhai hazaar udhaar likho", "credit", "Vinod", 2500),
    # payment: the person paid back
    ("Mohan ne 2000 de diye", "payment", "Mohan", 2000),
    ("मोहन ने 2000 दे दिए", "payment", "Mohan", 2000),
    ("Ramesh se saadhe teen hazaar mile", "payment", "Ramesh", 3500),
    ("रमेश से डेढ़ हज़ार मिले", "payment", "Ramesh", 1500),
    ("Mohan paid 1500", "payment", "Mohan", 1500),
    ("received 2000 from Rakesh Sharma", "payment", "Rakesh Sharma", 2000),
    ("Mohan ka 500 jama karo", "payment", "Mohan", 500),
    # questions
    ("Mohan ka kitna baaki hai?", "balance", "Mohan", None),
    ("मोहन का कितना बाकी है", "balance", "Mohan", None),
    ("Mohan ka hisaab batao", "balance", "Mohan", None),
    ("how much does Mohan owe", "balance", "Mohan", None),
    ("Kiska paisa due hai?", "list_dues", None, None),
    ("किसका पैसा बाकी है", "list_dues", None, None),
    ("Aaj ka hisaab batao", "list_dues", None, None),
    ("total kitna baaki hai", "list_dues", None, None),
    # reminders, promises, fixes
    ("Mohan ko yaad dilao", "reminder", "Mohan", None),
    ("मोहन को याद दिलाओ", "reminder", "Mohan", None),
    ("remind Rakesh Sharma", "reminder", "Rakesh Sharma", None),
    ("Mohan 20 tarikh tak dega", "change_due", "Mohan", None),
    ("Mohan bol raha hai 20 tak dega", "change_due", "Mohan", None),
    ("Galat ho gaya", "undo", None, None),
    ("गलत हो गया", "undo", None, None),
])
def test_intents(text, intent, name, amount):
    p = parser.parse(text, TODAY)
    assert p.intent == intent, (text, p)
    if name is not None:
        assert p.name == name, (text, p)
    if amount is not None:
        assert p.amount == amount, (text, p)


def test_due_date_with_month():
    p = parser.parse("Sunil ko 4000 udhaar diye, 10 December tak", TODAY)
    assert p.due_date == dt.date(2026, 12, 10)
    assert p.amount == 4000  # the 10 is the date, not the amount


def test_due_date_next_month_from_tarikh():
    p = parser.parse("Mohan 5 tarikh tak dega", TODAY)
    assert p.intent == "change_due"
    assert p.due_date == dt.date(2026, 12, 5)


def test_due_date_kal():
    p = parser.parse("Sunil ko 300 diye kal tak", TODAY)
    assert p.due_date == TODAY + dt.timedelta(days=1)


def test_payment_has_no_due_date():
    p = parser.parse("Mohan ne kal 2000 diye", TODAY)
    assert p.intent == "payment" and p.due_date is None


def test_amount_without_direction_is_unclear():
    p = parser.parse("Mohan 2000", TODAY)
    assert p.intent == "unclear" and p.amount == 2000


def test_sound_alike_numbers_are_flagged():
    assert parser.parse("Mohan ne saath rupaye diye", TODAY).amount_risky
    assert not parser.parse("Mohan ne 60 rupaye diye", TODAY).amount_risky


@pytest.mark.parametrize("words, value", [
    ("do hazaar paanch sau", 2500), ("dedh lakh", 150000), ("sava sau", 125),
    ("paune do hazaar", 1750), ("ek lakh bees hazaar", 120000), ("5k", 5000),
    ("₹1,25,000", 125000), ("पाँच हज़ार", 5000),
])
def test_numbers(words, value):
    spans = parser.find_numbers(parser.tokenize(words))
    assert spans and max(s.value for s in spans) == value


def test_transliteration():
    assert parser.transliterate("मोहन") == "mohan"
    assert parser.transliterate("रमेश") == "ramesh"
    assert parser.name_key("सुनील") == parser.name_key("Sunil")


PEOPLE = [
    {"id": 1, "name": "Ramesh Traders", "aliases": []},
    {"id": 2, "name": "Mohan", "aliases": []},
    {"id": 3, "name": "Rakesh Sharma", "aliases": []},
    {"id": 4, "name": "Vinod Sharma", "aliases": []},
    {"id": 5, "name": "Sunil", "aliases": []},
]


def test_match_exact_and_devanagari():
    assert parser.match_person("Mohan", PEOPLE)[0]["id"] == 2
    assert parser.match_person("मोहन", PEOPLE)[0]["id"] == 2
    assert parser.match_person("Ramesh", PEOPLE)[0]["id"] == 1


def test_match_misheard_name():
    person, score, _ = parser.match_person("Mohun", PEOPLE)
    assert person["id"] == 2 and score < 0.86  # matched, but shown in yellow


def test_match_ambiguous_sharma():
    person, _, candidates = parser.match_person("Sharma ji", PEOPLE)
    assert person is None and {c["id"] for c in candidates} == {3, 4}


def test_unknown_person():
    person, _, candidates = parser.match_person("Suresh", PEOPLE)
    assert person is None and not candidates

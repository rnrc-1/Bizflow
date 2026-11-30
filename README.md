# BiZFlow · bol ke dukaan chalao

**A voice-first assistant for small Indian shops.** The owner just speaks in Hindi,
Hinglish or English, and BiZFlow keeps the shop's whole notebook: customer orders from
calls and WhatsApp (checked against stock before saying yes), stock, supplier promises,
and the udhaar khata with partial payments, due dates and polite owner-approved WhatsApp
reminders. Every morning it says the whole day in one line: "Aaj ka hisaab batao".

## The 7 problems and where each one is solved

| Shop problem | In BiZFlow |
|---|---|
| Orders from calls and WhatsApp get missed or written wrong | **Orders** tab. Say it ("Ramesh ka order, 20 kilo cheeni aur 10 packet Parle-G") or paste the WhatsApp message. Every order is read back on a card before it's saved. |
| Shortage found only after accepting an order | Stock is checked **before** the order is saved: "Cheeni sirf 15 kilo hai, 5 kilo baad mein (Gupta Traders se 1 December)". Available stock is reserved for that customer. |
| Supplier promises forgotten, goods late | **Supplier** tab. "Gupta ji ne bola 2 bori cheeni Thursday ko aayegi" is saved with a date. Late ones show in red and in the morning briefing; "Jain ji ko yaad dilao" drafts a polite follow-up. When goods arrive, stock goes up and waiting orders are filled first. |
| Credit sales and money lent are hard to track | **Khata** tab. "Sunil ko 4000 udhaar diye". Delivered udhaar orders go into the khata automatically. |
| Partial repayments, balances, dates get lost | "Mohan ne 2000 de diye" reduces the balance and says what is left and by when. Every entry has a history and can be undone. |
| Uncomfortable asking for money again and again | "Mohan ko yaad dilao" writes a warm reminder with the shop's UPI ID. The owner approves it; it goes on WhatsApp (as a voice note too, with Sarvam). |
| Too much time on all this by hand | **Aaj** tab: one spoken briefing of pending orders, shortages, late suppliers and who owes what. Everything else is one sentence and one "haan". |

Built for *India Runs on Voice* (Scaler × Wispr Flow), theme: **Livelihoods and small business**.

---

## Run it (one command, no keys)

```bash
docker compose up --build
```

Open **http://localhost:3000** in **Chrome or Edge** and allow the microphone.

- No API keys and no `.env` file are needed.
- **First open:** BiZFlow asks which language you'll use (हिंदी, Hinglish or English), then
  your name and shop name. The shop starts **empty**: customers, suppliers and stock are
  created as you speak. Want sample data for a quick look? Tap "Demo dukaan ke saath
  dekhein" on the name screen, or "Demo dukaan load karein" in Settings.
- Common kirana items (cheeni, atta, dal, tel, maggi, doodh and about 25 more) are already
  understood by name, but they only appear in Stock once you add stock or order them. Add
  any other item with **+ Naya item** in the Stock tab; tap an item to change its stock or rate.
- Settings → "Sab mitaakar naya shuru karein" wipes everything and asks again.
- Browsers only allow the mic on `localhost` or `https`. On any other address, type
  commands or tap the example chips instead.
- No Docker? `pip install -r requirements.txt && uvicorn app.main:app --port 3000`

## Talking to it

- **Hold** the mic (or Space) for as long as you're speaking. Pauses don't cut you off; it
  stops when you let go. Sliding your finger off the button doesn't stop it either.
- **Tap** once to talk hands-free: it keeps listening through short pauses and finishes
  about 2.5 seconds after you stop, or when you tap again.
- Chrome's speech recognition ends on its own at pauses; BiZFlow restarts it quietly and
  joins everything you said into one sentence.

## Shop flows

| Owner says (or taps) | BiZFlow does |
|---|---|
| "Aaj ka hisaab batao" | "2 order pending, 1 mein maal kam. Aaj aana hai: Bansal (Maggi). Late: Jain Oil Mill. Kam stock: Maggi. Date nikal gayi: Rakesh Sharma ₹2,000..." |
| "Ramesh Traders ka order likho, 20 kilo cheeni aur 10 packet Parle-G, udhaar pe" | ORDER card with stock checked line by line, bill, udhaar yes/no. |
| WhatsApp paste: "20 kg cheeni, 10 packet Parle-G, 5 kg atta" | Same ORDER card, marked as WhatsApp. |
| "Ramesh ka order deliver ho gaya" | Delivers what's reserved; the bill goes into Ramesh's khata if udhaar; anything short becomes a new pending order. |
| "Cheeni kitni hai?" / "Kya khatam ho raha hai?" | Stock left, and when more is coming and from whom. Flags low items with no supplier order. |
| "Gupta ji ne bola 2 bori cheeni Thursday ko aayegi" | PROMISE card (2 bori = 100 kilo), saved with the date. |
| "Gupta ji ki cheeni aa gayi" | ARRIVAL card. Stock goes up, waiting orders are filled first: "Ramesh Traders ka order ab poora ho gaya." |
| "Jain ji ko yaad dilao" | Polite WhatsApp follow-up for late goods. |
| "50 kilo chawal aa gaya" | Adds stock. |

Several items in one sentence are all kept ("2 packet maggi aur 3 packet kurkure"). An item
the shop hasn't sold before is created from how it's said ("20 packet Bikaji Bhujia stock
mein daalo"); a unit word is needed so a customer's name isn't taken for an item. Rates can
be spoken too: "50 packet maggi aaya, 10 rupaye per packet" saves the stock and the rate.
The tab you're on settles unclear sentences: "30 packet bhujia" adds stock on the Stock
tab and becomes a supplier promise on the Supplier tab; clear words ("order", "aa gaya",
"aayega", "udhaar") always win.

**Several people in one sentence** are kept apart: "Gupta ji se 20 packet Bisleri, aur
Bansal ji se 50 packet Maggi" gives one card with a section for Gupta and one for Bansal,
saved together with one "haan". It works the same for the khata ("Mohan ne 500 diye aur
Sunil ko 300 udhaar"), orders and questions. A verb said once at the end is shared:
"Mohan ne 500 aur Rakesh ne 300 diye". See `app/multi.py`.

Units are understood: kilo, gram, bori (50 kg), quintal, packet, darjan, peti, litre,
and half/quarter ("aadha kilo", "dedh kilo", "2.5 kilo").

## Khata flow (end to end)

| Owner says | BiZFlow does |
|---|---|
| "Sunil ko 4000 udhaar diye, 10 December tak" | Card: **DIYA ₹4,000 · Sunil · 10 December**. Reads it back: "Save karun?" |
| "Haan" | Saves. "Likh liya. Sunil ka ab ₹4,000 baaki hai, 10 December tak." |
| "Mohan ne 2000 de diye" | Card: **MILA ₹2,000**. After "haan": "Mohan ka ab ₹3,000 baaki hai." |
| "Mohan ka kitna baaki hai?" | "Mohan ka ₹3,000 baaki hai, 14 December tak." |
| "Kiska paisa due hai?" | Total owed, who is overdue, who is due this week. |
| "Mohan ko yaad dilao" | Drafts a warm reminder with the shop's UPI ID, reads it aloud. The owner edits or approves it, then it opens in WhatsApp (as a voice note too, with a Sarvam key). |
| "Galat ho gaya" | Undoes the last entry. |

**Nothing that changes money is saved straight from speech.** Every credit, payment and
date change shows a confirmation card first.

How to talk to it:
- **Hold** the mic, speak, release. Or **tap once** and it stops when you pause.
- On a laptop, **hold Space** to talk, **Enter** = haan, **Esc** = nahi.

## When things go wrong

| Problem | What BiZFlow does |
|---|---|
| Shop noise, chatter | Push-to-talk (no wake word, so chatter can't trigger it). Mic is muted while BiZFlow speaks. With Sarvam: noise suppression + echo cancellation + a voice-activity check that throws away noise-only clips. |
| Hindi, Hinglish, Devanagari, English | Chrome's Hindi recognition returns Devanagari, typing gives Latin. Both are turned into the same tokens. Hindi numbers (dedh, dhai, saadhe teen hazaar), units and dates (kal, parson, 15 tarikh) are understood. |
| Self-correction | Say it again or tap the name/amount to fix it. "Galat ho gaya" undoes. |
| Sound-alike numbers (saat 7 / saath 60) | Amount is shown in big digits and highlighted yellow when risky. |
| "Mohan ne diye" vs "Mohan ko diye" | Opposite meanings, so cards are colour-coded: red **DIYA**, green **MILA**. |
| Unsure name | Highlighted yellow. Tap it to pick the right person. BiZFlow **remembers** the spoken form, so the same mishearing is fixed next time. |
| Two matches ("Sharma ji") | Asks "Rakesh Sharma ya Vinod Sharma?" with buttons. |
| New name | "Suresh naya customer hai. Khata bana ke likhun?" |
| Missing detail | Asks only for that: "Kitne rupaye?", then listens for the answer. |
| Big amounts (₹10,000+) | A spoken "haan" isn't enough. Needs a tap. |
| Couldn't hear / nonsense | "Thoda shor hai, ek baar phir boliye." After two misses, a text box opens. |
| Reminder sent too often | Warns if one went out in the last 3 days (protects the relationship). |
| No mic / unsupported browser | Text box and example chips always work. |

## Optional keys (upgrades, not requirements)

Copy `.env.example` to `.env`, fill in what you have, and restart.

| Key | What it upgrades | Without it |
|---|---|---|
| `SARVAM_API_KEY` | Saaras speech-to-text (built for Indian accents, noise, code-mixing; customer names sent as keyterms) and Bulbul Indian voices. Reminders get an MP3 voice note. | Browser speech recognition and voice. Reminders go as text, and the app says "SARVAM_API_KEY not set". |
| `LLM_API_KEY` (+ `LLM_BASE_URL`, `LLM_MODEL`) | An LLM backup for sentences the rules can't parse. Any OpenAI-compatible API. | Built-in Hinglish rules only. |

The LLM only extracts fields as JSON. Balances, replies and saving always stay in our own
code, so it can never invent a number in the khata.

## How it's built

```
app/
  main.py      FastAPI routes; serves the page at / and the API under /api
  parser.py    Hinglish/Devanagari understanding: intent, name, amount, due date (no key needed)
  khata.py     The khata flow: command -> question, confirmation card, answer or reminder
  ops.py       Orders, stock, suppliers and the daily briefing (tried before the khata rules)
  store.py     SQLite tables for items, orders (with reserved stock), suppliers, promises
  replies.py   Everything BiZFlow says, romanized for the screen + Devanagari for the voice
  db.py        SQLite: people, entries, reminders, activity, settings (demo data on first start)
  sarvam.py    Optional Sarvam Saaras (speech-to-text) and Bulbul (voice)
  llm.py       Optional LLM backup (OpenAI-compatible)
  config.py    Settings from environment variables
static/
  index.html, style.css, app.js   Tabs (Aaj, Orders, Stock, Supplier, Khata), mic, cards. Plain JS, no build step.
tests/         128 tests: parser (Latin + Devanagari), orders/stock/suppliers, the full API flow, the LLM backup
```

Main API: `POST /api/command` (text -> what to show and say), `POST /api/confirm`,
`POST /api/setup`, `POST /api/start-over`, `POST /api/items`, `PUT /api/items/{id}`,
`POST /api/undo`, `GET /api/summary`, `GET /api/briefing`, `POST /api/orders/{id}/deliver`,
`POST /api/orders/{id}/cancel`, `POST /api/promises/{id}/arrived`, `POST /api/promises/{id}/remind`,
`POST /api/reminders`, `POST /api/stt`, `POST /api/speak`.

Run the tests:

```bash
pip install -r requirements-dev.txt
pytest
```

## Honest limits

- Browser speech recognition works best in Chrome/Edge and needs internet.
- The built-in rules cover common khata sentences, not every way of speaking. The LLM key
  covers more.
- One shop, one phone: there are no logins or multi-user sync yet.
- WhatsApp orders are pasted in, not read straight from WhatsApp (that needs the WhatsApp
  Business API and a verified number).
- Stock is what the owner tells it; there's no billing-machine or barcode sync.

/* BiZFlow frontend. Plain JavaScript, no build step.
 *
 * The core loop:
 *   hold the mic -> speech to text -> POST /api/command -> show and speak the reply
 *   money? -> confirmation card -> owner says "haan" (or taps) -> POST /api/confirm
 *
 * Speech to text: the browser's own recognition (Chrome / Edge, free, no key),
 *                 or Sarvam Saaras through our server when SARVAM_API_KEY is set.
 * Voice replies:  the browser's Hindi voice, or Sarvam Bulbul with a key.
 */
"use strict";

// ================================================================ helpers

const $ = (id) => document.getElementById(id);

/** Build DOM safely (no innerHTML, so names and transcripts can't inject markup). */
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const store = {
  get(key, fallback) { try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(key, value); } catch { /* private mode */ } },
};

const inr = (n) => (n < 0 ? "-" : "") + "₹" + Math.abs(n).toLocaleString("en-IN");
const isTouch = () => window.matchMedia("(pointer: coarse)").matches;

function shortDate(iso) {
  if (!iso) return "";
  const d = new Date(iso.length <= 10 ? iso + "T00:00:00" : iso);
  return d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}

function feedTime(iso) {
  const d = new Date(iso);
  const today = new Date().toDateString() === d.toDateString();
  return today ? d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" }) : shortDate(iso);
}

function initials(name) {
  return name.split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase();
}

async function api(path, { method = "GET", body } = {}) {
  const options = { method, headers: {} };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  let data = null;
  try { data = await response.json(); } catch { /* not JSON */ }
  if (!response.ok) {
    const detail = data && data.detail;
    const error = new Error(typeof detail === "string" ? detail : `Server error ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return data;
}

// ================================================================ state

const state = {
  status: null,      // which voice / understanding engines are active
  summary: null,     // home screen data
  pending: null,     // a question BiZFlow asked ("Kitne rupaye?")
  lastText: "",      // last thing the owner said
  action: null,      // action waiting on the confirmation card
  session: null,     // active mic session
  yesNo: null,       // short "haan / nahi" listening session
  reminder: null,
  reminderStale: false,
  busy: false,
  fails: 0,          // failed tries in a row: after 2 we open the text box
  lang: "hi-IN",      // set from the language chosen on first open
  pickedLang: "",
};

const EXAMPLES = {
  aaj: ["Aaj ka hisaab batao", "Kya khatam ho raha hai?", "Kaunse order pending hain?", "Kiska paisa due hai?"],
  orders: ["Ramesh Traders ka order likho, 20 kilo cheeni aur 10 packet Parle-G, udhaar pe",
           "Sunil ka order 5 kilo atta aur 2 packet maggi", "Ramesh ka order deliver ho gaya",
           "Kaunse order pending hain?", "Mohan ka order cancel karo"],
  stock: ["Cheeni kitni hai?", "Kya khatam ho raha hai?", "50 kilo chawal aa gaya", "Maggi kitni bachi hai?"],
  suppliers: ["Gupta ji ne bola 2 bori cheeni Thursday ko aayegi", "Bansal ka maal aa gaya",
              "Jain ji ko yaad dilao", "Kis supplier se maal aana hai?"],
  khata: ["Sunil ko 4000 udhaar diye, 10 December tak", "Mohan ne 2000 de diye", "Mohan ka kitna baaki hai?",
          "Kiska paisa due hai?", "Mohan ko yaad dilao", "Galat ho gaya"],
};

const TABS = ["aaj", "orders", "stock", "suppliers", "khata"];

// Screen words in Hindi (Devanagari). Hinglish and English keep the Roman text in the HTML.
const HINDI = {
  tab_aaj: "आज", tab_orders: "ऑर्डर", tab_stock: "स्टॉक", tab_suppliers: "सप्लायर", tab_khata: "खाता",
  try: "बोल के देखिए", try_sub: "टैप करके भी चला सकते हैं", plan: "आज का प्लान",
  w_name_title: "आपका नाम क्या है?", w_name_sub: "BiZFlow आपको इसी नाम से बुलाएगा। दुकान का नाम रिमाइंडर में जाता है।",
  w_owner: "आपका नाम", w_shop: "दुकान का नाम", w_upi: "UPI ID (ज़रूरी नहीं, रिमाइंडर में जाता है)",
  w_start: "शुरू करें", w_back: "← भाषा बदलें", w_demo: "डेमो दुकान के साथ देखें",
};
const ROMAN = {};

const language = () => state.summary?.shop?.language || state.pickedLang || "";
const isHindi = () => language() === "hi";
/** What to show on screen: Devanagari for Hindi, Roman for Hinglish and English. */
const shown = (res) => (isHindi() && res.reply_speech ? res.reply_speech : res.reply_text);

function applyLanguage() {
  const lang = language();
  state.lang = lang === "en" ? "en-IN" : "hi-IN";   // what the mic listens for
  document.documentElement.lang = lang === "en" ? "en" : "hi";
  document.querySelectorAll("[data-t]").forEach((node) => {
    const key = node.dataset.t;
    if (!(key in ROMAN)) ROMAN[key] = node.textContent;
    node.textContent = isHindi() && HINDI[key] ? HINDI[key] : ROMAN[key];
  });
}

// ---------- first open: pick a language, then a name. The shop starts empty.

function showWelcome() {
  $("welcome").classList.remove("hidden");
  $("stepLang").classList.remove("hidden");
  $("stepName").classList.add("hidden");
}

function pickLanguage(lang) {
  state.pickedLang = lang;
  applyLanguage();
  $("stepLang").classList.add("hidden");
  $("stepName").classList.remove("hidden");
  $("wOwner").focus();
}

async function finishSetup(demo) {
  const owner = $("wOwner").value.trim();
  if (!owner) { $("wOwner").focus(); toast(isHindi() ? "अपना नाम लिखिए" : "Apna naam likhiye"); return; }
  try {
    const summary = await api("/api/setup", { method: "POST", body: {
      language: state.pickedLang, owner_name: owner, shop_name: $("wShop").value.trim(),
      upi_id: $("wUpi").value.trim(), demo } });
    $("welcome").classList.add("hidden");
    render(summary);
    showTab("aaj");
    const hiText = `नमस्ते ${owner} जी! मैं BiZFlow हूँ। Mic दबाइए और बोलिए, जैसे: सुनील को 500 उधार दिए।`;
    const text = `Namaste ${owner} ji! Main BiZFlow hoon. Mic dabaiye aur boliye, jaise: "Sunil ko 500 udhaar diye".`;
    bubble(isHindi() ? hiText : text, "reply");
    Speaker.say(text, hiText);
  } catch (error) { toast(error.message); }
}

function showTab(name, { scroll = false } = {}) {
  if (!TABS.includes(name)) return;
  state.tab = name;
  store.set("bizflow.tab", name);
  document.querySelectorAll(".tab").forEach((t) => {
    const on = t.dataset.tab === name;
    t.classList.toggle("active", on);
    t.setAttribute("aria-selected", on ? "true" : "false");
  });
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("hidden", p.id !== `panel-${name}`));
  $("examples").replaceChildren(...EXAMPLES[name].map((example) =>
    el("button", { class: "chip", type: "button", text: example, onclick: () => sendCommand(example) })));
  if (scroll) document.querySelector(".tabs").scrollIntoView({ behavior: "smooth", block: "start" });
}

// ================================================================ rendering

function render(summary) {
  state.summary = summary;
  applyLanguage();
  const shop = summary.shop;
  $("shopName").textContent = [shop.owner_name && `${shop.owner_name} ji`, shop.shop_name || "Voice dukaan"]
    .filter(Boolean).join(" · ");
  $("totalBaaki").textContent = summary.total_text;
  $("dueWeek").textContent = summary.due_week_text;
  $("overdueCount").textContent = summary.overdue;
  $("people").replaceChildren(...(summary.people.length ? summary.people.map(personRow)
    : [el("li", { class: "empty", text: "Abhi koi khata nahi. Boliye: \"Sunil ko 500 udhaar diye\"" })]));
  $("feed").replaceChildren(...summary.feed.slice(0, 12).map((item) =>
    el("li", {}, el("span", {}, el("b", { text: item.text })), el("time", { text: feedTime(item.created_at) }))));
  $("peopleList").replaceChildren(...summary.people.map((p) => el("option", { value: p.name })));

  // Aaj
  const b = summary.briefing;
  $("briefList").replaceChildren(...b.points.map((pt) =>
    el("li", { class: `pt ${pt.icon}` }, el("button", { class: "pt-btn", type: "button", text: isHindi() && pt.hi ? pt.hi : pt.text,
      onclick: () => showTab(pt.icon === "today" ? "aaj" : pt.icon, { scroll: true }) }))));
  const low = summary.items.filter((i) => i.low).length;
  $("statOrders").textContent = summary.orders.length;
  $("statLow").textContent = low;
  $("statComing").textContent = summary.promises.length;
  $("statBaaki").textContent = summary.total_text;
  setBadge("badgeOrders", summary.orders.length);
  setBadge("badgeStock", low);
  setBadge("badgeSuppliers", summary.promises.filter((p) => p.status === "overdue" || p.status === "today").length);
  setBadge("badgeKhata", summary.overdue);

  // Orders, stock, suppliers
  $("orders").replaceChildren(...(summary.orders.length ? summary.orders.map(orderCard)
    : [el("li", { class: "empty", text: "Koi order pending nahi. Boliye: \"Ramesh ka order, 20 kilo cheeni\"" })]));
  $("items").replaceChildren(...(summary.items.length ? summary.items.map(itemRow)
    : [el("li", { class: "empty", text: "Stock khaali hai. Boliye: \"50 kilo cheeni aa gayi\", ya + Naya item dabaiye." })]));
  $("promises").replaceChildren(...(summary.promises.length ? summary.promises.map(promiseCard)
    : [el("li", { class: "empty", text: "Kisi supplier se maal aana baaki nahi." })]));
}

function setBadge(id, n) {
  const b = $(id);
  b.textContent = n ? String(n) : "";
  b.classList.toggle("hidden", !n);
}

function orderCard(o) {
  const src = o.source === "whatsapp" ? "WhatsApp" : "Call / counter";
  return el("li", { class: "card" + (o.short ? " short" : "") },
    el("div", { class: "card-head" },
      el("b", { text: o.customer }),
      el("span", { class: "muted", text: `${src} · ${feedTime(o.created_at)}${o.on_credit ? " · udhaar" : ""}` })),
    el("ul", { class: "lines" }, o.lines.map((l) =>
      el("li", { class: l.short ? "warn" : "" }, el("span", { text: `${l.qty_text} ${l.name}` }),
        el("span", { text: l.short ? `${l.short_text} kam` : "ready" })))),
    el("div", { class: "btn-row tight" },
      el("button", { class: "btn ghost small", type: "button", text: "Cancel", onclick: () => buttonAction(`/api/orders/${o.id}/cancel`) }),
      el("button", { class: "btn primary small", type: "button", text: o.short ? "Jo hai woh bhejo" : "Deliver",
                     onclick: () => buttonAction(`/api/orders/${o.id}/deliver`) })));
}

function itemRow(i) {
  return el("li", { class: "card row-card" + (i.low ? " short" : ""), role: "button", tabindex: "0",
                    onclick: () => openItem(i), onkeydown: (e) => { if (e.key === "Enter") openItem(i); } },
    el("div", { class: "person-main" },
      el("div", { class: "person-name", text: i.name }),
      el("div", { class: "person-due" + (i.low ? " overdue" : ""),
                  text: i.low ? (i.coming ? `Kam hai · aa raha: ${i.coming}` : "Kam hai · koi supplier order nahi") : (i.coming ? `Aa raha: ${i.coming}` : `₹${i.price} / ${i.unit}`) })),
    el("span", { class: "person-bal", text: i.qty_text }));
}

function promiseCard(p) {
  const label = p.status === "overdue" ? `Late · ${p.due_text}` : p.status === "today" ? "Aaj aana hai" : p.due_text;
  return el("li", { class: "card" + (p.status === "overdue" ? " short" : "") },
    el("div", { class: "card-head" }, el("b", { text: p.supplier }),
      el("span", { class: `person-due ${p.status}`, text: label })),
    el("div", { class: "goods", text: p.goods }),
    el("div", { class: "btn-row tight" },
      el("button", { class: "btn ghost small", type: "button", text: "Yaad dilao", onclick: () => buttonAction(`/api/promises/${p.id}/remind`) }),
      el("button", { class: "btn primary small", type: "button", text: "Maal aa gaya", onclick: () => buttonAction(`/api/promises/${p.id}/arrived`) })));
}

const UNITS = { kg: "kilo", packet: "packet", litre: "litre", piece: "piece", bottle: "bottle", box: "dabba" };

function openItem(i) {
  const qty = el("input", { type: "number", inputmode: "decimal", min: "0", step: "any", value: String(i.qty) });
  const price = el("input", { type: "number", inputmode: "numeric", min: "0", value: String(i.price) });
  const low = el("input", { type: "number", inputmode: "decimal", min: "0", step: "any", value: String(i.low_level) });
  openSheet(
    el("h3", { id: "sheetTitle", text: i.name }),
    el("p", { class: "kv", text: `Abhi: ${i.qty_text}${i.coming ? ` · aa raha: ${i.coming}` : ""}` }),
    el("label", { class: "field" }, `Stock (${UNITS[i.unit]})`, qty),
    el("label", { class: "field" }, `Rate ₹ / ${UNITS[i.unit]} (bill isi se banta hai)`, price),
    el("label", { class: "field" }, `Kam stock ki seema (${UNITS[i.unit]})`, low),
    el("div", { class: "btn-row" },
      el("button", { class: "btn ghost", text: "Band karein", onclick: closeSheet }),
      el("button", { class: "btn primary", text: "Save", onclick: async () => {
        try {
          render(await api(`/api/items/${i.id}`, { method: "PUT", body: {
            qty: Number(qty.value || 0), price: Math.round(Number(price.value || 0)), low_level: Number(low.value || 0) } }));
          closeSheet();
          toast(`${i.name} save ho gaya`);
        } catch (error) { toast(error.message); }
      } })),
  );
}

function openNewItem() {
  const name = el("input", { maxlength: "40", placeholder: "Kurkure", required: "" });
  const unit = el("select", {}, Object.entries(UNITS).map(([v, t]) => el("option", { value: v, text: t })));
  unit.value = "packet";
  const price = el("input", { type: "number", inputmode: "numeric", min: "0", placeholder: "20" });
  const low = el("input", { type: "number", inputmode: "decimal", min: "0", placeholder: "10" });
  openSheet(
    el("h3", { id: "sheetTitle", text: "Naya item" }),
    el("p", { class: "kv", text: "Cheeni, atta, dal, tel, maggi jaise aam item pehle se samajh aate hain. Yahan apna koi aur item jodiye." }),
    el("label", { class: "field" }, "Naam", name),
    el("label", { class: "field" }, "Kis mein bikta hai", unit),
    el("label", { class: "field" }, "Rate ₹", price),
    el("label", { class: "field" }, "Kam stock ki seema", low),
    el("div", { class: "btn-row" },
      el("button", { class: "btn ghost", text: "Band karein", onclick: closeSheet }),
      el("button", { class: "btn primary", text: "Jodiye", onclick: async () => {
        if (!name.value.trim()) { name.focus(); return; }
        try {
          render(await api("/api/items", { method: "POST", body: { name: name.value.trim(), unit: unit.value,
            price: Math.round(Number(price.value || 0)), low_level: Number(low.value || 0) } }));
          closeSheet();
          toast(`${name.value.trim()} jod diya. Ab boliye: "20 packet ${name.value.trim()} aa gaya"`);
        } catch (error) { toast(error.message); }
      } })),
  );
}

async function buttonAction(path) {
  if (state.busy) return;
  setBusy(true);
  try {
    const res = await api(path, { method: "POST" });
    setBusy(false);
    await handleResponse(res);
  } catch (error) { setBusy(false); toast(error.message); }
}

function personRow(p) {
  let due;
  if (p.balance > 0) {
    if (p.status === "overdue") due = `Date nikal gayi · ${p.due_text}`;
    else if (p.status === "today") due = "Aaj due hai";
    else due = p.due_text ? `${p.due_text} tak` : "Koi date nahi";
  } else {
    due = p.balance === 0 ? "Hisaab saaf" : "Advance jama";
  }
  const amount = p.balance > 0 ? p.balance_text : p.balance === 0 ? "✓" : inr(-p.balance) + " adv";
  return el("li", {}, el("button", { class: "person", "data-id": p.id, onclick: () => openPerson(p.id) },
    el("span", { class: "avatar", text: initials(p.name) }),
    el("span", { class: "person-main" },
      el("div", { class: "person-name", text: p.name }),
      el("div", { class: `person-due ${p.status || ""}`, text: due })),
    el("span", { class: "person-bal" + (p.balance <= 0 ? " clear" : ""), text: amount })));
}

function flashRow(personId) {
  const row = document.querySelector(`.person[data-id="${personId}"]`);
  if (!row) return;
  row.classList.remove("flash");
  void row.offsetWidth; // restart the animation
  row.classList.add("flash");
  row.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function chip(text, kind, onclick) {
  return el("button", { class: `chip-status ${kind}`, text, onclick, type: "button" });
}

function renderEngine() {
  const s = state.status;
  const mode = inputMode();
  const chips = [];
  if (mode === "sarvam") chips.push(chip("Voice: Sarvam Saaras", "ok"));
  else if (mode === "browser") chips.push(chip("Voice: browser (free)", "ok"));
  else chips.push(chip(window.isSecureContext ? "Voice: Chrome / Edge chahiye" : "Mic: localhost ya HTTPS chahiye", "warn"));
  chips.push(chip(s.understanding === "rules" ? "Samajh: Hinglish rules" : `Samajh: ${s.understanding}`, "ok"));
  if (s.notes.length) chips.push(chip("API keys not set · free mode", "warn", openSettings));
  $("engineBar").replaceChildren(...chips);
}

function defaultHint() {
  if (inputMode() === "none") return "Voice nahi mil rahi: niche type karein ya examples tap karein";
  return isTouch() ? "Dabaa ke rakhiye jab tak bol rahe hain, ya ek baar tap karein"
    : "Mic ya Space dabaa ke rakhiye jab tak bol rahe hain";
}

function setMic(mode) {
  const mic = $("micBtn");
  mic.classList.toggle("listening", mode === "listening");
  mic.classList.toggle("busy", mode === "busy");
  $("micHint").textContent = mode === "listening" ? "Bol dijiye… chhodte hi bhej denge"
    : mode === "busy" ? "Samajh raha hoon…" : defaultHint();
}

function setBusy(busy) {
  state.busy = busy;
  setMic(busy ? "busy" : "idle");
}

function bubble(text, kind = "reply") {
  const labels = { listening: "Sun raha hoon", heard: "Aapne kaha", reply: "BiZFlow",
                   ask: "BiZFlow", warn: "BiZFlow" };
  const b = $("bubble");
  b.className = `bubble ${kind}`;
  b.replaceChildren(el("span", { class: "who", text: labels[kind] || "" }), text);
}

let toastTimer;
function toast(message, ms = 3500) {
  const t = $("toast");
  t.textContent = message;
  t.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), ms);
}

function meter(level) {
  $("meterBar").style.width = `${Math.min(100, Math.round(level * 900))}%`;
}

function showTextForm(focus) {
  $("textForm").classList.remove("hidden");
  if (focus) $("textInput").focus();
}

function chime(ok = true) {
  try {
    const ctx = chime.ctx || (chime.ctx = new (window.AudioContext || window.webkitAudioContext)());
    (ok ? [660, 880] : [330, 247]).forEach((freq, i) => {
      const t = ctx.currentTime + i * 0.12;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.exponentialRampToValueAtTime(0.16, t + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.18);
      osc.connect(gain).connect(ctx.destination);
      osc.start(t);
      osc.stop(t + 0.2);
    });
  } catch { /* sound is optional */ }
}

// ================================================================ voice out

const Speaker = {
  voices: [],
  audio: null,

  init() {
    if (!("speechSynthesis" in window)) return;
    const load = () => { this.voices = speechSynthesis.getVoices(); };
    load();
    speechSynthesis.addEventListener?.("voiceschanged", load);
  },

  hindiVoice() {
    return this.voices.find((v) => v.lang === "hi-IN")
      || this.voices.find((v) => (v.lang || "").toLowerCase().startsWith("hi"));
  },

  stop() {
    try { speechSynthesis.cancel(); } catch { /* not supported */ }
    if (this.audio) { this.audio.pause(); this.audio = null; }
  },

  /** Speak a reply. `speech` is the Devanagari version, `text` the romanized one. */
  async say(text, speech) {
    this.stop();
    if (state.status?.tts === "sarvam") {
      try {
        const audio = await api("/api/speak", { method: "POST", body: { text: speech || text } });
        await this.playBase64(audio.base64, audio.mime);
        return;
      } catch { /* fall back to the browser's voice */ }
    }
    await this.browser(text, speech);
  },

  browser(text, speech) {
    return new Promise((resolve) => {
      if (!("speechSynthesis" in window)) return resolve();
      const voice = this.hindiVoice();
      // A Hindi voice reads Devanagari well; without one, read the romanized text.
      const utterance = new SpeechSynthesisUtterance(voice ? (speech || text) : text);
      if (voice) { utterance.voice = voice; utterance.lang = voice.lang; } else utterance.lang = "en-IN";
      let finished = false;
      const done = () => { if (!finished) { finished = true; resolve(); } };
      utterance.onend = done;
      utterance.onerror = done;
      setTimeout(done, 2000 + utterance.text.length * 95); // never hang the flow
      speechSynthesis.speak(utterance);
    });
  },

  playBase64(base64, mime) {
    return new Promise((resolve) => {
      const audio = new Audio(`data:${mime};base64,${base64}`);
      this.audio = audio;
      audio.onended = resolve;
      audio.onerror = resolve;
      audio.play().catch(resolve);
    });
  },
};

// ================================================================ voice in

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;

function inputMode() {
  if (!window.isSecureContext) return "none";  // browsers only allow the mic on localhost / HTTPS
  if (state.status?.stt === "sarvam" && !state.sarvamFailed
      && navigator.mediaDevices?.getUserMedia && window.MediaRecorder) return "sarvam";
  if (SR) return "browser";
  return "none";
}

/** Browser speech recognition (Chrome sends audio to Google's free service). */
// How listening ends:
//   held (finger / Space down): never on a pause. Only when released, or after 90 s.
//   tapped: until the next tap, or a long pause (PAUSE_MS) after the owner has spoken.
const PAUSE_MS = 2500;
const MAX_LISTEN_MS = 90000;
const micHeld = () => state.micHeld === true;

/**
 * Browser speech recognition that doesn't cut the owner off.
 * Chrome ends a recognition session at the first pause (and after about a minute
 * even in continuous mode), so we run it continuously and quietly restart it
 * until the owner is actually done, keeping every phrase heard so far.
 */
function listenBrowser({ lang, onInterim } = {}) {
  let recognition = null;
  let heardSomething = false;
  let stopRequested = false;
  let watcher = null;
  const started = performance.now();
  let lastHeard = started;

  const promise = new Promise((resolve) => {
    let finalText = "";
    let interim = "";
    let confidence = null;
    let error = null;
    let settled = false;
    let restarts = 0;

    const finish = () => {
      if (settled) return;
      settled = true;
      clearInterval(watcher);
      const text = (finalText + " " + interim).replace(/\s+/g, " ").trim();
      resolve({ text, confidence, error: text ? null : error });
    };

    const begin = () => {
      recognition = new SR();
      recognition.lang = lang || "hi-IN";
      recognition.interimResults = true;
      recognition.continuous = true;
      recognition.maxAlternatives = 1;
      recognition.onresult = (event) => {
        interim = "";
        for (let i = event.resultIndex; i < event.results.length; i++) {
          const result = event.results[i];
          if (result.isFinal) {
            finalText += result[0].transcript + " ";
            confidence = result[0].confidence || confidence;
          } else {
            interim += result[0].transcript;
          }
        }
        lastHeard = performance.now();
        if ((finalText + interim).trim()) heardSomething = true;
        if (onInterim) onInterim((finalText + interim).replace(/\s+/g, " ").trim());
      };
      recognition.onerror = (event) => {
        // "no-speech" and "aborted" during a long hold are normal; keep going
        if (!["no-speech", "aborted"].includes(event.error)) error = event.error;
        if (["not-allowed", "service-not-allowed", "audio-capture", "network"].includes(event.error)) {
          stopRequested = true;
        }
      };
      recognition.onend = () => {
        // a phrase that was cut off by the browser still counts
        if (interim.trim()) { finalText += interim + " "; interim = ""; }
        const elapsed = performance.now() - started;
        const keepGoing = !stopRequested && elapsed < MAX_LISTEN_MS && restarts < 40 &&
          (micHeld() || !heardSomething || performance.now() - lastHeard < PAUSE_MS);
        if (keepGoing) {
          restarts += 1;
          try { begin(); return; } catch { /* fall through and finish */ }
        }
        finish();
      };
      recognition.start();
    };

    try {
      begin();
    } catch {
      settled = true;
      resolve({ text: "", error: "start-failed" });
      return;
    }

    // Decide when a tapped (not held) session is over.
    watcher = setInterval(() => {
      const now = performance.now();
      const pausedLong = heardSomething && now - lastHeard > PAUSE_MS;
      const nothingAtAll = !heardSomething && now - started > 8000;
      if (now - started > MAX_LISTEN_MS || (!micHeld() && (pausedLong || nothingAtAll))) {
        stopRequested = true;
        try { recognition.stop(); } catch { finish(); }
      }
    }, 200);
  });

  return {
    promise,
    spoke: () => heardSomething,
    stop: () => { stopRequested = true; try { recognition.stop(); } catch { /* already stopped */ } },
    abort: () => { stopRequested = true; try { recognition.abort(); } catch { /* already stopped */ } },
  };
}

/** Record with noise suppression, stop on silence, send to Sarvam via our server. */
async function listenSarvam({ maxMs = MAX_LISTEN_MS, onLevel } = {}) {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 1024;
  ctx.createMediaStreamSource(stream).connect(analyser);
  const type = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"].find((t) => MediaRecorder.isTypeSupported?.(t));
  const recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
  const chunks = [];
  recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };

  // Simple voice activity detection: learn the room's noise level for 300 ms,
  // then treat anything clearly louder as speech.
  const samples = new Float32Array(analyser.fftSize);
  let noise = 0.01;
  let spoke = false;
  let lastVoice = performance.now();
  let stopped = false;
  const started = performance.now();
  const stop = () => { if (!stopped) { stopped = true; if (recorder.state !== "inactive") recorder.stop(); } };

  const tick = () => {
    if (stopped) return;
    analyser.getFloatTimeDomainData(samples);
    let sum = 0;
    for (const s of samples) sum += s * s;
    const rms = Math.sqrt(sum / samples.length);
    if (onLevel) onLevel(rms);
    const now = performance.now();
    const elapsed = now - started;
    if (elapsed < 300) {
      noise = Math.max(0.004, noise * 0.8 + rms * 0.2);
    } else if (rms > Math.max(noise * 3, 0.02)) {
      spoke = true;
      lastVoice = now;
    } else {
      noise = noise * 0.98 + rms * 0.02;
      // held: only releasing the mic ends it; tapped: a long pause does
      if (!micHeld() && spoke && now - lastVoice > PAUSE_MS) stop();
      if (!micHeld() && !spoke && elapsed > 8000) stop();
    }
    if (elapsed > maxMs) stop();
    requestAnimationFrame(tick);
  };

  const promise = new Promise((resolve) => {
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      ctx.close().catch(() => {});
      if (!spoke) return resolve({ text: "", error: "no-speech" });
      const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
      const form = new FormData();
      form.append("audio", blob, blob.type.includes("mp4") ? "speech.mp4" : "speech.webm");
      try {
        const result = await api("/api/stt", { method: "POST", body: form });
        resolve({ text: result.transcript || "", confidence: null });
      } catch (error) {
        resolve({ text: "", error: "server:" + error.message });
      }
    };
  });
  recorder.start();
  tick();
  return { promise, stop, spoke: () => spoke, abort: () => { spoke = false; stop(); } };
}

const MIC_ERRORS = {
  "no-speech": "Kuch sunai nahi diya. Mic ke paas boliye.",
  "audio-capture": "Mic nahi mila. Mic check kijiye, ya type karke chalaiye.",
  "not-allowed": "Mic ki permission dijiye (address bar mein mic icon).",
  "service-not-allowed": "Browser ne voice band rakhi hai. Type karke chalaiye.",
  "network": "Browser voice ko internet chahiye. Abhi type karke bhejiye.",
  "language-not-supported": "Ye bhasha browser mein nahi hai. Settings mein English chuniye.",
  "start-failed": "Mic shuru nahi ho paya. Ek baar phir dabaiye.",
};

function handleMicError(code) {
  if (code === "aborted") { setMic("idle"); return; }
  if (code.startsWith("server:") && SR) {
    // Sarvam is down or the key is wrong: switch to the browser's free recognition.
    state.sarvamFailed = true;
    renderEngine();
    toast("Sarvam se jawab nahi aaya, ab browser voice se chala rahe hain. Phir se boliye.");
  }
  state.fails += 1;
  const message = MIC_ERRORS[code]
    || (code.startsWith("server:") ? `Sarvam se jawab nahi aaya: ${code.slice(7)}` : "Mic mein dikkat aayi. Phir se koshish karein.");
  bubble(message, "warn");
  if (code === "no-speech") Speaker.say("Thoda shor hai, ek baar phir boliye.", "थोड़ा शोर है, एक बार फिर बोलिए।");
  if (state.fails >= 2 || ["not-allowed", "network", "service-not-allowed", "audio-capture"].includes(code)) {
    showTextForm(true);
  }
}

async function startListening() {
  const mode = inputMode();
  if (mode === "none") {
    showTextForm(true);
    toast(window.isSecureContext
      ? "Is browser mein voice nahi hai. Chrome ya Edge use karein, ya type karein."
      : "Mic ke liye localhost ya HTTPS chahiye. Abhi type karke chalaiye.");
    return;
  }
  Speaker.stop();
  cancelYesNo();
  setMic("listening");
  bubble("…", "listening");
  try {
    state.session = mode === "sarvam"
      ? await listenSarvam({ onLevel: meter })
      : listenBrowser({ lang: state.lang, onInterim: (t) => bubble(t || "…", "listening") });
  } catch (error) {
    state.session = null;
    setMic("idle");
    handleMicError(error && error.name === "NotAllowedError" ? "not-allowed" : "audio-capture");
    return;
  }
  const heard = await state.session.promise;
  state.session = null;
  setMic("idle");
  meter(0);
  if (!heard.text) return handleMicError(heard.error || "no-speech");
  await sendCommand(heard.text, heard.confidence);
}

// Push-to-talk: hold to speak, release to send. A quick tap listens until you pause.
const HOLD_MS = 350;
let pressedAt = 0;

function micDown(event) {
  event.preventDefault();
  if (state.session) { state.session.stop(); return; } // second tap: stop listening
  if (state.busy) return;
  // keep the press even if the finger or cursor slides off the button
  try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* not supported */ }
  state.micHeld = true;
  pressedAt = performance.now();
  startListening();
}

function micUp() {
  if (!state.micHeld) return;
  state.micHeld = false;
  // A quick tap (or a press released before speaking) keeps listening until a long
  // pause or the next tap. A real hold ends exactly when it is released.
  const s = state.session;
  if (s && performance.now() - pressedAt > HOLD_MS && s.spoke && s.spoke()) s.stop();
}

// ================================================================ talking to the server

async function sendCommand(text, confidence = null, extra = {}) {
  text = (text || "").trim();
  state.lastText = text;
  bubble(text || "…", "heard");
  setBusy(true);
  try {
    const res = await api("/api/command", {
      method: "POST",
      body: { text, stt_confidence: confidence, pending: state.pending, tab: state.tab, ...extra },
    });
    state.pending = null;
    setBusy(false);
    await handleResponse(res);
  } catch (error) {
    setBusy(false);
    toast(`Server se baat nahi ho payi: ${error.message}`);
  }
}

async function handleResponse(res) {
  switch (res.type) {
    case "confirm":
      return showConfirm(res);
    case "choose":
      return showChoose(res);
    case "direction":
      return showDirection(res);
    case "reminder":
      state.fails = 0;
      return showReminder(res);
    case "done":
      state.fails = 0;
      if (res.summary) render(res.summary);
      if (res.person_id) flashRow(res.person_id);
      if (state.lastKind === "batch") { /* stay on this tab */ }
      else if (OPS_TAB[state.lastKind]) showTab(OPS_TAB[state.lastKind]);
      else if (state.lastKind) showTab("khata");
      state.lastKind = null;
      bubble(shown(res), "reply");
      chime(true);
      return Speaker.say(res.reply_text, res.reply_speech);
    case "answer":
      state.fails = 0;
      bubble(shown(res), "reply");
      if (res.person_id) flashRow(res.person_id);
      if (res.highlight === "dues") showTab("khata");
      else if (res.highlight) showTab(res.highlight === "today" ? "aaj" : res.highlight);
      return Speaker.say(res.reply_text, res.reply_speech);
    case "ask":
      state.pending = res.pending;
      bubble(shown(res), "ask");
      await Speaker.say(res.reply_text, res.reply_speech);
      if (inputMode() !== "none" && state.pending) return startListening(); // hands-free answer
      return undefined;
    case "retry":
    default:
      state.fails += 1;
      bubble((state.lastText ? `Suna: "${state.lastText}". ` : "") + (shown(res) || "Phir se boliye."), "warn");
      if (state.fails >= 2) showTextForm(false);
      return Speaker.say(res.reply_text, res.reply_speech);
  }
}

async function refresh() {
  try { render(await api("/api/summary")); } catch (error) { toast(`Data nahi aaya: ${error.message}`); }
}

// ================================================================ sheets

function openSheet(...children) {
  $("sheetPanel").replaceChildren(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  $("sheet").classList.remove("hidden");
}

function closeSheet() {
  cancelYesNo();
  state.action = null;
  $("sheet").classList.add("hidden");
  $("sheetPanel").replaceChildren();
}

const sheetOpen = () => !$("sheet").classList.contains("hidden");

// ---------- confirmation card: nothing is saved until "haan" or a tap

const OPS_TAB = { order: "orders", deliver: "orders", cancel_order: "orders", stock_add: "stock",
                 arrival: "stock", promise: "suppliers" };
const OPS_CLASS = { ORDER: "date", DELIVER: "mila", CANCEL: "diya", STOCK: "mila", ARRIVAL: "mila", PROMISE: "date" };

async function showConfirm(res) {
  if (res.card.direction === "BATCH") return showBatchConfirm(res);
  if (OPS_CLASS[res.card.direction]) return showShopConfirm(res);
  const card = res.card;
  const flags = card.flags || {};
  const cls = card.direction === "DIYA" ? "diya" : card.direction === "MILA" ? "mila" : "date";
  state.action = res.action;

  const notes = [];
  if (flags.person === "new") notes.push(el("div", { class: "note", text: `Naya khata banega: ${card.person}` }));
  if (flags.person === "low") notes.push(el("div", { class: "note", text: "Naam pakka nahi. Galat ho to naam pe tap karke sahi chuniye." }));
  if (flags.amount === "low") notes.push(el("div", { class: "note", text: "Amount ek baar dekh lijiye (saat / saath jaise shabd)." }));
  if (card.big) notes.push(el("div", { class: "note", text: "Bada amount hai: save karne ke liye button dabaiye." }));

  const yes = el("button", { class: "btn primary", id: "yesBtn", text: "Haan, save karo", onclick: doConfirm });
  const no = el("button", { class: "btn ghost", text: "Nahi", onclick: doCancel });
  const heading = card.direction === "DATE" ? "NAYI DATE" : card.direction;
  openSheet(
    el("div", {}, el("span", { class: `dir ${cls}`, id: "sheetTitle", text: heading }),
      el("span", { class: "dir-sub", text: card.title })),
    el("div", { class: `big-amount ${cls}` + (flags.amount ? " flagged" : ""),
                text: card.direction === "DATE" ? card.due_text : card.amount_text }),
    el("div", { class: "rows" },
      el("div", { class: "row" }, el("span", { text: "Naam" }),
        el("button", { class: "link" + (flags.person ? " flagged" : ""), text: card.person,
                       onclick: pickPerson, "aria-label": `Naam: ${card.person}. Badalne ke liye tap karein` })),
      card.direction !== "DATE" && card.due_text
        ? el("div", { class: "row" }, el("span", { text: "Kab tak" }), el("span", { text: card.due_text })) : null,
      el("div", { class: "row" }, el("span", { text: "Suna" }), el("span", { class: "muted", text: `"${res.action.spoken_text}"` }))),
    el("div", { class: "notes" }, notes),
    el("div", { class: "listen-hint hidden", id: "listenHint" }, el("span", { class: "dot" }), "Boliye: haan ya nahi"),
    el("div", { class: "btn-row" }, no, yes),
  );
  bubble(shown(res), "ask");
  const action = state.action;
  await Speaker.say(res.reply_text, res.reply_speech);
  if (state.action !== action || card.big) return; // closed meanwhile, or needs a tap
  const answer = await listenYesNo();
  if (state.action !== action) return;
  if (answer === "yes") doConfirm();
  else if (answer === "no") doCancel();
}

// ---------- shop card: order, delivery, stock, supplier promise

async function showShopConfirm(res) {
  const card = res.card;
  const cls = OPS_CLASS[card.direction];
  state.action = res.action;
  const notes = [];
  if (card.flags?.person === "new") notes.push(el("div", { class: "note", text: `Naya naam judega: ${card.person}` }));
  if (card.flags?.person === "low") notes.push(el("div", { class: "note", text: "Naam pakka nahi, ek baar dekh lijiye." }));
  if (card.lines.some((l) => l.warn) && card.direction === "ORDER")
    notes.push(el("div", { class: "note", text: "Kuch maal kam hai: jo hai woh rakh denge, baaki aate hi is order ko milega." }));
  openSheet(
    el("div", {}, el("span", { class: `dir ${cls}`, id: "sheetTitle", text: card.direction }),
      el("span", { class: "dir-sub", text: card.title })),
    card.person ? el("div", { class: `big-name ${cls}`, text: card.person }) : null,
    card.lines.length ? el("ul", { class: "lines big" }, card.lines.map((l) =>
      el("li", { class: l.warn ? "warn" : "" }, el("b", { text: l.text }), el("span", { text: l.note })))) : null,
    !card.lines.length && card.headline ? el("div", { class: `big-amount ${cls}`, text: card.headline }) : null,
    el("div", { class: "rows" },
      card.rows.map((r) => el("div", { class: "row" }, el("span", { text: r.k }), el("span", { text: r.v }))),
      res.action.spoken_text && res.action.spoken_text !== "button"
        ? el("div", { class: "row" }, el("span", { text: "Suna" }), el("span", { class: "muted", text: `"${res.action.spoken_text}"` })) : null),
    el("div", { class: "notes" }, notes),
    el("div", { class: "listen-hint hidden", id: "listenHint" }, el("span", { class: "dot" }), "Boliye: haan ya nahi"),
    el("div", { class: "btn-row" },
      el("button", { class: "btn ghost", text: "Nahi", onclick: doCancel }),
      el("button", { class: "btn primary", id: "yesBtn", text: "Haan, save karo", onclick: doConfirm })),
  );
  bubble(shown(res), "ask");
  const action = state.action;
  await Speaker.say(res.reply_text, res.reply_speech);
  if (state.action !== action) return;
  const answer = await listenYesNo();
  if (state.action !== action) return;
  if (answer === "yes") doConfirm();
  else if (answer === "no") doCancel();
}

// ---------- several people in one sentence: one section each, saved together

const DIR_CLASS = { ...OPS_CLASS, DIYA: "diya", MILA: "mila", DATE: "date" };

function batchGroup(g, index) {
  const cls = DIR_CLASS[g.direction] || "date";
  const rows = (g.rows || []).filter((r) => !["Supplier", "Kahan se"].includes(r.k));
  if (!g.lines?.length && g.due_text) rows.push({ k: "Date", v: g.due_text });
  return el("section", { class: `batch-group ${cls}` },
    el("div", { class: "batch-head" },
      el("span", { class: "batch-num", text: String(index + 1) }),
      el("span", { class: `dir ${cls}`, text: g.direction }),
      el("b", { class: `batch-person ${cls}`, text: g.person || g.title })),
    g.lines?.length
      ? el("ul", { class: "lines" }, g.lines.map((l) =>
          el("li", { class: l.warn ? "warn" : "" }, el("b", { text: l.text }), el("span", { text: l.note || "" }))))
      : el("div", { class: `batch-amount ${cls}`, text: g.amount_text || g.headline }),
    rows.length ? el("div", { class: "rows compact" }, rows.map((r) =>
      el("div", { class: "row" }, el("span", { text: r.k }), el("span", { text: r.v })))) : null,
    g.flags?.person === "new" ? el("div", { class: "note", text: `Naya naam judega: ${g.person}` }) : null);
}

async function showBatchConfirm(res) {
  const card = res.card;
  state.action = res.action;
  openSheet(
    el("div", {}, el("span", { class: "dir date", id: "sheetTitle", text: `${card.groups.length} ALAG KAAM` }),
      el("span", { class: "dir-sub", text: "har naam ka alag, ek saath save" })),
    el("div", { class: "batch" }, card.groups.map(batchGroup)),
    el("div", { class: "rows" }, el("div", { class: "row" }, el("span", { text: "Suna" }),
      el("span", { class: "muted", text: `"${res.action.spoken_text}"` }))),
    el("div", { class: "notes" }, (card.notes || []).map((n) => el("div", { class: "note", text: `Ye hissa alag se boliye · ${n}` }))),
    el("div", { class: "listen-hint hidden", id: "listenHint" }, el("span", { class: "dot" }), "Boliye: haan ya nahi"),
    el("div", { class: "btn-row" },
      el("button", { class: "btn ghost", text: "Nahi", onclick: doCancel }),
      el("button", { class: "btn primary", id: "yesBtn", text: "Haan, sab save karo", onclick: doConfirm })),
  );
  bubble(shown(res), "ask");
  const action = state.action;
  await Speaker.say(res.reply_text, res.reply_speech);
  if (state.action !== action) return;
  const answer = await listenYesNo();
  if (state.action !== action) return;
  if (answer === "yes") doConfirm();
  else if (answer === "no") doCancel();
}

const NO_WORDS = ["nahi", "nahin", "nhi", "na", "no", "nope", "mat", "cancel", "ruko", "galat",
  "नहीं", "नही", "ना", "मत", "रुको", "कैंसल", "गलत"];
const YES_WORDS = ["haan", "han", "haa", "ha", "hanji", "haanji", "ji", "yes", "yeah", "yep", "ok",
  "okay", "theek", "thik", "sahi", "save", "karo", "kardo", "bilkul", "हाँ", "हां", "हा", "जी", "ठीक",
  "सही", "सेव", "करो", "बिल्कुल", "ओके"];

function classifyYesNo(text) {
  for (const word of text.toLowerCase().split(/[\s,.!?।]+/).filter(Boolean)) {
    if (NO_WORDS.includes(word)) return "no";
    if (YES_WORDS.includes(word)) return "yes";
  }
  return null;
}

function listenYesNo() {
  if (!SR || !window.isSecureContext) return Promise.resolve(null);
  $("listenHint")?.classList.remove("hidden");
  const session = listenBrowser({ lang: state.lang, maxMs: 5000 });
  state.yesNo = session;
  return session.promise.then((heard) => {
    if (state.yesNo === session) state.yesNo = null;
    $("listenHint")?.classList.add("hidden");
    return classifyYesNo(heard.text || "");
  });
}

function cancelYesNo() {
  if (state.yesNo) { state.yesNo.abort(); state.yesNo = null; }
}

async function doConfirm() {
  const action = state.action;
  if (!action) return;
  cancelYesNo();
  Speaker.stop();
  const yes = $("yesBtn");
  if (yes) { yes.disabled = true; yes.textContent = "Save ho raha hai…"; }
  try {
    const res = await api("/api/confirm", { method: "POST", body: { action } });
    state.lastKind = action.kind;
    closeSheet();
    await handleResponse(res);
  } catch (error) {
    if (yes) { yes.disabled = false; yes.textContent = "Haan, save karo"; }
    toast(`Save nahi hua: ${error.message}`);
  }
}

function doCancel() {
  closeSheet();
  chime(false);
  bubble("Theek hai, kuch save nahi kiya.", "reply");
  Speaker.say("Theek hai, kuch save nahi kiya.", "ठीक है, कुछ सेव नहीं किया।");
}

/** Wrong name on the card? Pick the right person; BiZFlow learns the spoken form. */
function pickPerson() {
  const text = state.lastText;
  cancelYesNo();
  Speaker.stop();
  const people = state.summary?.people || [];
  openSheet(
    el("h3", { id: "sheetTitle", text: "Sahi naam chuniye" }),
    el("p", { class: "muted", text: `Suna: "${text}"` }),
    el("div", { class: "choice-list" }, people.map((p) => el("button", {
      class: "btn ghost", text: p.name,
      onclick: () => { closeSheet(); sendCommand(text, null, { person_id: p.id, learn: true }); },
    }))),
    el("div", { class: "btn-row" }, el("button", { class: "btn ghost", text: "Wapas", onclick: closeSheet })),
  );
}

// ---------- "Rakesh Sharma ya Vinod Sharma?"

async function showChoose(res) {
  openSheet(
    el("h3", { id: "sheetTitle", text: res.reply_text }),
    el("div", { class: "choice-list" }, res.choices.map((c) => el("button", {
      class: "btn ghost", text: c.label,
      onclick: () => { closeSheet(); sendCommand(res.text, null, { person_id: c.person_id }); },
    }))),
    el("div", { class: "btn-row" }, el("button", { class: "btn ghost", text: "Cancel", onclick: closeSheet })),
  );
  bubble(shown(res), "ask");
  await Speaker.say(res.reply_text, res.reply_speech);
}

// ---------- "₹2,000: diye ya mile?"

async function showDirection(res) {
  const go = (direction) => {
    closeSheet();
    sendCommand(res.text, null, { direction, person_id: res.person_id || undefined });
  };
  openSheet(
    el("h3", { id: "sheetTitle", text: res.reply_text }),
    el("div", { class: "choice-list" },
      el("button", { class: "btn danger", text: "DIYA · udhaar diya", onclick: () => go("credit") }),
      el("button", { class: "btn primary", text: "MILA · paisa mila", onclick: () => go("payment") })),
    el("div", { class: "btn-row" }, el("button", { class: "btn ghost", text: "Cancel", onclick: closeSheet })),
  );
  bubble(shown(res), "ask");
  await Speaker.say(res.reply_text, res.reply_speech);
}

// ---------- polite reminder: owner hears it, edits if needed, approves

function base64File(base64, mime, name) {
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  return new File([bytes], name, { type: mime });
}

async function showReminder(res) {
  const r = res.reminder;
  state.reminder = r;
  state.reminderStale = false;
  const text = el("textarea", { id: "reminderText", "aria-label": "Reminder message" });
  text.value = r.message;
  text.addEventListener("input", () => {
    state.reminderStale = true;
    if (r.audio) $("audioNote").textContent = "Message badla hai: purana voice note nahi jayega, sirf text jayega.";
  });
  const phone = el("input", { id: "remPhone", type: "tel", inputmode: "tel", placeholder: "98xxxxxxxx", value: r.phone || "" });
  const download = r.audio && !isTouch()
    ? el("a", { class: "btn ghost", href: `data:${r.audio.mime};base64,${r.audio.base64}`,
                download: `reminder-${r.name}.mp3`, text: "Voice note download" })
    : null;
  openSheet(
    el("h3", { id: "sheetTitle", text: `Reminder · ${r.name}` }),
    el("p", { class: "kv", text: `${r.supplier ? "Maal" : "Baaki"} ${r.balance_text}${r.due_text ? ` · due ${r.due_text}` : ""}` }),
    r.warning ? el("div", { class: "note", text: r.warning }) : null,
    el("label", { class: "field" }, "Message (zarurat ho to badliye)", text),
    el("div", { class: "note info", id: "audioNote",
                text: r.audio ? "Voice note taiyaar hai (Sarvam Bulbul). Message ke saath jayega." : r.audio_note }),
    el("label", { class: "field" }, "WhatsApp number (optional)", phone),
    el("div", { class: "btn-row" },
      el("button", { class: "btn ghost", text: "▶ Suniye", onclick: playReminder }), download),
    el("div", { class: "btn-row" },
      el("button", { class: "btn ghost", text: "Skip", onclick: skipReminder }),
      el("button", { class: "btn primary", text: "Approve · WhatsApp", onclick: approveReminder })),
  );
  bubble(shown(res), "reply");
  await Speaker.say(res.reply_text, res.reply_speech);
  if (state.reminder === r && sheetOpen()) playReminder();
}

function playReminder() {
  const r = state.reminder;
  if (!r) return undefined;
  Speaker.stop();
  if (r.audio && !state.reminderStale) return Speaker.playBase64(r.audio.base64, r.audio.mime);
  const current = $("reminderText")?.value || r.message;
  return Speaker.browser(current, state.reminderStale ? current : r.speech);
}

function approveReminder() {
  const r = state.reminder;
  if (!r) return;
  Speaker.stop();
  const message = ($("reminderText")?.value || r.message).trim();
  const phone = ($("remPhone")?.value || "").trim();
  if (!r.supplier && phone !== (r.phone || "")) {
    api(`/api/people/${r.person_id}/phone`, { method: "PUT", body: { phone } }).catch(() => {});
  }
  let digits = phone.replace(/\D/g, "");
  if (digits.length === 10) digits = "91" + digits;
  const link = `https://wa.me/${digits}?text=${encodeURIComponent(message)}`;
  const files = r.audio && !state.reminderStale
    ? [base64File(r.audio.base64, r.audio.mime, `reminder-${r.name.replace(/\W+/g, "-")}.mp3`)] : [];

  const finish = () => {
    if (r.supplier) { state.reminder = null; closeSheet(); chime(true); toast(`${r.name} ko message bhej diya`); return; }
    api(`/api/reminders/${r.id}`, { method: "POST", body: { status: "sent", message } })
      .then((res) => render(res.summary)).catch(() => {});
    state.reminder = null;
    closeSheet();
    chime(true);
    toast(`Reminder ${r.name} ko bhej diya`);
  };
  // On phones, the share sheet can send the voice note and the text together.
  // On a laptop, WhatsApp opens with the text ready (the voice note can be downloaded).
  const canShareFiles = !files.length || (navigator.canShare && navigator.canShare({ files }));
  if (isTouch() && navigator.share && canShareFiles) {
    navigator.share(files.length ? { files, text: message } : { text: message })
      .then(finish)
      .catch((error) => {
        if (error && error.name === "AbortError") return;
        window.open(link, "_blank", "noopener");
        finish();
      });
  } else {
    window.open(link, "_blank", "noopener");
    finish();
  }
}

function skipReminder() {
  const r = state.reminder;
  state.reminder = null;
  closeSheet();
  if (r && !r.supplier) api(`/api/reminders/${r.id}`, { method: "POST", body: { status: "skipped" } }).catch(() => {});
  toast("Theek hai, reminder nahi bheja");
}

// ---------- one person's khata

async function openPerson(id) {
  let p;
  try { p = await api(`/api/people/${id}`); } catch (error) { toast(error.message); return; }
  const phone = el("input", { type: "tel", inputmode: "tel", placeholder: "98xxxxxxxx", value: p.phone || "" });
  const savePhone = async () => {
    try {
      await api(`/api/people/${id}/phone`, { method: "PUT", body: { phone: phone.value } });
      toast("Number save ho gaya");
    } catch (error) { toast(error.message); }
  };
  const remind = async () => {
    closeSheet();
    setBusy(true);
    try {
      const res = await api("/api/reminders", { method: "POST", body: { person_id: id } });
      setBusy(false);
      await handleResponse(res);
    } catch (error) { setBusy(false); toast(error.message); }
  };
  const balanceText = p.balance > 0 ? inr(p.balance) : p.balance === 0 ? "Hisaab saaf" : `Advance ${inr(-p.balance)}`;
  openSheet(
    el("h3", { id: "sheetTitle", text: p.name }),
    el("div", { class: `big-amount ${p.balance > 0 ? "diya" : "mila"}`, text: balanceText }),
    p.balance > 0 && p.due_date ? el("p", { class: "kv", text: `Due: ${shortDate(p.due_date)}` }) : null,
    p.aliases && p.aliases.length ? el("p", { class: "kv", text: `Aise bhi suna gaya: ${p.aliases.join(", ")}` }) : null,
    el("label", { class: "field" }, "WhatsApp number", el("div", { class: "inline" }, phone,
      el("button", { class: "btn ghost small", type: "button", text: "Save", onclick: savePhone }))),
    el("ul", { class: "ledger" }, p.entries.length ? p.entries.map((e) =>
      el("li", { class: e.undone ? "undone" : "" },
        el("span", {}, el("span", { class: `tag ${e.kind}`, text: e.kind === "credit" ? "DIYA" : "MILA" }), inr(e.amount)),
        el("span", { class: "muted", text: shortDate(e.created_at) })))
      : el("li", { class: "muted", text: "Abhi koi entry nahi." })),
    el("div", { class: "btn-row" },
      el("button", { class: "btn ghost", text: "Band karein", onclick: closeSheet }),
      p.balance > 0 ? el("button", { class: "btn primary", text: "Reminder bhejo", onclick: remind }) : null),
  );
}

// ---------- settings

async function openSettings() {
  let settings;
  try { settings = await api("/api/settings"); } catch (error) { toast(error.message); return; }
  const s = state.status;
  const owner = el("input", { value: settings.owner_name, maxlength: "40" });
  const shop = el("input", { value: settings.shop_name, maxlength: "60" });
  const upi = el("input", { value: settings.upi_id, maxlength: "60" });
  const lang = el("select", {},
    el("option", { value: "hi", text: "हिंदी" }),
    el("option", { value: "hinglish", text: "Hinglish" }),
    el("option", { value: "en", text: "English" }));
  lang.value = settings.language || "hinglish";
  const twoTap = (label, sure, run) => {
    let armed = false;
    const button = el("button", { class: "btn danger wide", text: label, onclick: async () => {
      if (!armed) { armed = true; button.textContent = sure; return; }
      try { await run(); } catch (error) { toast(error.message); }
    } });
    return button;
  };
  const demo = twoTap("Demo dukaan load karein", "Abhi ka data hat jayega. Pakka? Dobara dabaiye", async () => {
    render(await api("/api/demo/reset", { method: "POST" }));
    closeSheet();
    toast("Demo dukaan taiyaar");
  });
  const fresh = twoTap("Sab mitaakar naya shuru karein", "Sab kuch mit jayega. Pakka? Dobara dabaiye", async () => {
    render(await api("/api/start-over", { method: "POST" }));
    closeSheet();
    state.pickedLang = "";
    showWelcome();
  });
  const save = async () => {
    if (!owner.value.trim()) { owner.focus(); return; }
    try {
      await api("/api/settings", { method: "PUT", body: {
        owner_name: owner.value.trim(), shop_name: shop.value, upi_id: upi.value, language: lang.value } });
      closeSheet();
      await refresh();
      toast("Save ho gaya");
    } catch (error) { toast(error.message); }
  };
  openSheet(
    el("h3", { id: "sheetTitle", text: "Settings" }),
    el("label", { class: "field" }, "Bhasha · भाषा", lang),
    el("label", { class: "field" }, "Aapka naam", owner),
    el("label", { class: "field" }, "Dukaan ka naam (reminder mein jata hai)", shop),
    el("label", { class: "field" }, "UPI ID (reminder mein jata hai)", upi),
    el("div", { class: "notes" },
      el("div", { class: "note info", text: `Voice: ${s.stt === "sarvam" ? "Sarvam Saaras + Bulbul" : "browser (free)"} · Samajh: ${s.understanding}` }),
      s.notes.map((note) => el("div", { class: "note", text: note }))),
    el("div", { class: "btn-row" },
      el("button", { class: "btn ghost", text: "Band karein", onclick: closeSheet }),
      el("button", { class: "btn primary", text: "Save", onclick: save })),
    el("div", { class: "danger-zone" }, demo, fresh),
  );
}

// ================================================================ wiring

function wireUp() {
  const mic = $("micBtn");
  mic.addEventListener("pointerdown", micDown);
  mic.addEventListener("pointerup", micUp);
  mic.addEventListener("pointercancel", micUp);
  mic.addEventListener("contextmenu", (e) => e.preventDefault());

  $("kbdBtn").addEventListener("click", () => {
    const form = $("textForm");
    form.classList.toggle("hidden");
    if (!form.classList.contains("hidden")) $("textInput").focus();
  });
  $("textForm").addEventListener("submit", (event) => {
    event.preventDefault();
    const value = $("textInput").value.trim();
    if (!value) return;
    $("textInput").value = "";
    sendCommand(value);
  });
  $("undoBtn").addEventListener("click", async () => {
    setBusy(true);
    try {
      const res = await api("/api/undo", { method: "POST" });
      setBusy(false);
      await handleResponse(res);
    } catch (error) { setBusy(false); toast(error.message); }
  });
  $("settingsBtn").addEventListener("click", openSettings);
  $("sheet").addEventListener("click", (event) => {
    if (event.target.hasAttribute("data-close")) { if (state.action) doCancel(); else closeSheet(); }
  });
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
  document.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.go)));
  showTab(store.get("bizflow.tab", "aaj"));
  document.querySelectorAll(".lang").forEach((b) => b.addEventListener("click", () => pickLanguage(b.dataset.lang)));
  $("stepName").addEventListener("submit", (event) => { event.preventDefault(); finishSetup(false); });
  $("wDemo").addEventListener("click", () => finishSetup(true));
  $("wBack").addEventListener("click", showWelcome);
  $("newItemBtn").addEventListener("click", openNewItem);
  $("briefPlay").addEventListener("click", async () => {
    try {
      const b = await api("/api/briefing");
      bubble(isHindi() ? b.speech : b.text, "reply");
      Speaker.say(b.text, b.speech);
    } catch (error) { toast(error.message); }
  });
  // A WhatsApp order: paste the customer's message, we read the items out of it.
  $("waForm").addEventListener("submit", (event) => {
    event.preventDefault();
    const name = $("waName").value.trim();
    const text = $("waText").value.replace(/\s+/g, " ").trim();
    if (!name || !text) return;
    sendCommand(`${name} ka order ${text}${$("waCredit").checked ? " udhaar pe" : ""} whatsapp`);
  });

  // Keyboard: hold Space to talk (handy for laptop demos), Enter = haan, Esc = nahi.
  let spaceHeld = false;
  document.addEventListener("keydown", (event) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
    if (typing || !$("welcome").classList.contains("hidden")) return;
    if (event.code === "Space" && !sheetOpen()) {
      event.preventDefault();
      if (spaceHeld) return;
      spaceHeld = true;
      state.micHeld = true;
      pressedAt = performance.now();
      if (!state.session && !state.busy) startListening();
    } else if (event.key === "Enter" && state.action) {
      event.preventDefault();
      doConfirm();
    } else if (event.key === "Escape" && sheetOpen()) {
      if (state.action) doCancel(); else closeSheet();
    }
  });
  document.addEventListener("keyup", (event) => {
    if (event.code !== "Space" || !spaceHeld) return;
    spaceHeld = false;
    state.micHeld = false;
    const s = state.session;
    if (s && performance.now() - pressedAt > HOLD_MS && s.spoke && s.spoke()) s.stop();
  });
}

window.addEventListener("blur", () => { if (state.micHeld) micUp(); });

async function boot() {
  Speaker.init();
  wireUp();
  // Keep the last rows of the khata visible above the mic dock, however tall it gets.
  const dock = document.querySelector(".dock");
  if (window.ResizeObserver) {
    new ResizeObserver(() => { document.body.style.paddingBottom = `${dock.offsetHeight + 24}px`; }).observe(dock);
  }
  try {
    state.status = await api("/api/status");
  } catch {
    state.status = { stt: "browser", tts: "browser", understanding: "rules", notes: [] };
  }
  renderEngine();
  setMic("idle");
  await refresh();
  if (!state.summary?.shop?.onboarded) { showWelcome(); return; }
  if (inputMode() === "none") showTextForm(false);
}

boot();

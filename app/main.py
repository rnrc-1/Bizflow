"""BiZFlow web server: serves the app at / and a small JSON API under /api.

Run locally:   uvicorn app.main:app --port 3000
With Docker:   docker compose up   (then open http://localhost:3000)
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db, khata, ops, sarvam, store


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()  # creates the tables and demo data on first start
    store.init()
    yield


VERSION = "2.5.0"
app = FastAPI(title="BiZFlow", version=VERSION, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


@app.middleware("http")
async def no_stale_files(request, call_next):
    """Always check for a newer page, script and style, so an update shows on the next reload."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# ------------------------------------------------------------------ models

class CommandIn(BaseModel):
    text: str = Field("", max_length=500)
    stt_confidence: float | None = None
    pending: dict | None = None
    person_id: int | None = None
    direction: Literal["credit", "payment"] | None = None
    learn: bool = False
    tab: Literal["aaj", "orders", "stock", "suppliers", "khata"] | None = None   # screen the owner is on


class Action(BaseModel):
    kind: Literal["credit", "payment", "change_due", "order", "deliver", "cancel_order",
                  "stock_add", "promise", "arrival", "batch"]
    ops: dict | None = None
    actions: list["Action"] | None = Field(None, max_length=10)   # batch: one per person
    person_id: int | None = None
    new_person_name: str | None = Field(None, max_length=60)
    amount: int | None = Field(None, ge=1, le=10_000_000)
    due_date: str | None = None
    spoken_text: str = Field("", max_length=500)
    learn_alias: str | None = Field(None, max_length=60)


Action.model_rebuild()


class ConfirmIn(BaseModel):
    action: Action


class ReminderIn(BaseModel):
    person_id: int


class ReminderStatusIn(BaseModel):
    status: Literal["sent", "skipped"]
    message: str | None = Field(None, max_length=1000)


class PhoneIn(BaseModel):
    phone: str = Field("", max_length=20)


class SettingsIn(BaseModel):
    shop_name: str | None = Field(None, max_length=60)
    upi_id: str | None = Field(None, max_length=60)
    owner_name: str | None = Field(None, max_length=40)
    language: Literal["hi", "hinglish", "en"] | None = None


class SetupIn(BaseModel):
    language: Literal["hi", "hinglish", "en"]
    owner_name: str = Field(min_length=1, max_length=40)
    shop_name: str = Field("", max_length=60)
    upi_id: str = Field("", max_length=60)
    demo: bool = False


class ItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    unit: Literal["kg", "packet", "litre", "piece", "bottle", "box"] = "packet"
    price: int = Field(0, ge=0, le=1_000_000)
    low_level: float = Field(0, ge=0, le=100_000)


class ItemEdit(BaseModel):
    qty: float | None = Field(None, ge=0, le=1_000_000)
    price: int | None = Field(None, ge=0, le=1_000_000)
    low_level: float | None = Field(None, ge=0, le=100_000)


class SpeakIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=2500)
    language: str = "hi-IN"


# ------------------------------------------------------------------ pages

@app.get("/", include_in_schema=False)
def home():
    return FileResponse(config.STATIC_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(config.STATIC_DIR / "icon.svg", media_type="image/svg+xml")


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    return FileResponse(config.STATIC_DIR / "manifest.webmanifest",
                        media_type="application/manifest+json")


# ------------------------------------------------------------------ api

@app.get("/api/health")
def health():
    return {"ok": True, "version": VERSION}


@app.get("/api/status")
def status():
    return config.status()


@app.get("/api/summary")
def get_summary():
    return khata.summary()


@app.post("/api/command")
async def command(body: CommandIn):
    """Main entry point: text from the mic (or typed) -> what to show and say."""
    return await khata.handle_command(body.text, body.stt_confidence, body.pending,
                                      body.person_id, body.direction, body.learn, body.tab)


@app.post("/api/confirm")
def confirm(body: ConfirmIn):
    try:
        return khata.confirm(body.action.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/undo")
def undo():
    return khata.undo_last()


@app.get("/api/people/{person_id}")
def person(person_id: int):
    found = db.get_person(person_id)
    if not found:
        raise HTTPException(404, "Person not found")
    return found


@app.put("/api/people/{person_id}/phone")
def update_phone(person_id: int, body: PhoneIn):
    if not db.get_person(person_id):
        raise HTTPException(404, "Person not found")
    db.set_phone(person_id, body.phone)
    return {"ok": True}


@app.post("/api/reminders")
async def reminder(body: ReminderIn):
    return await khata.draft_reminder(body.person_id)


@app.post("/api/reminders/{reminder_id}")
def reminder_status(reminder_id: int, body: ReminderStatusIn):
    try:
        return khata.mark_reminder(reminder_id, body.status, body.message)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


# ------------------------------------------------------------------ shop buttons
# The Orders / Suppliers tabs use these; they return the same confirmation cards
# as the voice commands, so nothing changes without "haan" or a tap.

@app.post("/api/orders/{order_id}/deliver")
def order_deliver(order_id: int):
    return ops.deliver_card(order_id)


@app.post("/api/orders/{order_id}/cancel")
def order_cancel(order_id: int):
    return ops.cancel_card(order_id)


@app.post("/api/promises/{promise_id}/arrived")
def promise_arrived(promise_id: int):
    return ops.arrival_from_promise(promise_id)


@app.post("/api/promises/{promise_id}/remind")
async def promise_remind(promise_id: int):
    if not store.get_promise(promise_id):
        raise HTTPException(404, "Not found")
    return await ops.supplier_reminder(promise_id)


@app.get("/api/briefing")
def get_briefing():
    return ops.briefing()


@app.post("/api/stt")
async def speech_to_text(audio: UploadFile = File(...)):
    """Sarvam speech-to-text. Without a key the browser does recognition itself."""
    if not config.SARVAM_API_KEY:
        raise HTTPException(503, "SARVAM_API_KEY not set. Using the browser's speech recognition.")
    data = await audio.read()
    if not data:
        raise HTTPException(400, "Empty audio")
    if len(data) > 5_000_000:
        raise HTTPException(413, "Recording too long")
    names = [p["name"] for p in db.list_people()]
    try:
        return await sarvam.transcribe(data, audio.filename or "speech.webm",
                                       audio.content_type or "audio/webm", names)
    except sarvam.SarvamError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/speak")
async def speak(body: SpeakIn):
    """Sarvam Bulbul voice. Without a key the browser's own voice is used."""
    if not config.SARVAM_API_KEY:
        raise HTTPException(503, "SARVAM_API_KEY not set. Using the browser's voice.")
    try:
        return await sarvam.synthesize(body.text, body.language)
    except sarvam.SarvamError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get("/api/settings")
def get_settings():
    return db.get_settings()


@app.put("/api/settings")
def save_settings(body: SettingsIn):
    return db.save_settings(**body.model_dump())


@app.post("/api/demo/reset")
def reset_demo():
    store.wipe()
    db.reset_demo()
    store.seed()
    return khata.summary()


@app.post("/api/setup")
def setup(body: SetupIn):
    """First open: language and name. The shop starts empty unless the demo is asked for."""
    store.wipe()
    db.wipe_khata(keep_settings=False)
    db.save_settings(language=body.language, owner_name=body.owner_name,
                     shop_name=body.shop_name, upi_id=body.upi_id)
    if body.demo:
        db.reset_demo()
        store.seed()
    db.save_settings(onboarded="1")
    if not body.demo:
        db.log("info", f"Namaste {body.owner_name.strip()} ji! Dukaan ka khata shuru.")
    return khata.summary()


@app.post("/api/start-over")
def start_over():
    """Wipe everything; the app asks for language and name again."""
    store.wipe()
    db.wipe_khata(keep_settings=False)
    return khata.summary()


@app.post("/api/items")
def new_item(body: ItemIn):
    name = body.name.strip()
    if any(i["name"].lower() == name.lower() for i in store.list_items()):
        raise HTTPException(409, f"{name} pehle se hai")
    store.add_item(name, body.unit, body.price, body.low_level)
    return khata.summary()


@app.put("/api/items/{item_id}")
def edit_item(item_id: int, body: ItemEdit):
    if not store.get_item(item_id):
        raise HTTPException(404, "Not found")
    store.update_item(item_id, body.qty, body.price, body.low_level)
    return khata.summary()

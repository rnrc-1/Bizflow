"""App settings, all read from environment variables.

Every API key is optional. With no keys at all, BiZFlow still works:
the browser does speech-to-text and speaks the replies, and the
built-in Hinglish rules in parser.py understand the commands.
Keys only upgrade quality (better Indian speech recognition, natural
voices, and an LLM backup for sentences the rules can't handle).
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def _env(name: str, default: str = "") -> str:
    value = (os.getenv(name) or "").strip()
    # Treat untouched placeholders from .env.example ("your-...-here") as not set,
    # so copying the example file without editing it never breaks the app.
    if value.lower().startswith("your") or value.lower() in {"changeme", "xxx", "none", "null"}:
        value = ""
    return value or default


DATA_DIR = Path(_env("DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "bizflow.db"

# Sarvam AI: Indian-language speech-to-text (Saaras) and voices (Bulbul).
SARVAM_API_KEY = _env("SARVAM_API_KEY")
SARVAM_STT_MODEL = _env("SARVAM_STT_MODEL", "saaras:v4")
SARVAM_TTS_MODEL = _env("SARVAM_TTS_MODEL", "bulbul:v4-flash")
# Each Bulbul model has its own speakers, so the default depends on the model.
SARVAM_TTS_SPEAKER = _env("SARVAM_TTS_SPEAKER") or (
    "shubh_enhi_ads" if "v4" in SARVAM_TTS_MODEL else "shubh"
)

# Optional LLM backup. Any OpenAI-compatible chat API works:
# OpenAI, Gemini (OpenAI-compatible endpoint), Groq, Sarvam and others.
LLM_API_KEY = _env("LLM_API_KEY")
LLM_BASE_URL = _env("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
LLM_MODEL = _env("LLM_MODEL", "gpt-4o-mini")


def llm_settings():
    """Return (base_url, api_key, model, label), or None when no key is set.

    If only a Sarvam key is present, Sarvam's own chat model is used,
    so one Indian provider can cover speech, voice and understanding.
    """
    if LLM_API_KEY:
        return LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, LLM_MODEL
    if SARVAM_API_KEY:
        return "https://api.sarvam.ai/v1", SARVAM_API_KEY, "sarvam-105b", "sarvam-105b"
    return None


def status() -> dict:
    """What the app is using right now, shown in the top bar of the UI."""
    llm = llm_settings()
    notes = []
    if not SARVAM_API_KEY:
        notes.append(
            "SARVAM_API_KEY not set: using the browser's speech recognition and voice."
        )
    if not llm:
        notes.append(
            "LLM key not set: using BiZFlow's built-in Hinglish rules only."
        )
    return {
        "stt": "sarvam" if SARVAM_API_KEY else "browser",
        "tts": "sarvam" if SARVAM_API_KEY else "browser",
        "understanding": "rules + " + llm[3] if llm else "rules",
        "sarvam_key_set": bool(SARVAM_API_KEY),
        "llm_key_set": bool(llm),
        "notes": notes,
    }

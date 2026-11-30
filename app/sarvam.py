"""Optional Sarvam AI voice: Saaras speech-to-text and Bulbul text-to-speech.

Without SARVAM_API_KEY these raise KeyNotSet, and the frontend falls back
to the browser's own speech recognition and voice.
"""
from __future__ import annotations

import json

import httpx

from . import config

API = "https://api.sarvam.ai"


class KeyNotSet(Exception):
    pass


class SarvamError(Exception):
    pass


def _headers() -> dict:
    if not config.SARVAM_API_KEY:
        raise KeyNotSet("SARVAM_API_KEY not set")
    return {"api-subscription-key": config.SARVAM_API_KEY}


async def transcribe(audio: bytes, filename: str, content_type: str, names: list[str]) -> dict:
    """Speech to text with Saaras.

    codemix mode keeps English words in Latin script, which suits Hinglish.
    The shop's customer names are sent as keyterms (Saaras v4 only), so
    names like "Ramesh Traders" are heard correctly. If v4 is rejected we
    retry once with v3, which has no keyterms.
    """
    headers = _headers()
    files = {"file": (filename, audio, content_type or "audio/webm")}
    model = config.SARVAM_STT_MODEL
    data = {"model": model, "mode": "codemix"}
    if model.startswith("saaras:v4") and names:
        data["keyterms"] = json.dumps(list(dict.fromkeys(names))[:50])
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(f"{API}/speech-to-text", headers=headers, data=data, files=files)
        if r.status_code in (400, 422) and model != "saaras:v3":
            data = {"model": "saaras:v3", "mode": "codemix"}
            r = await client.post(f"{API}/speech-to-text", headers=headers, data=data, files=files)
    if r.status_code != 200:
        raise SarvamError(f"Sarvam speech-to-text failed ({r.status_code}): {r.text[:200]}")
    body = r.json()
    return {"transcript": body.get("transcript", ""), "language": body.get("language_code"),
            "engine": "sarvam"}


async def synthesize(text: str, language: str = "hi-IN") -> dict:
    """Text to speech with Bulbul. Returns base64 MP3 (easy to share on WhatsApp)."""
    headers = _headers()
    body = {
        "text": text[:2500],
        "language_code": language,
        "model": config.SARVAM_TTS_MODEL,
        "speaker": config.SARVAM_TTS_SPEAKER,
        "pace": 1.0,
        "output_audio_codec": "mp3",
    }
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(f"{API}/text-to-speech", headers=headers, json=body)
    if r.status_code != 200:
        raise SarvamError(f"Sarvam text-to-speech failed ({r.status_code}): {r.text[:200]}")
    audios = r.json().get("audios") or []
    if not audios:
        raise SarvamError("Sarvam returned no audio")
    return {"base64": audios[0], "mime": "audio/mpeg"}

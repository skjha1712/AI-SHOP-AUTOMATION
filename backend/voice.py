"""Voice notes: download from Twilio, transcribe with Sarvam Saaras, optional Sarvam TTS reply."""
import base64
import logging
import secrets

import requests

from .config import settings

log = logging.getLogger(__name__)
STT_URL = "https://api.sarvam.ai/speech-to-text"
TTS_URL = "https://api.sarvam.ai/text-to-speech"


class VoiceError(RuntimeError):
    pass


def download_twilio_media(url: str) -> bytes:
    auth = (settings.twilio_account_sid, settings.twilio_auth_token) if settings.twilio_enabled else None
    r = requests.get(url, auth=auth, timeout=30)
    if r.status_code >= 400:
        raise VoiceError(f"Could not download media ({r.status_code})")
    return r.content


def transcribe(audio: bytes, content_type: str = "audio/ogg", mode: str | None = None) -> str:
    """Speech to text with Saaras. Accepts ogg/opus directly (WhatsApp's format), no ffmpeg needed.
    The REST endpoint is meant for clips under ~30 seconds."""
    if not settings.sarvam_api_key:
        raise VoiceError("SARVAM_API_KEY is not set")
    ext = {"audio/ogg": "ogg", "audio/opus": "opus", "audio/mpeg": "mp3", "audio/mp4": "m4a",
           "audio/aac": "aac", "audio/amr": "amr", "audio/wav": "wav", "audio/x-wav": "wav",
           "audio/webm": "webm"}.get(content_type.split(";")[0].strip(), "ogg")
    r = requests.post(
        STT_URL,
        headers={"api-subscription-key": settings.sarvam_api_key},
        files={"file": (f"voice.{ext}", audio, content_type.split(";")[0])},
        data={"model": settings.stt_model, "mode": mode or settings.stt_mode},
        timeout=60,
    )
    if r.status_code >= 400:
        raise VoiceError(f"Sarvam STT HTTP {r.status_code}: {r.text[:300]}")
    text = (r.json().get("transcript") or "").strip()
    if not text:
        raise VoiceError("Empty transcript")
    return text


def synthesize(text: str) -> str | None:
    """Hindi voice reply with Sarvam Bulbul. Returns a saved mp3 path, or None on failure."""
    if not (settings.tts_enabled and settings.sarvam_api_key):
        return None
    try:
        r = requests.post(
            TTS_URL,
            headers={"api-subscription-key": settings.sarvam_api_key, "Content-Type": "application/json"},
            json={"text": text[:2400], "language_code": "hi-IN", "model": settings.tts_model,
                  "speaker": settings.tts_speaker, "output_audio_codec": "mp3"},
            timeout=60,
        )
        r.raise_for_status()
        audio = base64.b64decode(r.json()["audios"][0])
    except Exception as e:
        log.warning("TTS failed: %s", e)
        return None
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    path = settings.media_dir / f"reply-{secrets.token_hex(8)}.mp3"
    path.write_bytes(audio)
    return str(path)

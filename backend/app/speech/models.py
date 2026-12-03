"""Speech model catalog, persisted preferences, and API schemas."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Dict, Literal, Optional

from pydantic import BaseModel, Field

from app.core.config import settings

WHISPER_CPP_PINNED_VERSION = "v1.9.2"
WHISPER_CPP_WIN_X64_ZIP_SHA256 = "49dcc16de826f20bd53d44f947a1ae49dfa81f86cad67a64d80820cb192d674a"
ESPEAK_NG_PINNED_VERSION = "1.52.0"

STT_MODEL_CATALOG: Dict[str, Dict[str, object]] = {
    "large-v3-turbo-q5_0": {
        "id": "large-v3-turbo-q5_0",
        "label": "Whisper Large v3 Turbo Q5 (Highest Accuracy · Slower on CPU)",
        "filename": "ggml-large-v3-turbo-q5_0.bin",
        "size_mb": 547.4,
        "sha256": "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
        "source_url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin",
        "multilingual": True,
        "recommended": False,
    },
    "small-q5_1": {
        "id": "small-q5_1",
        "label": "Whisper Small Q5 (Fast CPU · Recommended Offline Default)",
        "filename": "ggml-small-q5_1.bin",
        "size_mb": 181.3,
        "sha256": "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb",
        "source_url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin",
        "multilingual": True,
        "recommended": True,
    },
    "base-q5_1": {
        "id": "base-q5_1",
        "label": "Whisper Base Q5 (Multilingual · Balanced Default)",
        "filename": "ggml-base-q5_1.bin",
        "size_mb": 56.9,
        "sha256": "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898",
        "source_url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin",
        "multilingual": True,
        "recommended": False,
    },
    "tiny-q5_1": {
        "id": "tiny-q5_1",
        "label": "Whisper Tiny Q5 (Multilingual · Low Resource)",
        "filename": "ggml-tiny-q5_1.bin",
        "size_mb": 30.7,
        "sha256": "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7",
        "source_url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin",
        "multilingual": True,
        "recommended": False,
    },
}

SUPPORTED_STT_LANGUAGES = ("auto", "en", "ur")

_PREFS_LOCK = threading.Lock()


def _prefs_path() -> Path:
    return Path(settings.storage_dir) / "speech_settings.json"


def load_speech_prefs() -> Dict[str, object]:
    defaults: Dict[str, object] = {
        "stt_model": settings.speech_default_model if settings.speech_default_model in STT_MODEL_CATALOG else "base-q5_1",
        "stt_language": "auto",
        "stt_threads": max(1, min(8, int(settings.speech_stt_threads))),
        "allow_cloud_stt": False,
        "tts_voice": None,
        "tts_voice_ur": None,
    }
    path = _prefs_path()
    with _PREFS_LOCK:
        if not path.is_file():
            return defaults
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if data.get("stt_model") in STT_MODEL_CATALOG:
                    defaults["stt_model"] = data["stt_model"]
                if data.get("stt_language") in SUPPORTED_STT_LANGUAGES:
                    defaults["stt_language"] = data["stt_language"]
                if isinstance(data.get("stt_threads"), int) and 1 <= data["stt_threads"] <= 8:
                    defaults["stt_threads"] = data["stt_threads"]
                if isinstance(data.get("allow_cloud_stt"), bool):
                    defaults["allow_cloud_stt"] = data["allow_cloud_stt"]
                if isinstance(data.get("tts_voice"), str) and data["tts_voice"].strip():
                    defaults["tts_voice"] = data["tts_voice"].strip()
                if isinstance(data.get("tts_voice_ur"), str) and data["tts_voice_ur"].strip():
                    defaults["tts_voice_ur"] = data["tts_voice_ur"].strip()
        except Exception:
            return defaults
    return defaults


def save_speech_prefs(updates: Dict[str, object]) -> Dict[str, object]:
    current = load_speech_prefs()
    if "stt_model" in updates and updates["stt_model"] in STT_MODEL_CATALOG:
        current["stt_model"] = updates["stt_model"]
    if "stt_language" in updates and updates["stt_language"] in SUPPORTED_STT_LANGUAGES:
        current["stt_language"] = updates["stt_language"]
    if "stt_threads" in updates and isinstance(updates["stt_threads"], int):
        current["stt_threads"] = max(1, min(8, updates["stt_threads"]))
    if "allow_cloud_stt" in updates and isinstance(updates["allow_cloud_stt"], bool):
        current["allow_cloud_stt"] = updates["allow_cloud_stt"]
    if "tts_voice" in updates:
        v = updates["tts_voice"]
        current["tts_voice"] = v.strip() if isinstance(v, str) and v.strip() else None
    if "tts_voice_ur" in updates:
        v_ur = updates["tts_voice_ur"]
        current["tts_voice_ur"] = v_ur.strip() if isinstance(v_ur, str) and v_ur.strip() else None

    path = _prefs_path()
    with _PREFS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


class SpeechConfigRequest(BaseModel):
    stt_model: Optional[Literal["large-v3-turbo-q5_0", "small-q5_1", "base-q5_1", "tiny-q5_1"]] = None
    stt_language: Optional[Literal["auto", "en", "ur"]] = None
    stt_threads: Optional[int] = Field(None, ge=1, le=8)
    allow_cloud_stt: Optional[bool] = None
    tts_voice: Optional[str] = None
    tts_voice_ur: Optional[str] = None


class SynthesizeRequest(BaseModel):
    text: str = Field(..., min_length=1, description="Plain text segment to synthesize")
    language: Literal["auto", "en", "ur"] = "auto"
    voice: Optional[str] = None


class SpeechWarmupRequest(BaseModel):
    language: Literal["auto", "en", "ur"] = "auto"


class TranscribeResponse(BaseModel):
    text: str
    language: str
    model: str
    duration_sec: float
    inference_ms: int
    engine: str

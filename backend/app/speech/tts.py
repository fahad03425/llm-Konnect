"""Offline Text-to-Speech via installed local Windows SAPI voices and optional eSpeak NG.

Design goals:
- Zero network calls: uses only local Windows System.Speech desktop voices (offline)
  and optional local eSpeak NG for Urdu script.
- Fast first-audio latency (< 100 ms warm): lazily starts a tiny persistent PowerShell
  .NET System.Speech helper that synthesizes WAV bytes in memory (MemoryStream) over
  UTF-8 JSON/base64 stdio with zero temporary files and releases automatically after idle.
- Graceful degradation when no compatible local voice or Urdu backend is installed.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.speech.models import ESPEAK_NG_PINNED_VERSION, load_speech_prefs, save_speech_prefs
from app.speech.stt import SpeechServiceError, _creation_flags
from app.speech.text_clean import clean_text_for_speech, detect_speech_language
from app.speech.transliterate import contains_urdu_or_devanagari, transliterate_to_roman_urdu

logger = logging.getLogger(__name__)

# Natural conversational English neural voices
# 1. Online Neural Voices (Microsoft Edge Neural via edge-tts — ultra-natural conversational)
EDGE_NEURAL_VOICES: List[Dict[str, str]] = [
    {"name": "en-US-AvaMultilingualNeural", "label": "Ava (Conversational · Online Neural)", "culture": "en-US", "gender": "Female", "engine": "edge-tts"},
    {"name": "en-US-AndrewMultilingualNeural", "label": "Andrew (Warm Conversational · Online Neural)", "culture": "en-US", "gender": "Male", "engine": "edge-tts"},
    {"name": "en-US-AriaNeural", "label": "Aria (Expressive · Online Neural)", "culture": "en-US", "gender": "Female", "engine": "edge-tts"},
    {"name": "en-GB-SoniaNeural", "label": "Sonia (British Natural · Online Neural)", "culture": "en-GB", "gender": "Female", "engine": "edge-tts"},
]
EDGE_VOICE_BY_NAME: Dict[str, Dict[str, str]] = {v["name"]: v for v in EDGE_NEURAL_VOICES}
DEFAULT_EDGE_VOICE = "en-US-AvaMultilingualNeural"

# 1b. Online Pakistani Urdu Neural Voices (Microsoft Edge Neural — native ur-PK conversational)
EDGE_URDU_VOICES: List[Dict[str, str]] = [
    {"name": "ur-PK-UzmaNeural", "label": "Uzma (Pakistani Urdu · Conversational Female · Online Neural)", "culture": "ur-PK", "gender": "Female", "engine": "edge-tts"},
    {"name": "ur-PK-AsadNeural", "label": "Asad (Pakistani Urdu · Conversational Male · Online Neural)", "culture": "ur-PK", "gender": "Male", "engine": "edge-tts"},
]
EDGE_URDU_VOICE_BY_NAME: Dict[str, Dict[str, str]] = {v["name"]: v for v in EDGE_URDU_VOICES}
DEFAULT_EDGE_URDU_VOICE = "ur-PK-UzmaNeural"

# Lightweight fallback Roman Urdu -> Urdu script map (used for offline Piper Urdu & when online LLM transliteration is unavailable)
_ROMAN_TO_URDU_FALLBACK: Dict[str, str] = {
    "aap": "آپ", "aapki": "آپ کی", "aapka": "آپ کا", "aapke": "آپ کے", "aapko": "آپ کو",
    "hum": "ہم", "humara": "ہمارا", "humari": "ہماری", "humare": "ہمارے", "mera": "میرا", "meri": "میری", "mere": "میرے",
    "hai": "ہے", "hain": "ہیں", "hoon": "ہوں", "hun": "ہوں", "ho": "ہو",
    "tha": "تھا", "thi": "تھی", "the": "تھے", "thay": "تھے",
    "raha": "رہا", "rahi": "رہی", "rahe": "رہے", "rahay": "رہے",
    "hoga": "ہوگا", "hogi": "ہوگی", "honge": "ہوں گے", "hua": "ہوا", "hui": "ہوئی", "hue": "ہوئے",
    "ka": "کا", "ki": "کی", "ke": "کے", "ko": "کو", "se": "سے", "say": "سے",
    "mein": "میں", "main": "میں", "me": "میں", "par": "پر", "pe": "پہ", "per": "پر",
    "aur": "اور", "ya": "یا", "lekin": "لیکن", "magar": "مگر", "bhi": "بھی", "hi": "ہی", "tak": "تک",
    "ye": "یہ", "yeh": "یہ", "wo": "وہ", "woh": "وہ", "is": "اس", "iss": "اس", "in": "ان", "un": "ان",
    "iska": "اس کا", "iski": "اس کی", "iske": "اس کے", "unka": "ان کا", "unki": "ان کی", "unke": "ان کے",
    "sab": "سب", "sabse": "سب سے", "tamam": "تمام", "saray": "سارے", "sari": "ساری", "sara": "سارا",
    "zyada": "زیادہ", "ziyada": "زیادہ", "zyadatar": "زیادہ تر", "kam": "کم", "kul": "کل", "total": "ٹوٹل",
    "bikri": "بکری", "farokht": "فروخت", "munafa": "منافع", "nafa": "نفع", "nuqsan": "نقصان",
    "qeemat": "قیمت", "kimat": "قیمت", "kharch": "خرچ", "kharcha": "خرچہ", "amdani": "آمدنی", "aamdani": "آمدنی",
    "bachat": "بچت", "raqam": "رقم", "hisaab": "حساب", "hisab": "حساب", "udhar": "ادھار", "naqad": "نقد",
    "tadad": "تعداد", "taqreeban": "تقریباً", "ausat": "اوسط", "farak": "فرق", "farq": "فرق",
    "dawa": "دوا", "dawai": "دوائی", "dawaiyan": "دوائیاں", "adwiyat": "ادویات", "dukan": "دکان", "maal": "مال",
    "rupay": "روپے", "rupee": "روپے", "rupees": "روپے", "hazar": "ہزار", "lakh": "لاکھ", "crore": "کروڑ",
    "nahi": "نہیں", "nahin": "نہیں", "na": "نہ", "haan": "ہاں", "han": "ہاں", "ji": "جی",
    "kya": "کیا", "kia": "کیا", "kyun": "کیوں", "kis": "کس", "kisi": "کسی", "kaun": "کون",
    "konsa": "کون سا", "konsi": "کون سی", "konse": "کون سے", "kaise": "کیسے", "kaisa": "کیسا", "kaisi": "کیسی",
    "kitna": "کتنا", "kitni": "کتنی", "kitne": "کتنے", "kitnay": "کتنے", "kab": "کب", "kahan": "کہاں",
    "liye": "لیے", "liyay": "لیے", "pehle": "پہلے", "pehlay": "پہلے", "baad": "بعد", "abhi": "ابھی", "ab": "اب",
    "aaj": "آج", "aj": "آج", "kal": "کل", "parson": "پرسوں", "din": "دن", "dinon": "دنوں", "roz": "روز", "rozana": "روزانہ",
    "hafta": "ہفتہ", "hafte": "ہفتے", "haftay": "ہفتے", "haftawar": "ہفتہ وار",
    "mahina": "مہینہ", "mahine": "مہینے", "mahinay": "مہینے", "mahana": "ماہانہ", "saal": "سال", "salana": "سالانہ",
    "pichle": "پچھلے", "pichlay": "پچھلے", "pichli": "پچھلی", "pichla": "پچھلا",
    "agle": "اگلے", "aglay": "اگلے", "agli": "اگلی", "agla": "اگلا", "guzishta": "گزشتہ",
    "misal": "مثال", "misaal": "مثال", "maslan": "مثلاً", "jaise": "جیسے", "jaisay": "جیسے",
    "chahiye": "چاہیے", "chahiyay": "چاہیے", "chahte": "چاہتے", "chahti": "چاہتی", "chahta": "چاہتا",
    "karna": "کرنا", "karein": "کریں", "karo": "کرو", "karenge": "کریں گے", "kiya": "کیا", "kiye": "کیے",
    "sakta": "سکتا", "sakti": "سکتی", "sakte": "سکتے", "saktay": "سکتے",
    "batao": "بتاؤ", "batayein": "بتائیں", "bataiye": "بتائیے", "dekho": "دیکھو", "dekhein": "دیکھیں", "dikhao": "دکھاؤ",
    "behtar": "بہتر", "behtareen": "بہترین", "barha": "بڑھا", "barhane": "بڑھانے", "barhi": "بڑھی", "barha": "بڑھا",
    "mojood": "موجود", "baqi": "باقی", "khatam": "ختم", "shuru": "شروع", "band": "بند", "khula": "کھلا",
    "bohat": "بہت", "bahut": "بہت", "bilkul": "بالکل", "theek": "ٹھیک", "acha": "اچھا", "accha": "اچھا",
    "zaroor": "ضرور", "zaroori": "ضروری", "sirf": "صرف", "bas": "بس", "phir": "پھر", "agar": "اگر", "toh": "تو",
    "koi": "کوئی", "kuch": "کچھ", "har": "ہر", "saath": "ساتھ", "sath": "ساتھ", "bina": "بنا", "baghair": "بغیر",
    "wajah": "وجہ", "tarah": "طرح", "waqt": "وقت", "tareekh": "تاریخ", "masla": "مسئلہ", "jawab": "جواب", "sawal": "سوال",
    "mila": "ملا", "mili": "ملی", "mile": "ملے", "milay": "ملے", "diya": "دیا", "diye": "دیے", "liya": "لیا",
    "pata": "پتہ", "maloom": "معلوم", "feesad": "فیصد", "shukriya": "شکریہ", "meharbani": "مہربانی",
}

# 2. Offline Fast Neural Voice (Piper VITS ONNX — ~3x faster than real-time on CPU, 0 MB VRAM)
PIPER_ENGLISH_VOICES: List[Dict[str, str]] = [
    {"name": "piper:en_US-lessac-medium", "label": "Lessac (Natural Conversational · Offline Neural)", "culture": "en-US", "gender": "Female", "engine": "piper-onnx", "filename": "en_US-lessac-medium.onnx"},
]
PIPER_VOICE_BY_NAME: Dict[str, Dict[str, str]] = {v["name"]: v for v in PIPER_ENGLISH_VOICES}
DEFAULT_PIPER_VOICE = "piper:en_US-lessac-medium"

# 2b. Offline Fast Pakistani Urdu Neural Voices (Piper VITS ONNX — 22050 Hz clear studio voices, ~61 MB, 0 MB VRAM)
PIPER_URDU_VOICES: List[Dict[str, str]] = [
    {"name": "piper:ur_PK-fasih-medium", "label": "Fasih (Pakistani Urdu Male · Clear Offline Neural)", "culture": "ur-PK", "gender": "Male", "engine": "piper-onnx", "filename": "ur_PK-fasih-medium-model.onnx"},
    {"name": "piper:ur_PK-aegis_female-medium", "label": "Aegis (Pakistani Urdu Female · Clear Offline Neural)", "culture": "ur-PK", "gender": "Female", "engine": "piper-onnx", "filename": "ur_PK-aegis_female-medium.onnx"},
]
PIPER_URDU_VOICE_BY_NAME: Dict[str, Dict[str, str]] = {v["name"]: v for v in PIPER_URDU_VOICES}
DEFAULT_PIPER_URDU_VOICE = "piper:ur_PK-fasih-medium"

# 3. Optional Offline Kokoro-82M voices (kept if explicitly selected)
KOKORO_ENGLISH_VOICES: List[Dict[str, str]] = [
    {"name": "af_heart", "label": "Heart (Kokoro · Offline Neural)", "culture": "en-US", "gender": "Female", "engine": "kokoro-onnx", "lang": "en-us"},
    {"name": "am_michael", "label": "Michael (Kokoro · Offline Neural)", "culture": "en-US", "gender": "Male", "engine": "kokoro-onnx", "lang": "en-us"},
]
KOKORO_VOICE_BY_NAME: Dict[str, Dict[str, str]] = {v["name"]: v for v in KOKORO_ENGLISH_VOICES}
DEFAULT_KOKORO_VOICE = "af_heart"


def _is_online_tts_allowed() -> bool:
    try:
        from app.core.llm import llm as _global_llm
        return bool(hasattr(_global_llm, "is_online_mode") and _global_llm.is_online_mode())
    except Exception:
        return False

# Embedded .NET System.Speech persistent stdio worker (UTF-8 JSON lines in/out, pure MemoryStream).
_PS_SAPI_WORKER_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer

function Emit-Json($obj) {
    $line = ($obj | ConvertTo-Json -Compress -Depth 4)
    [Console]::Out.WriteLine($line)
    [Console]::Out.Flush()
}

Emit-Json @{ ready = $true }

while ($true) {
    $raw = [Console]::In.ReadLine()
    if ($null -eq $raw) { break }
    $raw = $raw.Trim()
    if (-not $raw) { continue }
    try {
        $req = $raw | ConvertFrom-Json
        if ($req.op -eq 'voices') {
            $voices = @()
            foreach ($iv in $synth.GetInstalledVoices()) {
                if (-not $iv.Enabled) { continue }
                $vi = $iv.VoiceInfo
                $voices += @{
                    name = $vi.Name
                    culture = $vi.Culture.Name
                    gender = [string]$vi.Gender
                }
            }
            Emit-Json @{ ok = $true; voices = $voices }
        } elseif ($req.op -eq 'speak') {
            $text = [string]$req.text
            if ($req.voice) {
                $synth.SelectVoice([string]$req.voice)
            }
            $ms = New-Object System.IO.MemoryStream
            try {
                $synth.SetOutputToWaveStream($ms)
                $synth.Speak($text)
                $synth.SetOutputToNull()
                $bytes = $ms.ToArray()
                Emit-Json @{ ok = $true; wav_b64 = [Convert]::ToBase64String($bytes) }
            } finally {
                $ms.Dispose()
            }
        } elseif ($req.op -eq 'quit') {
            Emit-Json @{ ok = $true }
            break
        } else {
            Emit-Json @{ ok = $false; error = 'unknown_op' }
        }
    } catch {
        Emit-Json @{ ok = $false; error = $_.Exception.Message }
    }
}
$synth.Dispose()
"""


class LocalTTSService:
    """Offline Windows SAPI (English) + optional eSpeak NG (Urdu) synthesis."""

    def __init__(self) -> None:
        self._sapi_lock = threading.Lock()
        self._sapi_proc: Optional[subprocess.Popen] = None
        self._sapi_last_used: float = 0.0
        self._sapi_idle_timer: Optional[threading.Timer] = None
        self._voices_cache: Optional[List[Dict[str, str]]] = None
        self._voices_checked_at: float = 0.0
        # Lazy CPU-only Meta MMS-TTS (Roman Urdu neural VITS, ~145 MB, 0 MB VRAM)
        self._mms_lock = threading.Lock()
        self._mms_model: Any = None
        self._mms_tokenizer: Any = None
        self._mms_vocab: Optional[set[str]] = None
        self._mms_last_used: float = 0.0
        self._mms_idle_timer: Optional[threading.Timer] = None
        # Lazy CPU-only Piper VITS ONNX (Fast Conversational English offline neural TTS, ~60 MB, 0 MB VRAM)
        self._piper_lock = threading.Lock()
        self._piper_model: Any = None
        self._piper_last_used: float = 0.0
        self._piper_idle_timer: Optional[threading.Timer] = None
        # Lazy CPU-only Piper VITS ONNX for Pakistani Urdu (~61 MB, 22050 Hz studio-clear, 0 MB VRAM)
        self._piper_ur_lock = threading.Lock()
        self._piper_ur_model: Any = None
        self._piper_ur_voice_name: Optional[str] = None
        self._piper_ur_last_used: float = 0.0
        self._piper_ur_idle_timer: Optional[threading.Timer] = None
        # Lazy CPU-only Kokoro-82M ONNX (optional)
        self._kokoro_lock = threading.Lock()
        self._kokoro_model: Any = None
        self._kokoro_last_used: float = 0.0
        self._kokoro_idle_timer: Optional[threading.Timer] = None

    def _speech_root(self) -> Path:
        return Path(settings.speech_dir).expanduser().resolve()

    def find_piper_en_model(self) -> Optional[Path]:
        cand = self._speech_root() / "tts-piper-en" / "en_US-lessac-medium.onnx"
        if cand.is_file() and cand.with_suffix(".onnx.json").is_file():
            return cand.resolve()
        return None

    def find_piper_ur_models(self) -> Dict[str, Path]:
        base = self._speech_root() / "tts-piper-ur"
        found: Dict[str, Path] = {}
        for v in PIPER_URDU_VOICES:
            cand = base / v["filename"]
            if cand.is_file() and Path(str(cand) + ".json").is_file():
                found[v["name"]] = cand.resolve()
        return found

    def _unload_piper_ur_locked(self) -> None:
        if self._piper_ur_idle_timer is not None:
            self._piper_ur_idle_timer.cancel()
            self._piper_ur_idle_timer = None
        self._piper_ur_model = None
        self._piper_ur_voice_name = None

    def _schedule_piper_ur_idle_locked(self) -> None:
        if self._piper_ur_idle_timer is not None:
            self._piper_ur_idle_timer.cancel()
            self._piper_ur_idle_timer = None
        idle_sec = max(15.0, float(settings.speech_tts_idle_unload_sec))
        t = threading.Timer(idle_sec, self._maybe_unload_piper_ur)
        t.daemon = True
        t.start()
        self._piper_ur_idle_timer = t

    def _maybe_unload_piper_ur(self) -> None:
        with self._piper_ur_lock:
            if self._piper_ur_model is None:
                return
            if time.monotonic() - self._piper_ur_last_used >= max(10.0, float(settings.speech_tts_idle_unload_sec) - 1.0):
                self._unload_piper_ur_locked()
            else:
                self._schedule_piper_ur_idle_locked()

    def _synthesize_piper_urdu(
        self,
        text: str,
        *,
        voice_name: str,
        model_path: Path,
        cancel_event: threading.Event,
    ) -> bytes:
        from piper import PiperVoice
        from piper.config import SynthesisConfig

        prepared = self._roman_urdu_to_urdu_script_for_tts(text)
        if not prepared:
            raise SpeechServiceError("empty_text", "There is no readable text in this response.", 400)

        with self._piper_ur_lock:
            if cancel_event.is_set():
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)

            if self._piper_ur_model is None or self._piper_ur_voice_name != voice_name:
                self._piper_ur_model = PiperVoice.load(str(model_path))
                self._piper_ur_voice_name = voice_name

            self._piper_ur_last_used = time.monotonic()
            self._schedule_piper_ur_idle_locked()

            if cancel_event.is_set():
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)

            syn_cfg = SynthesisConfig(length_scale=1.0, noise_scale=0.667, noise_w_scale=0.8)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                self._piper_ur_model.synthesize_wav(prepared, wf, syn_config=syn_cfg)
            wav_bytes = buf.getvalue()

        if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF":
            raise SpeechServiceError("tts_failed", "Piper Urdu voice returned empty audio.", 502)
        return wav_bytes

    def _unload_piper_locked(self) -> None:
        if self._piper_idle_timer is not None:
            self._piper_idle_timer.cancel()
            self._piper_idle_timer = None
        self._piper_model = None

    def _schedule_piper_idle_locked(self) -> None:
        if self._piper_idle_timer is not None:
            self._piper_idle_timer.cancel()
            self._piper_idle_timer = None
        idle_sec = max(15.0, float(settings.speech_tts_idle_unload_sec))
        t = threading.Timer(idle_sec, self._maybe_unload_piper)
        t.daemon = True
        t.start()
        self._piper_idle_timer = t

    def _maybe_unload_piper(self) -> None:
        with self._piper_lock:
            if self._piper_model is None:
                return
            if time.monotonic() - self._piper_last_used >= max(10.0, float(settings.speech_tts_idle_unload_sec) - 1.0):
                self._unload_piper_locked()
            else:
                self._schedule_piper_idle_locked()

    def _synthesize_piper_english(
        self,
        text: str,
        *,
        model_path: Path,
        cancel_event: threading.Event,
    ) -> bytes:
        from piper import PiperVoice
        from piper.config import SynthesisConfig

        prepared = self._prepare_english_for_kokoro(text)
        if not prepared:
            raise SpeechServiceError("empty_text", "There is no readable text in this response.", 400)

        with self._piper_lock:
            if cancel_event.is_set():
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)

            if self._piper_model is None:
                self._piper_model = PiperVoice.load(str(model_path))

            self._piper_last_used = time.monotonic()
            self._schedule_piper_idle_locked()

            if cancel_event.is_set():
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)

            syn_cfg = SynthesisConfig(length_scale=0.96, noise_scale=0.667, noise_w_scale=0.8)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                self._piper_model.synthesize_wav(prepared, wf, syn_config=syn_cfg)
            wav_bytes = buf.getvalue()

        if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF":
            raise SpeechServiceError("tts_failed", "Piper voice returned empty audio.", 502)
        return wav_bytes

    def _synthesize_edge_english(
        self,
        text: str,
        *,
        voice_name: str,
        timeout_sec: float,
        cancel_event: threading.Event,
    ) -> bytes:
        import asyncio
        import edge_tts

        prepared = self._prepare_english_for_kokoro(text)
        if not prepared:
            raise SpeechServiceError("empty_text", "There is no readable text in this response.", 400)

        effective_voice = voice_name if voice_name in EDGE_VOICE_BY_NAME else DEFAULT_EDGE_VOICE

        async def _run() -> bytes:
            comm = edge_tts.Communicate(prepared, voice=effective_voice, rate="+4%")
            chunks: List[bytes] = []
            async for chunk in comm.stream():
                if cancel_event.is_set():
                    raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)
                if chunk.get("type") == "audio" and chunk.get("data"):
                    chunks.append(chunk["data"])
            return b"".join(chunks)

        async def _run_with_timeout() -> bytes:
            return await asyncio.wait_for(_run(), timeout=min(timeout_sec, 12.0))

        mp3_bytes = asyncio.run(_run_with_timeout())
        if len(mp3_bytes) < 128:
            raise SpeechServiceError("tts_failed", "Edge Neural voice returned empty audio.", 502)
        return mp3_bytes

    @staticmethod
    def _roman_urdu_to_urdu_script_for_tts(text: str) -> str:
        """
        Prepare Roman Urdu (or Urdu script) text for native Pakistani Urdu neural TTS
        (`ur-PK-UzmaNeural` / `ur-PK-AsadNeural`). Converts Roman Urdu words into fluent
        Urdu script while keeping English product/medicine names and exact figures intact.
        """
        s = (text or "").strip()
        if not s:
            return ""
        # Drop technical source citations like "Source: tbl_22"
        s = re.sub(r"\bSource:\s*tbl_[a-zA-Z0-9_]+\b\.?", "", s, flags=re.IGNORECASE).strip()
        # Natural Urdu units & currency
        s = re.sub(r"\b(?:PKR|Rs\.?)\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 روپے", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 فیصد", s)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*mg\b", r"\1 ملی گرام", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*ml\b", r"\1 ملی لیٹر", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*&\s*", " اور ", s)

        if contains_urdu_or_devanagari(s):
            return re.sub(r"\s+", " ", s).strip()

        # In Online Mode, use one fast cloud LLM call to transliterate Roman Urdu -> fluent Urdu script
        # while keeping English brand/product/medical terms untouched so ur-PK Neural sounds 100% native.
        try:
            from app.core.llm import llm as _global_llm
            if hasattr(_global_llm, "is_online_mode") and _global_llm.is_online_mode():
                converted = _global_llm.chat(
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Convert the Roman Urdu text into natural Pakistani Urdu script (Nastaliq) for voice narration.\n"
                                "Rules:\n"
                                "- Convert all Roman Urdu words accurately into Urdu script.\n"
                                "- Keep all numbers, dates, and English medicine/brand/category names (like Panadol, Jardiance, Antidiabetic, Cardiovascular) in English or standard Urdu phonetics.\n"
                                "- Do NOT translate meaning, do NOT add or remove facts, do NOT explain.\n"
                                "- Output ONLY the converted text ready to be spoken."
                            ),
                        },
                        {"role": "user", "content": s},
                    ],
                    options={"temperature": 0.0, "max_tokens": min(400, max(120, len(s) * 2))},
                )
                cleaned_out = re.sub(r"\s+", " ", (converted or "").strip())
                if cleaned_out and contains_urdu_or_devanagari(cleaned_out):
                    return cleaned_out
        except Exception as exc:
            logger.debug("Online Roman-Urdu -> Urdu script transliteration skipped (%s); using local map", exc)

        # Deterministic word-level fallback
        def _rep(match: re.Match[str]) -> str:
            w = match.group(0)
            return _ROMAN_TO_URDU_FALLBACK.get(w.lower(), w)

        return re.sub(r"\b[A-Za-z]+\b", _rep, s).strip()

    def _synthesize_edge_urdu(
        self,
        text: str,
        *,
        voice_name: str,
        timeout_sec: float,
        cancel_event: threading.Event,
    ) -> bytes:
        import asyncio
        import edge_tts

        prepared = self._roman_urdu_to_urdu_script_for_tts(text)
        if not prepared:
            raise SpeechServiceError("empty_text", "There is no readable text in this response.", 400)

        effective_voice = voice_name if voice_name in EDGE_URDU_VOICE_BY_NAME else DEFAULT_EDGE_URDU_VOICE

        async def _run() -> bytes:
            comm = edge_tts.Communicate(prepared, voice=effective_voice, rate="+4%")
            chunks: List[bytes] = []
            async for chunk in comm.stream():
                if cancel_event.is_set():
                    raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)
                if chunk.get("type") == "audio" and chunk.get("data"):
                    chunks.append(chunk["data"])
            return b"".join(chunks)

        async def _run_with_timeout() -> bytes:
            return await asyncio.wait_for(_run(), timeout=min(timeout_sec, 12.0))

        mp3_bytes = asyncio.run(_run_with_timeout())
        if len(mp3_bytes) < 128:
            raise SpeechServiceError("tts_failed", "Edge Neural Urdu voice returned empty audio.", 502)
        return mp3_bytes

    def find_kokoro_en_dir(self) -> Optional[Path]:
        cand = self._speech_root() / "tts-kokoro-en"
        voices_file = cand / "voices-v1.0.bin"
        if not voices_file.is_file():
            return None
        for model_name in ("kokoro-v1.0.int8.onnx", "kokoro-v1.0.onnx"):
            if (cand / model_name).is_file():
                return cand.resolve()
        return None

    def _resolve_kokoro_model_file(self, kokoro_dir: Path) -> Optional[Path]:
        for model_name in ("kokoro-v1.0.int8.onnx", "kokoro-v1.0.onnx"):
            p = kokoro_dir / model_name
            if p.is_file():
                return p
        return None

    def _unload_kokoro_locked(self) -> None:
        if self._kokoro_idle_timer is not None:
            self._kokoro_idle_timer.cancel()
            self._kokoro_idle_timer = None
        self._kokoro_model = None

    def _schedule_kokoro_idle_locked(self) -> None:
        if self._kokoro_idle_timer is not None:
            self._kokoro_idle_timer.cancel()
            self._kokoro_idle_timer = None
        idle_sec = max(15.0, float(settings.speech_tts_idle_unload_sec))
        t = threading.Timer(idle_sec, self._maybe_unload_kokoro)
        t.daemon = True
        t.start()
        self._kokoro_idle_timer = t

    def _maybe_unload_kokoro(self) -> None:
        with self._kokoro_lock:
            if self._kokoro_model is None:
                return
            if time.monotonic() - self._kokoro_last_used >= max(10.0, float(settings.speech_tts_idle_unload_sec) - 1.0):
                self._unload_kokoro_locked()
            else:
                self._schedule_kokoro_idle_locked()

    @staticmethod
    def _prepare_english_for_kokoro(text: str) -> str:
        """Make business/pharmacy English read smoothly and conversationally."""
        s = (text or "").strip()
        if not s:
            return ""
        # Drop technical table citations like "Source: tbl_22" from spoken narration
        s = re.sub(r"\bSource:\s*tbl_[a-zA-Z0-9_]+\b\.?", "", s, flags=re.IGNORECASE)
        # Natural currency & unit phrasing
        s = re.sub(r"\b(?:PKR|Rs\.?)\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 rupees", s, flags=re.IGNORECASE)
        s = re.sub(r"\bUSD\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"$\1", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*mg\b", r"\1 milligrams", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*ml\b", r"\1 milliliters", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*mcg\b", r"\1 micrograms", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 percent", s)
        # Conversational conjunctions for slashes and ampersands (e.g. "Cough/Cold", "Cardiovascular & Hypertension")
        s = re.sub(r"\s*&\s*", " and ", s)
        s = re.sub(r"([A-Za-z]+)/([A-Za-z]+)", r"\1 and \2", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def _synthesize_kokoro_english(
        self,
        text: str,
        *,
        kokoro_dir: Path,
        voice_name: str,
        cancel_event: threading.Event,
    ) -> bytes:
        import numpy as np
        from kokoro_onnx import Kokoro

        model_path = self._resolve_kokoro_model_file(kokoro_dir)
        voices_path = kokoro_dir / "voices-v1.0.bin"
        if model_path is None or not voices_path.is_file():
            raise SpeechServiceError("tts_voice_unavailable", "Local neural English voice files are missing.", 503)

        voice_spec = KOKORO_VOICE_BY_NAME.get(voice_name) or KOKORO_VOICE_BY_NAME[DEFAULT_KOKORO_VOICE]
        effective_voice = voice_spec["name"]
        effective_lang = voice_spec.get("lang", "en-us")

        prepared = self._prepare_english_for_kokoro(text)
        if not prepared:
            raise SpeechServiceError("empty_text", "There is no readable text in this response.", 400)

        with self._kokoro_lock:
            if cancel_event.is_set():
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)

            if self._kokoro_model is None:
                self._kokoro_model = Kokoro(str(model_path), str(voices_path))

            self._kokoro_last_used = time.monotonic()
            self._schedule_kokoro_idle_locked()

            if cancel_event.is_set():
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)

            samples, sample_rate = self._kokoro_model.create(
                prepared,
                voice=effective_voice,
                speed=1.02,
                lang=effective_lang,
            )

        waveform = np.asarray(samples, dtype=np.float32)
        peak = float(np.max(np.abs(waveform))) if waveform.size else 0.0
        if peak > 1e-5:
            waveform = np.clip(waveform * (0.88 / peak), -1.0, 1.0)
        pcm16 = (waveform * 32767.0).astype(np.int16)

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate))
            wf.writeframes(pcm16.tobytes())
        return buf.getvalue()

    def find_mms_urdu_dir(self) -> Optional[Path]:
        cand = self._speech_root() / "tts-mms-urd-latin"
        if (cand / "model.safetensors").is_file() and (cand / "vocab.json").is_file():
            return cand.resolve()
        return None

    def find_espeak_binary(self) -> Optional[Path]:
        if settings.speech_espeak_path:
            p = Path(settings.speech_espeak_path).expanduser().resolve()
            return p if p.is_file() else None
        candidates = [
            self._speech_root() / "espeak-ng" / "espeak-ng.exe",
            self._speech_root() / "espeak-ng" / "eSpeak NG" / "espeak-ng.exe",
            Path(r"C:\Program Files\eSpeak NG\espeak-ng.exe"),
            Path(r"C:\Program Files (x86)\eSpeak NG\espeak-ng.exe"),
        ]
        for cand in candidates:
            if cand.is_file():
                return cand.resolve()
        found = shutil.which("espeak-ng")
        return Path(found).resolve() if found else None

    def _is_sapi_alive(self) -> bool:
        proc = self._sapi_proc
        return proc is not None and proc.poll() is None

    def _stop_sapi_locked(self) -> None:
        if self._sapi_idle_timer is not None:
            self._sapi_idle_timer.cancel()
            self._sapi_idle_timer = None
        proc = self._sapi_proc
        self._sapi_proc = None
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.write('{"op":"quit"}\n')
                    proc.stdin.flush()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.5)
                except Exception:
                    pass

    def _schedule_sapi_idle_locked(self) -> None:
        if self._sapi_idle_timer is not None:
            self._sapi_idle_timer.cancel()
            self._sapi_idle_timer = None
        idle_sec = max(15.0, float(settings.speech_tts_idle_unload_sec))
        t = threading.Timer(idle_sec, self._maybe_unload_sapi)
        t.daemon = True
        t.start()
        self._sapi_idle_timer = t

    def _maybe_unload_sapi(self) -> None:
        with self._sapi_lock:
            if not self._is_sapi_alive():
                return
            if time.monotonic() - self._sapi_last_used >= max(10.0, float(settings.speech_tts_idle_unload_sec) - 1.0):
                self._stop_sapi_locked()
            else:
                self._schedule_sapi_idle_locked()

    def _ensure_sapi_started_locked(self) -> subprocess.Popen:
        if self._is_sapi_alive() and self._sapi_proc is not None:
            self._sapi_last_used = time.monotonic()
            self._schedule_sapi_idle_locked()
            return self._sapi_proc

        self._stop_sapi_locked()
        if os.name != "nt":
            raise SpeechServiceError(
                "tts_voice_unavailable",
                "Local Windows voice synthesis is only available on Windows.",
                503,
            )

        ps_exe = shutil.which("powershell.exe") or r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        encoded = base64.b64encode(_PS_SAPI_WORKER_SCRIPT.encode("utf-16-le")).decode("ascii")
        cmd = [
            ps_exe,
            "-NoProfile",
            "-NonInteractive",
            "-NoLogo",
            "-EncodedCommand",
            encoded,
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=_creation_flags(),
        )
        # Wait for ready banner
        ready_line = proc.stdout.readline() if proc.stdout else ""
        try:
            ready_obj = json.loads(ready_line) if ready_line else {}
        except json.JSONDecodeError:
            ready_obj = {}
        if not ready_obj.get("ready"):
            try:
                proc.kill()
            except Exception:
                pass
            raise SpeechServiceError(
                "tts_voice_unavailable",
                "Could not initialize local Windows speech synthesizer.",
                503,
            )
        self._sapi_proc = proc
        self._sapi_last_used = time.monotonic()
        self._schedule_sapi_idle_locked()
        return proc

    def _sapi_rpc_locked(self, payload: Dict[str, Any], timeout_sec: float) -> Dict[str, Any]:
        proc = self._ensure_sapi_started_locked()
        assert proc.stdin is not None and proc.stdout is not None
        result: Dict[str, Any] = {}
        done = threading.Event()

        def _io() -> None:
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                if not line:
                    result["error"] = "Local Windows voice worker exited unexpectedly."
                else:
                    result["data"] = json.loads(line)
            except Exception as exc:
                result["error"] = str(exc)
            finally:
                done.set()

        t = threading.Thread(target=_io, daemon=True, name="sapi-rpc")
        t.start()
        if not done.wait(timeout=timeout_sec):
            self._stop_sapi_locked()
            raise SpeechServiceError(
                "tts_timeout",
                "Local voice synthesis timed out. Please try again.",
                504,
            )
        self._sapi_last_used = time.monotonic()
        self._schedule_sapi_idle_locked()
        if "error" in result:
            self._stop_sapi_locked()
            raise SpeechServiceError("tts_failed", str(result["error"]), 503)
        data = result.get("data") or {}
        if not data.get("ok"):
            raise SpeechServiceError(
                "tts_failed",
                f"Local voice synthesis error: {data.get('error', 'unknown error')}",
                503,
            )
        return data

    def list_windows_voices(self, *, force_refresh: bool = False) -> List[Dict[str, str]]:
        if not force_refresh and self._voices_cache is not None and (time.monotonic() - self._voices_checked_at) < 300.0:
            return list(self._voices_cache)
        if os.name != "nt":
            self._voices_cache = []
            self._voices_checked_at = time.monotonic()
            return []

        # Fast, zero-process registry probe so capability checks keep SAPI completely idle.
        reg_voices = self._probe_sapi_voices_from_registry()
        if reg_voices:
            self._voices_cache = reg_voices
            self._voices_checked_at = time.monotonic()
            return list(reg_voices)

        try:
            with self._sapi_lock:
                data = self._sapi_rpc_locked({"op": "voices"}, timeout_sec=8.0)
            voices_raw = data.get("voices") or []
            if isinstance(voices_raw, dict):
                voices_raw = [voices_raw]
            voices = [
                {
                    "name": str(v.get("name", "")),
                    "culture": str(v.get("culture", "")),
                    "gender": str(v.get("gender", "")),
                }
                for v in voices_raw
                if isinstance(v, dict) and v.get("name")
            ]
            self._voices_cache = voices
            self._voices_checked_at = time.monotonic()
            return list(voices)
        except Exception as exc:
            logger.warning("Failed to inspect installed Windows voices: %s", exc)
            return []

    @staticmethod
    def _probe_sapi_voices_from_registry() -> List[Dict[str, str]]:
        """Read installed local SAPI5 desktop voices from Windows Registry without loading System.Speech."""
        if os.name != "nt":
            return []
        try:
            import winreg
        except ImportError:
            return []

        lcid_to_culture = {
            "409": "en-US",
            "809": "en-GB",
            "c09": "en-AU",
            "1009": "en-CA",
            "4009": "en-IN",
            "420": "ur-PK",
        }
        voices: List[Dict[str, str]] = []
        seen = set()
        reg_paths = [
            r"SOFTWARE\Microsoft\Speech\Voices\Tokens",
            r"SOFTWARE\WOW6432Node\Microsoft\Speech\Voices\Tokens",
        ]
        for reg_path in reg_paths:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_path) as tokens_key:
                    subcount = winreg.QueryInfoKey(tokens_key)[0]
                    for i in range(subcount):
                        subname = winreg.EnumKey(tokens_key, i)
                        try:
                            with winreg.OpenKey(tokens_key, f"{subname}\\Attributes") as attr_key:
                                name = str(winreg.QueryValueEx(attr_key, "Name")[0]).strip()
                                if not name or name in seen:
                                    continue
                                lang_raw = str(winreg.QueryValueEx(attr_key, "Language")[0]).split(";")[0].strip().lower()
                                gender = ""
                                try:
                                    gender = str(winreg.QueryValueEx(attr_key, "Gender")[0]).strip()
                                except OSError:
                                    pass
                                culture = lcid_to_culture.get(lang_raw, "en-US" if "409" in lang_raw else lang_raw)
                                seen.add(name)
                                voices.append({"name": name, "culture": culture, "gender": gender})
                        except OSError:
                            continue
            except OSError:
                continue
        return voices

    def _pick_english_voice(
        self,
        voices: List[Dict[str, str]],
        requested: Optional[str],
        *,
        edge_available: bool = False,
        piper_available: bool = False,
        kokoro_available: bool = False,
    ) -> Optional[str]:
        all_names = {v["name"] for v in voices}
        if edge_available:
            all_names.update(EDGE_VOICE_BY_NAME.keys())
        if piper_available:
            all_names.update(PIPER_VOICE_BY_NAME.keys())
        if kokoro_available:
            all_names.update(KOKORO_VOICE_BY_NAME.keys())
        if requested and requested in all_names:
            return requested
        prefs = load_speech_prefs()
        saved = prefs.get("tts_voice")
        if isinstance(saved, str) and saved in all_names:
            # Auto-upgrade legacy robotic Windows Desktop voices to neural voice
            if saved in ("Microsoft David Desktop", "Microsoft Zira Desktop"):
                if edge_available:
                    return DEFAULT_EDGE_VOICE
                if piper_available:
                    return DEFAULT_PIPER_VOICE
            return saved
        if edge_available:
            return DEFAULT_EDGE_VOICE
        if piper_available:
            return DEFAULT_PIPER_VOICE
        if kokoro_available:
            return DEFAULT_KOKORO_VOICE
        for v in voices:
            if v["culture"].lower().startswith("en"):
                return v["name"]
        return None

    def get_capabilities(self, *, probe_voices: bool = True) -> Dict[str, Any]:
        prefs = load_speech_prefs()
        edge_available = bool(settings.speech_enabled and _is_online_tts_allowed())
        piper_model = self.find_piper_en_model()
        piper_available = bool(settings.speech_enabled and piper_model is not None)
        kokoro_dir = self.find_kokoro_en_dir()
        kokoro_available = bool(settings.speech_enabled and kokoro_dir is not None)
        voices = self.list_windows_voices() if (settings.speech_enabled and probe_voices) else (self._voices_cache or [])
        sapi_english = [
            {**v, "label": f"{v['name']} ({v['culture']} · Classic)", "engine": "windows-sapi"}
            for v in voices
            if v["culture"].lower().startswith("en")
        ]
        english_voices: List[Dict[str, str]] = []
        if edge_available:
            english_voices.extend(dict(v) for v in EDGE_NEURAL_VOICES)
        if piper_available:
            english_voices.extend(
                {"name": v["name"], "label": v["label"], "culture": v["culture"], "gender": v["gender"], "engine": "piper-onnx"}
                for v in PIPER_ENGLISH_VOICES
            )
        if kokoro_available:
            english_voices.extend(
                {"name": v["name"], "label": v["label"], "culture": v["culture"], "gender": v["gender"], "engine": "kokoro-onnx"}
                for v in KOKORO_ENGLISH_VOICES
            )
        english_voices.extend(sapi_english)
        selected_voice = self._pick_english_voice(
            voices,
            None,
            edge_available=edge_available,
            piper_available=piper_available,
            kokoro_available=kokoro_available,
        )
        espeak_path = self.find_espeak_binary()
        mms_dir = self.find_mms_urdu_dir()
        piper_ur_models = self.find_piper_ur_models()

        urdu_voices: List[Dict[str, str]] = []
        if edge_available:
            urdu_voices.extend(dict(v) for v in EDGE_URDU_VOICES)
        if settings.speech_enabled and piper_ur_models:
            for v in PIPER_URDU_VOICES:
                if v["name"] in piper_ur_models:
                    urdu_voices.append({
                        "name": v["name"],
                        "label": v["label"],
                        "culture": v["culture"],
                        "gender": v["gender"],
                        "engine": "piper-onnx",
                    })
        if settings.speech_enabled and mms_dir is not None:
            urdu_voices.append({
                "name": "mms-tts-urd-latin",
                "label": "MMS Neural (Roman Urdu · Offline Local)",
                "culture": "ur-PK",
                "gender": "Neutral",
                "engine": "mms-tts-urd-latin",
            })
        saved_ur = prefs.get("tts_voice_ur")
        urdu_names = {v["name"] for v in urdu_voices}
        if isinstance(saved_ur, str) and saved_ur in urdu_names:
            selected_urdu_voice: Optional[str] = saved_ur
        elif edge_available:
            selected_urdu_voice = DEFAULT_EDGE_URDU_VOICE
        elif settings.speech_enabled and piper_ur_models:
            selected_urdu_voice = DEFAULT_PIPER_URDU_VOICE if DEFAULT_PIPER_URDU_VOICE in piper_ur_models else next(iter(piper_ur_models))
        elif settings.speech_enabled and mms_dir is not None:
            selected_urdu_voice = "mms-tts-urd-latin"
        else:
            selected_urdu_voice = "ur" if (settings.speech_enabled and espeak_path is not None) else None

        en_ready = bool(settings.speech_enabled and len(english_voices) > 0)
        ur_ready = bool(settings.speech_enabled and (edge_available or bool(piper_ur_models) or mms_dir is not None or espeak_path is not None))
        if selected_voice in EDGE_VOICE_BY_NAME and edge_available:
            engine_en = "edge-tts"
        elif selected_voice in PIPER_VOICE_BY_NAME and piper_available:
            engine_en = "piper-onnx"
        elif selected_voice in KOKORO_VOICE_BY_NAME and kokoro_available:
            engine_en = "kokoro-onnx"
        else:
            engine_en = "windows-sapi" if en_ready else None
        if selected_urdu_voice in EDGE_URDU_VOICE_BY_NAME and edge_available:
            engine_ur = "edge-tts"
        elif selected_urdu_voice in piper_ur_models and settings.speech_enabled:
            engine_ur = "piper-onnx"
        elif settings.speech_enabled and mms_dir is not None:
            engine_ur = "mms-tts-urd-latin"
        else:
            engine_ur = "espeak-ng" if (settings.speech_enabled and espeak_path is not None) else None

        reason: Optional[str] = None
        action: Optional[str] = None
        if not settings.speech_enabled:
            reason = "Offline read-aloud is disabled in local settings."
            action = "Enable KONNECT_SPEECH_ENABLED=true to use read-aloud."
        elif not en_ready:
            reason = "No compatible local English voice is installed."
            action = "Install an English speech voice pack in Windows Settings > Time & language > Speech."

        return {
            "enabled": bool(settings.speech_enabled),
            "ready": en_ready or ur_ready,
            "english_ready": en_ready,
            "urdu_ready": ur_ready,
            "engine_en": engine_en,
            "engine_ur": engine_ur,
            "espeak_pinned_version": ESPEAK_NG_PINNED_VERSION,
            "voices": english_voices,
            "selected_voice": selected_voice or (str(prefs["tts_voice"]) if prefs.get("tts_voice") else None),
            "urdu_voices": urdu_voices,
            "selected_urdu_voice": selected_urdu_voice,
            "max_chars": int(settings.speech_tts_max_chars),
            "reason": reason,
            "action": action,
        }

    def update_voice(self, voice_name: Optional[str] = None, *, voice_ur: Optional[str] = None) -> Dict[str, Any]:
        updates: Dict[str, object] = {}
        edge_available = _is_online_tts_allowed()
        if voice_name is not None:
            if voice_name:
                piper_available = self.find_piper_en_model() is not None
                kokoro_available = self.find_kokoro_en_dir() is not None
                voices = self.list_windows_voices()
                valid = (
                    any(v["name"] == voice_name for v in voices)
                    or (edge_available and voice_name in EDGE_VOICE_BY_NAME)
                    or (piper_available and voice_name in PIPER_VOICE_BY_NAME)
                    or (kokoro_available and voice_name in KOKORO_VOICE_BY_NAME)
                )
                if not valid:
                    raise SpeechServiceError(
                        "tts_voice_unavailable",
                        f"Installed voice '{voice_name}' was not found.",
                        400,
                    )
            updates["tts_voice"] = voice_name
        if voice_ur is not None:
            if voice_ur:
                piper_ur_models = self.find_piper_ur_models()
                mms_available = self.find_mms_urdu_dir() is not None
                valid_ur = (
                    (edge_available and voice_ur in EDGE_URDU_VOICE_BY_NAME)
                    or (voice_ur in piper_ur_models)
                    or (mms_available and voice_ur == "mms-tts-urd-latin")
                )
                if not valid_ur:
                    raise SpeechServiceError(
                        "tts_voice_unavailable",
                        f"Urdu voice '{voice_ur}' is not available in the current mode.",
                        400,
                    )
            updates["tts_voice_ur"] = voice_ur
        if updates:
            save_speech_prefs(updates)
        return self.get_capabilities(probe_voices=True)

    def _unload_mms_locked(self) -> None:
        if self._mms_idle_timer is not None:
            self._mms_idle_timer.cancel()
            self._mms_idle_timer = None
        self._mms_model = None
        self._mms_tokenizer = None
        self._mms_vocab = None

    def _schedule_mms_idle_locked(self) -> None:
        if self._mms_idle_timer is not None:
            self._mms_idle_timer.cancel()
            self._mms_idle_timer = None
        idle_sec = max(15.0, float(settings.speech_tts_idle_unload_sec))
        t = threading.Timer(idle_sec, self._maybe_unload_mms)
        t.daemon = True
        t.start()
        self._mms_idle_timer = t

    def _maybe_unload_mms(self) -> None:
        with self._mms_lock:
            if self._mms_model is None:
                return
            if time.monotonic() - self._mms_last_used >= max(10.0, float(settings.speech_tts_idle_unload_sec) - 1.0):
                self._unload_mms_locked()
            else:
                self._schedule_mms_idle_locked()

    @staticmethod
    def _prepare_roman_urdu_for_mms(text: str, vocab: set[str]) -> str:
        s = text or ""
        s = re.sub(r"\bSource:\s*tbl_[a-zA-Z0-9_]+\b\.?", "", s, flags=re.IGNORECASE)
        if contains_urdu_or_devanagari(s):
            s = transliterate_to_roman_urdu(s)
        # Natural Urdu pronunciation expansions for business/pharmacy figures
        s = re.sub(r"\b(?:PKR|Rs\.?)\s*", "rupay ", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+)\s*%", r"\1 feesad", s)
        s = re.sub(r"(\d+)\s*mg\b", r"\1 milligram", s, flags=re.IGNORECASE)
        s = re.sub(r"(\d+)\s*ml\b", r"\1 milliliter", s, flags=re.IGNORECASE)
        s = s.replace("&", " aur ")
        # Replace commas/periods with brief space pauses; map Latin chars outside MMS vocab
        s = s.lower().replace("v", "w").replace("x", "ks")
        s = "".join(ch if ch in vocab else " " for ch in s)
        return re.sub(r"\s+", " ", s).strip()

    def _synthesize_mms_urdu(
        self,
        text: str,
        *,
        mms_dir: Path,
        cancel_event: threading.Event,
    ) -> bytes:
        import numpy as np
        import torch
        from transformers import AutoTokenizer, VitsModel

        with self._mms_lock:
            if cancel_event.is_set():
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)

            if self._mms_model is None or self._mms_tokenizer is None:
                self._mms_tokenizer = AutoTokenizer.from_pretrained(str(mms_dir), local_files_only=True)
                model = VitsModel.from_pretrained(str(mms_dir), local_files_only=True)
                model.to("cpu")
                model.eval()
                self._mms_model = model
                self._mms_vocab = set(self._mms_tokenizer.get_vocab().keys())

            self._mms_last_used = time.monotonic()
            self._schedule_mms_idle_locked()

            prepared = self._prepare_roman_urdu_for_mms(text, self._mms_vocab or set())
            if not prepared:
                raise SpeechServiceError("empty_text", "There is no readable text in this response.", 400)

            if cancel_event.is_set():
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)

            inputs = self._mms_tokenizer(prepared, return_tensors="pt")
            with torch.no_grad():
                waveform = self._mms_model(**inputs).waveform[0].cpu().numpy()

            sample_rate = int(getattr(self._mms_model.config, "sampling_rate", 16000))

        # Gently peak-normalize so audio volume is clear and consistent with Windows SAPI
        peak = float(np.max(np.abs(waveform))) if waveform.size else 0.0
        if peak > 1e-5:
            waveform = np.clip(waveform * (0.85 / peak), -1.0, 1.0)
        pcm16 = (waveform * 32767.0).astype(np.int16)

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm16.tobytes())
        return buf.getvalue()

    def _synthesize_espeak_urdu(
        self,
        text: str,
        *,
        espeak_path: Path,
        timeout_sec: float,
        cancel_event: threading.Event,
    ) -> bytes:
        cmd = [str(espeak_path)]
        # Support portable/extracted eSpeak NG installs where espeak-ng-data sits beside espeak-ng.exe
        portable_data = espeak_path.parent / "espeak-ng-data"
        if portable_data.is_dir():
            cmd.extend(["--path", str(espeak_path.parent)])
        cmd.extend(["-v", "ur", "--stdin", "--stdout"])
        proc = subprocess.Popen(
            cmd,
            cwd=str(espeak_path.parent),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_creation_flags(),
        )
        assert proc.stdin is not None and proc.stdout is not None
        out_holder: Dict[str, Any] = {}
        done = threading.Event()

        def _comm() -> None:
            try:
                stdout_data, stderr_data = proc.communicate(input=text.encode("utf-8"))
                out_holder["stdout"] = stdout_data
                out_holder["stderr"] = stderr_data
                out_holder["rc"] = proc.returncode
            except Exception as exc:
                out_holder["error"] = exc
            finally:
                done.set()

        t = threading.Thread(target=_comm, daemon=True, name="espeak-tts")
        t.start()

        deadline = time.monotonic() + timeout_sec
        while not done.is_set():
            if cancel_event.is_set():
                try:
                    proc.kill()
                except Exception:
                    pass
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)
            if time.monotonic() > deadline:
                try:
                    proc.kill()
                except Exception:
                    pass
                raise SpeechServiceError("tts_timeout", "Urdu voice synthesis timed out.", 504)
            done.wait(timeout=0.03)

        if "error" in out_holder or int(out_holder.get("rc", 1)) != 0:
            raise SpeechServiceError(
                "tts_urdu_failed",
                "Local Urdu speech synthesis (eSpeak NG) failed. Please retry.",
                502,
            )
        wav_bytes = out_holder.get("stdout") or b""
        if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF":
            raise SpeechServiceError(
                "tts_urdu_failed",
                "eSpeak NG did not return valid WAV audio.",
                502,
            )
        return wav_bytes

    def synthesize(
        self,
        text: str,
        *,
        language: str = "auto",
        voice: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        if not settings.speech_enabled:
            raise SpeechServiceError("speech_disabled", "Offline read-aloud is disabled.", 503)

        cancel_ev = cancel_event or threading.Event()
        cleaned = clean_text_for_speech(text)
        if not cleaned:
            raise SpeechServiceError("empty_text", "There is no readable text in this response.", 400)

        max_chars = int(settings.speech_tts_max_chars)
        if len(cleaned) > max_chars:
            raise SpeechServiceError(
                "text_too_long",
                f"Synthesis segment exceeds the {max_chars}-character server limit.",
                413,
            )

        target_lang = detect_speech_language(cleaned) if language == "auto" else language
        timeout_sec = max(3.0, float(settings.speech_tts_timeout_sec))

        if cancel_ev.is_set():
            raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)

        t0 = time.perf_counter()
        if target_lang == "ur":
            # 1. Online Pakistani Urdu Neural Voice (ur-PK-UzmaNeural / ur-PK-AsadNeural)
            edge_available = _is_online_tts_allowed()
            piper_ur_models = self.find_piper_ur_models()
            default_offline_ur = (
                DEFAULT_PIPER_URDU_VOICE
                if DEFAULT_PIPER_URDU_VOICE in piper_ur_models
                else (next(iter(piper_ur_models)) if piper_ur_models else "mms-tts-urd-latin")
            )
            prefs = load_speech_prefs()
            saved_ur = prefs.get("tts_voice_ur")
            valid_ur_choices = set(EDGE_URDU_VOICE_BY_NAME) | set(piper_ur_models) | {"mms-tts-urd-latin"}
            chosen_ur = (
                voice
                if (voice and voice in valid_ur_choices)
                else (
                    str(saved_ur)
                    if isinstance(saved_ur, str) and saved_ur in valid_ur_choices
                    else (DEFAULT_EDGE_URDU_VOICE if edge_available else default_offline_ur)
                )
            )
            if edge_available and chosen_ur in EDGE_URDU_VOICE_BY_NAME:
                try:
                    mp3_bytes = self._synthesize_edge_urdu(
                        cleaned,
                        voice_name=chosen_ur,
                        timeout_sec=timeout_sec,
                        cancel_event=cancel_ev,
                    )
                    return {
                        "wav_bytes": mp3_bytes,
                        "media_type": "audio/mpeg",
                        "engine": "edge-tts",
                        "language": "ur",
                        "voice": chosen_ur,
                        "synthesis_ms": int(round((time.perf_counter() - t0) * 1000)),
                    }
                except SpeechServiceError:
                    raise
                except Exception as exc:
                    logger.warning("Edge Neural Urdu synthesis failed (%s); falling back to local Piper/MMS-TTS", exc)

            # 2. Offline Fast Pakistani Urdu Neural Voice (Piper VITS ONNX — 22050 Hz clear studio voice)
            if piper_ur_models and chosen_ur != "mms-tts-urd-latin":
                piper_ur_voice = chosen_ur if chosen_ur in piper_ur_models else default_offline_ur
                piper_ur_path = piper_ur_models.get(piper_ur_voice)
                if piper_ur_path is not None:
                    try:
                        wav_bytes = self._synthesize_piper_urdu(
                            cleaned,
                            voice_name=piper_ur_voice,
                            model_path=piper_ur_path,
                            cancel_event=cancel_ev,
                        )
                        return {
                            "wav_bytes": wav_bytes,
                            "media_type": "audio/wav",
                            "engine": "piper-onnx",
                            "language": "ur",
                            "voice": piper_ur_voice,
                            "synthesis_ms": int(round((time.perf_counter() - t0) * 1000)),
                        }
                    except SpeechServiceError:
                        raise
                    except Exception as exc:
                        logger.warning("Piper Urdu synthesis failed (%s); falling back to local MMS-TTS", exc)

            # 3. Offline Neural Roman Urdu (Meta MMS-TTS)
            mms_dir = self.find_mms_urdu_dir()
            if mms_dir is not None:
                try:
                    wav_bytes = self._synthesize_mms_urdu(
                        cleaned,
                        mms_dir=mms_dir,
                        cancel_event=cancel_ev,
                    )
                    return {
                        "wav_bytes": wav_bytes,
                        "media_type": "audio/wav",
                        "engine": "mms-tts-urd-latin",
                        "language": "ur",
                        "voice": "mms-tts-urd-latin",
                        "synthesis_ms": int(round((time.perf_counter() - t0) * 1000)),
                    }
                except SpeechServiceError:
                    raise
                except Exception as exc:
                    logger.warning("MMS-TTS Roman Urdu synthesis failed (%s); falling back to eSpeak NG", exc)

            espeak_path = self.find_espeak_binary()
            if espeak_path is None:
                raise SpeechServiceError(
                    "tts_urdu_unavailable",
                    "Offline Urdu read-aloud requires the local Urdu neural voice or eSpeak NG. See docs/OFFLINE_SPEECH_SETUP.md to install it.",
                    503,
                )
            wav_bytes = self._synthesize_espeak_urdu(
                cleaned,
                espeak_path=espeak_path,
                timeout_sec=timeout_sec,
                cancel_event=cancel_ev,
            )
            return {
                "wav_bytes": wav_bytes,
                "engine": "espeak-ng",
                "language": "ur",
                "voice": "ur",
                "synthesis_ms": int(round((time.perf_counter() - t0) * 1000)),
            }

        edge_available = _is_online_tts_allowed()
        piper_model = self.find_piper_en_model()
        piper_available = piper_model is not None
        kokoro_dir = self.find_kokoro_en_dir()
        kokoro_available = kokoro_dir is not None
        voices = self.list_windows_voices()
        chosen_voice = self._pick_english_voice(
            voices,
            voice,
            edge_available=edge_available,
            piper_available=piper_available,
            kokoro_available=kokoro_available,
        )
        if not chosen_voice:
            raise SpeechServiceError(
                "tts_voice_unavailable",
                "No compatible local English voice is installed. Add a Windows speech voice in OS settings.",
                503,
            )

        # 1. Online Neural Conversational Voice (Edge TTS — ultra-natural human prosody)
        if edge_available and chosen_voice in EDGE_VOICE_BY_NAME:
            try:
                mp3_bytes = self._synthesize_edge_english(
                    cleaned,
                    voice_name=chosen_voice,
                    timeout_sec=timeout_sec,
                    cancel_event=cancel_ev,
                )
                return {
                    "wav_bytes": mp3_bytes,
                    "media_type": "audio/mpeg",
                    "engine": "edge-tts",
                    "language": "en",
                    "voice": chosen_voice,
                    "synthesis_ms": int(round((time.perf_counter() - t0) * 1000)),
                }
            except SpeechServiceError:
                raise
            except Exception as exc:
                logger.warning("Edge Neural English synthesis failed (%s); falling back to local neural voice", exc)
                chosen_voice = DEFAULT_PIPER_VOICE if piper_available else (
                    next((v["name"] for v in voices if v["culture"].lower().startswith("en")), "")
                )

        # 2. Offline Fast Neural Conversational Voice (Piper VITS ONNX — CPU real-time)
        if piper_model is not None and chosen_voice in PIPER_VOICE_BY_NAME:
            try:
                wav_bytes = self._synthesize_piper_english(
                    cleaned,
                    model_path=piper_model,
                    cancel_event=cancel_ev,
                )
                return {
                    "wav_bytes": wav_bytes,
                    "media_type": "audio/wav",
                    "engine": "piper-onnx",
                    "language": "en",
                    "voice": chosen_voice,
                    "synthesis_ms": int(round((time.perf_counter() - t0) * 1000)),
                }
            except SpeechServiceError:
                raise
            except Exception as exc:
                logger.warning("Piper-ONNX English synthesis failed (%s); falling back to Windows SAPI", exc)
                sapi_fallback = next((v["name"] for v in voices if v["culture"].lower().startswith("en")), None)
                if not sapi_fallback:
                    raise SpeechServiceError("tts_failed", f"Neural English voice failed: {exc}", 503) from exc
                chosen_voice = sapi_fallback

        # 3. Optional Offline Kokoro-82M voice (only if explicitly selected)
        if kokoro_dir is not None and chosen_voice in KOKORO_VOICE_BY_NAME:
            try:
                wav_bytes = self._synthesize_kokoro_english(
                    cleaned,
                    kokoro_dir=kokoro_dir,
                    voice_name=chosen_voice,
                    cancel_event=cancel_ev,
                )
                return {
                    "wav_bytes": wav_bytes,
                    "media_type": "audio/wav",
                    "engine": "kokoro-onnx",
                    "language": "en",
                    "voice": chosen_voice,
                    "synthesis_ms": int(round((time.perf_counter() - t0) * 1000)),
                }
            except SpeechServiceError:
                raise
            except Exception as exc:
                logger.warning("Kokoro-ONNX English synthesis failed (%s); falling back to Windows SAPI", exc)
                sapi_fallback = next((v["name"] for v in voices if v["culture"].lower().startswith("en")), None)
                if not sapi_fallback:
                    raise SpeechServiceError("tts_failed", f"Neural English voice failed: {exc}", 503) from exc
                chosen_voice = sapi_fallback

        if not chosen_voice:
            raise SpeechServiceError("tts_voice_unavailable", "No compatible local English voice is installed.", 503)

        with self._sapi_lock:
            if cancel_ev.is_set():
                raise SpeechServiceError("cancelled", "Read-aloud cancelled.", 499)
            data = self._sapi_rpc_locked(
                {"op": "speak", "text": cleaned, "voice": chosen_voice},
                timeout_sec=timeout_sec,
            )

        wav_b64 = data.get("wav_b64", "")
        try:
            wav_bytes = base64.b64decode(wav_b64)
        except Exception as exc:
            raise SpeechServiceError("tts_failed", "Failed to decode synthesized audio.", 502) from exc

        if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF":
            raise SpeechServiceError("tts_failed", "Local voice returned empty audio.", 502)

        return {
            "wav_bytes": wav_bytes,
            "media_type": "audio/wav",
            "engine": "windows-sapi",
            "language": "en",
            "voice": chosen_voice,
            "synthesis_ms": int(round((time.perf_counter() - t0) * 1000)),
        }

    def warmup(
        self,
        *,
        language: str = "auto",
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Pre-warm local Piper-ONNX / Windows SAPI and/or Meta MMS-TTS when entering Voice Mode."""
        if not settings.speech_enabled:
            return {"english_warmed": False, "urdu_warmed": False, "reason": "speech_disabled"}

        cancel_ev = cancel_event or threading.Event()
        english_warmed = False
        urdu_warmed = False

        if language in ("auto", "en"):
            piper_model = self.find_piper_en_model()
            if piper_model is not None and not cancel_ev.is_set():
                try:
                    from piper import PiperVoice

                    with self._piper_lock:
                        if not cancel_ev.is_set():
                            if self._piper_model is None:
                                self._piper_model = PiperVoice.load(str(piper_model))
                            self._piper_last_used = time.monotonic()
                            self._schedule_piper_idle_locked()
                            english_warmed = True
                except Exception as exc:
                    logger.warning("Piper-ONNX English warmup skipped: %s", exc)

            if not english_warmed and os.name == "nt":
                voices = self.list_windows_voices()
                if any(v["culture"].lower().startswith("en") for v in voices):
                    try:
                        with self._sapi_lock:
                            if not cancel_ev.is_set():
                                self._ensure_sapi_started_locked()
                                english_warmed = True
                    except Exception as exc:
                        logger.warning("SAPI TTS warmup skipped: %s", exc)

        if language in ("auto", "ur") and not cancel_ev.is_set():
            piper_ur_models = self.find_piper_ur_models()
            if piper_ur_models:
                prefs = load_speech_prefs()
                saved_ur = prefs.get("tts_voice_ur")
                target_ur = (
                    str(saved_ur)
                    if isinstance(saved_ur, str) and saved_ur in piper_ur_models
                    else (DEFAULT_PIPER_URDU_VOICE if DEFAULT_PIPER_URDU_VOICE in piper_ur_models else next(iter(piper_ur_models)))
                )
                try:
                    from piper import PiperVoice

                    with self._piper_ur_lock:
                        if not cancel_ev.is_set():
                            if self._piper_ur_model is None or self._piper_ur_voice_name != target_ur:
                                self._piper_ur_model = PiperVoice.load(str(piper_ur_models[target_ur]))
                                self._piper_ur_voice_name = target_ur
                            self._piper_ur_last_used = time.monotonic()
                            self._schedule_piper_ur_idle_locked()
                            urdu_warmed = True
                except Exception as exc:
                    logger.warning("Piper-ONNX Urdu warmup skipped: %s", exc)

            if not urdu_warmed:
                mms_dir = self.find_mms_urdu_dir()
                if mms_dir is not None:
                    try:
                        from transformers import AutoTokenizer, VitsModel

                        with self._mms_lock:
                            if not cancel_ev.is_set():
                                if self._mms_model is None or self._mms_tokenizer is None:
                                    self._mms_tokenizer = AutoTokenizer.from_pretrained(str(mms_dir), local_files_only=True)
                                    model = VitsModel.from_pretrained(str(mms_dir), local_files_only=True)
                                    model.to("cpu")
                                    model.eval()
                                    self._mms_model = model
                                    self._mms_vocab = set(self._mms_tokenizer.get_vocab().keys())
                                self._mms_last_used = time.monotonic()
                                self._schedule_mms_idle_locked()
                                urdu_warmed = True
                    except Exception as exc:
                        logger.warning("MMS-TTS Roman Urdu warmup skipped: %s", exc)

        return {
            "english_warmed": english_warmed,
            "urdu_warmed": urdu_warmed,
            "reason": None,
        }

    def shutdown(self) -> None:
        with self._piper_lock:
            self._unload_piper_locked()
        with self._piper_ur_lock:
            self._unload_piper_ur_locked()
        with self._kokoro_lock:
            self._unload_kokoro_locked()
        with self._sapi_lock:
            self._stop_sapi_locked()
        with self._mms_lock:
            self._unload_mms_locked()


tts_service = LocalTTSService()

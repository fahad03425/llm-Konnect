"""Focused regression suite for offline speech (STT/TTS), safety gates, and Urdu-script offline routing."""
from __future__ import annotations

import array
import io
import math
import tempfile
import threading
import time
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.analytics.offline_query_intent import plan_and_answer_offline
from app.core.config import settings
from app.core.llm import llm as global_llm
from app.core.online_llm import OnlineLLMManager
from app.language.roman_urdu import normalize_roman_urdu_intent
from app.main import app
from app.rag.router import RouteType, classify_route
from app.speech.audio import AudioValidationError, validate_and_normalize_wav
from app.speech.stt import SpeechServiceError, WhisperSTTService
from app.speech.text_clean import clean_text_for_speech, detect_speech_language, segment_text_for_tts
from app.speech.tts import LocalTTSService


def _make_pcm_wav(
    *,
    duration_sec: float = 1.0,
    sample_rate: int = 16000,
    channels: int = 1,
    amplitude: float = 0.25,
    freq_hz: float = 440.0,
) -> bytes:
    n_frames = int(round(duration_sec * sample_rate))
    samples = array.array("h")
    for i in range(n_frames):
        val = int(round(amplitude * 32767.0 * math.sin(2.0 * math.pi * freq_hz * (i / sample_rate))))
        for _ in range(channels):
            samples.append(val)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. Audio validation, normalization & silence gate
# ---------------------------------------------------------------------------
def test_audio_validation_rejects_empty_invalid_silent_short_and_oversized():
    with pytest.raises(AudioValidationError) as exc_empty:
        validate_and_normalize_wav(b"", max_upload_bytes=1024 * 1024, max_duration_sec=20.0)
    assert exc_empty.value.code == "empty_audio"

    with pytest.raises(AudioValidationError) as exc_hdr:
        validate_and_normalize_wav(b"not-a-wav-file" * 10, max_upload_bytes=1024 * 1024, max_duration_sec=20.0)
    assert exc_hdr.value.code == "invalid_audio_format"

    silent_wav = _make_pcm_wav(duration_sec=1.2, amplitude=0.0)
    with pytest.raises(AudioValidationError) as exc_silent:
        validate_and_normalize_wav(silent_wav, max_upload_bytes=1024 * 1024, max_duration_sec=20.0)
    assert exc_silent.value.code == "silent_audio"
    assert exc_silent.value.status_code == 422

    short_wav = _make_pcm_wav(duration_sec=0.1, amplitude=0.3)
    with pytest.raises(AudioValidationError) as exc_short:
        validate_and_normalize_wav(short_wav, max_upload_bytes=1024 * 1024, max_duration_sec=20.0)
    assert exc_short.value.code == "audio_too_short"

    long_wav = _make_pcm_wav(duration_sec=22.0, amplitude=0.2)
    with pytest.raises(AudioValidationError) as exc_long:
        validate_and_normalize_wav(long_wav, max_upload_bytes=2 * 1024 * 1024, max_duration_sec=20.0)
    assert exc_long.value.code == "audio_too_long"
    assert exc_long.value.status_code == 413

    with pytest.raises(AudioValidationError) as exc_big:
        validate_and_normalize_wav(_make_pcm_wav(duration_sec=2.0), max_upload_bytes=1024, max_duration_sec=20.0)
    assert exc_big.value.code == "audio_too_large"
    assert exc_big.value.status_code == 413


def test_audio_validation_normalizes_stereo_48khz_to_16khz_mono_pcm():
    stereo_48k = _make_pcm_wav(duration_sec=0.8, sample_rate=48000, channels=2, amplitude=0.3)
    validated = validate_and_normalize_wav(stereo_48k, max_upload_bytes=1024 * 1024, max_duration_sec=20.0)
    assert validated.sample_rate == 16000
    assert validated.channels == 1
    assert 0.75 <= validated.duration_sec <= 0.85

    with wave.open(io.BytesIO(validated.wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 16000


# ---------------------------------------------------------------------------
# 2. Missing assets, single-flight concurrency, cancellation & temp cleanup
# ---------------------------------------------------------------------------
def test_missing_runtime_and_model_surface_actionable_capabilities(tmp_path):
    svc = WhisperSTTService()
    with (
        patch.object(settings, "speech_dir", str(tmp_path)),
        patch.object(settings, "speech_whisper_cli_path", None),
        patch.object(settings, "speech_whisper_server_path", None),
        patch.object(settings, "speech_models_dir", None),
        patch.object(settings, "storage_dir", str(tmp_path)),
    ):
        caps = svc.get_capabilities()
        assert caps["ready"] is False
        assert caps["runtime_found"] is False
        assert "setup_speech.ps1" in (caps["action"] or "")

        wav = _make_pcm_wav(duration_sec=0.8, amplitude=0.3)
        with pytest.raises(SpeechServiceError) as exc:
            svc.transcribe(wav)
        assert exc.value.status_code == 503
        assert exc.value.code in {"missing_model", "missing_runtime"}


def test_silent_audio_skips_whisper_invocation(tmp_path):
    svc = WhisperSTTService()
    fake_cli = tmp_path / "whisper-cli.exe"
    fake_cli.write_bytes(b"exe")
    fake_model = tmp_path / "ggml-base-q5_1.bin"
    fake_model.write_bytes(b"0" * 1_100_000)

    silent_wav = _make_pcm_wav(duration_sec=1.0, amplitude=0.0)
    with (
        patch.object(settings, "speech_whisper_cli_path", str(fake_cli)),
        patch.object(settings, "speech_whisper_server_path", None),
        patch.object(settings, "speech_models_dir", str(tmp_path)),
        patch.object(settings, "storage_dir", str(tmp_path)),
        patch("app.speech.stt.subprocess.Popen", side_effect=AssertionError("whisper must not run on silent audio")),
    ):
        with pytest.raises(SpeechServiceError) as exc:
            svc.transcribe(silent_wav, force_engine="cli")
        assert exc.value.code == "silent_audio"


def test_stt_single_flight_and_cancellation_cleans_up_temp_files(tmp_path):
    svc = WhisperSTTService()
    fake_cli = tmp_path / "whisper-cli.exe"
    fake_cli.write_bytes(b"exe")
    fake_model = tmp_path / "ggml-base-q5_1.bin"
    fake_model.write_bytes(b"0" * 1_100_000)

    wav = _make_pcm_wav(duration_sec=1.0, amplitude=0.3)
    started = threading.Event()
    terminated = threading.Event()
    created_tmp_paths: list[Path] = []

    class FakeProc:
        returncode = 0

        def poll(self):
            return None if not terminated.is_set() else -15

        def terminate(self):
            terminated.set()

        def kill(self):
            terminated.set()

        def wait(self, timeout=None):
            terminated.wait(timeout=timeout)
            return -15

        def communicate(self, timeout=None):
            return b"", b""

    def fake_popen(cmd, **kwargs):
        # Verify --no-gpu, transcription mode (never --translate), and argument array
        assert isinstance(cmd, list)
        assert "--no-gpu" in cmd
        assert "--translate" not in cmd
        assert "-tr" not in cmd
        f_idx = cmd.index("-f")
        created_tmp_paths.append(Path(cmd[f_idx + 1]))
        started.set()
        return FakeProc()

    cancel_ev = threading.Event()
    errors: list[SpeechServiceError] = []

    def worker():
        try:
            svc.transcribe(wav, language="ur", force_engine="cli", cancel_event=cancel_ev)
        except SpeechServiceError as e:
            errors.append(e)

    with (
        patch.object(settings, "speech_whisper_cli_path", str(fake_cli)),
        patch.object(settings, "speech_whisper_server_path", None),
        patch.object(settings, "speech_models_dir", str(tmp_path)),
        patch.object(settings, "storage_dir", str(tmp_path)),
        patch("app.speech.stt.subprocess.Popen", side_effect=fake_popen),
    ):
        t = threading.Thread(target=worker)
        t.start()
        assert started.wait(timeout=3.0)

        # Overlapping request must be rejected immediately with 409 stt_busy
        with pytest.raises(SpeechServiceError) as busy_exc:
            svc.transcribe(wav, force_engine="cli")
        assert busy_exc.value.code == "stt_busy"
        assert busy_exc.value.status_code == 409

        # Cancel in-flight request
        cancel_ev.set()
        t.join(timeout=3.0)

    assert len(errors) == 1
    assert errors[0].code == "cancelled"
    assert terminated.is_set()
    assert created_tmp_paths and not created_tmp_paths[0].exists()


# ---------------------------------------------------------------------------
# 3. TTS text cleaning, segmentation, length caps & missing voice errors
# ---------------------------------------------------------------------------
def test_tts_text_cleaning_preserves_figures_units_dates_and_caveats():
    md = (
        "### Expiry Summary\n"
        "- **Panadol 500mg** (`B-204`): **25 packs**, expires `2026-12-31`, value **PKR 12,500.50**.\n"
        "- See [Supplier Invoice](https://example.com/secret/inv?id=42) or https://internal.local/doc.\n"
        "| Product | Batch | Qty |\n"
        "| --- | --- | --- |\n"
        "| Augmentin 625mg | SKU-9910 | 14 |\n"
        "> Note: Returns are not net-adjusted."
    )
    cleaned = clean_text_for_speech(md)
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "https://" not in cleaned
    assert "Panadol 500mg" in cleaned
    assert "B-204" in cleaned
    assert "2026-12-31" in cleaned
    assert "PKR 12,500.50" in cleaned
    assert "Supplier Invoice" in cleaned
    assert "SKU-9910" in cleaned
    assert "Returns are not net-adjusted." in cleaned

    long_text = " ".join([f"Invoice {i} total was PKR {i * 100}.50 on 2026-03-15." for i in range(1, 25)])
    segments = segment_text_for_tts(long_text, first_chunk_max=200, chunk_max=450)
    assert len(segments) >= 2
    assert len(segments[0]) <= 200
    assert all(len(s) <= 450 for s in segments[1:])


def test_tts_detects_urdu_enforces_limits_and_handles_missing_voices(tmp_path):
    assert detect_speech_language("Total sales were PKR 50,000.") == "en"
    assert detect_speech_language("پچھلے ہفتے کل فروخت 50,000 روپے تھی۔") == "ur"

    tts = LocalTTSService()
    with patch.object(settings, "speech_tts_max_chars", 50):
        with pytest.raises(SpeechServiceError) as exc_len:
            tts.synthesize("A" * 80, language="en")
        assert exc_len.value.code == "text_too_long"
        assert exc_len.value.status_code == 413

    with patch("app.speech.tts._is_online_tts_allowed", return_value=False), \
         patch.object(tts, "find_piper_en_model", return_value=None), \
         patch.object(tts, "find_kokoro_en_dir", return_value=None), \
         patch.object(tts, "list_windows_voices", return_value=[]):
        with pytest.raises(SpeechServiceError) as exc_no_en:
            tts.synthesize("Hello pharmacy", language="en")
        assert exc_no_en.value.code == "tts_voice_unavailable"
        assert exc_no_en.value.status_code == 503

    with patch("app.speech.tts._is_online_tts_allowed", return_value=False), \
         patch.object(tts, "find_piper_ur_models", return_value={}), \
         patch.object(tts, "find_mms_urdu_dir", return_value=None), \
         patch.object(tts, "find_espeak_binary", return_value=None):
        with pytest.raises(SpeechServiceError) as exc_no_ur:
            tts.synthesize("پچھلے ہفتے کل فروخت کتنی تھی؟", language="auto")
        assert exc_no_ur.value.code == "tts_urdu_unavailable"
        assert exc_no_ur.value.status_code == 503


# ---------------------------------------------------------------------------
# 4. API endpoints & independence from online/offline chat mode
# ---------------------------------------------------------------------------
def test_speech_api_endpoints_and_chat_mode_independence(tmp_path):
    client = TestClient(app)

    # Capabilities endpoint works cleanly without loading STT/TTS models
    resp = client.get("/api/speech/capabilities?probe_voices=false")
    assert resp.status_code == 200
    data = resp.json()
    assert data["offline"] is True
    assert "stt" in data and "tts" in data

    # Silent WAV upload rejected with 422 via HTTP API
    silent_wav = _make_pcm_wav(duration_sec=1.0, amplitude=0.0)
    with patch("app.api.speech.stt_service.find_whisper_cli", return_value=tmp_path / "cli.exe"), \
         patch("app.api.speech.stt_service.resolve_model_path", return_value=tmp_path / "m.bin"):
        res_silent = client.post(
            "/api/speech/transcribe",
            files={"file": ("clip.wav", silent_wav, "audio/wav")},
            data={"language": "auto"},
        )
    assert res_silent.status_code == 422
    assert res_silent.json()["detail"]["code"] == "silent_audio"

    # Oversized upload rejected server-side with 413
    with patch.object(settings, "speech_stt_max_upload_bytes", 1024):
        res_big = client.post(
            "/api/speech/transcribe",
            files={"file": ("clip.wav", _make_pcm_wav(duration_sec=1.0), "audio/wav")},
        )
    assert res_big.status_code == 413
    assert res_big.json()["detail"]["code"] == "audio_too_large"

    # Switching app chat mode to 'online' leaves speech 100% local & unaffected
    orig_online = global_llm._online
    try:
        with patch.object(settings, "storage_dir", str(tmp_path)):
            global_llm._online = OnlineLLMManager()
            global_llm._online.set_mode("online", privacy_acknowledged=True)
            caps_online = client.get("/api/speech/capabilities?probe_voices=false")
            assert caps_online.status_code == 200
            assert caps_online.json()["offline"] is True
    finally:
        global_llm._online = orig_online


# ---------------------------------------------------------------------------
# 5. Urdu-script offline routing & identifier preservation fixtures
# ---------------------------------------------------------------------------
def test_urdu_script_offline_routes_and_entity_preservation():
    df = pd.DataFrame([
        {"product": "Panadol 500mg", "batch_number": "B-204", "quantity": 25, "amount": 1250.0, "date": "2026-03-10", "supplier": "GSK"},
        {"product": "Augmentin 625mg", "batch_number": "B-309", "quantity": 5, "amount": 4500.0, "date": "2026-03-11", "supplier": "GSK"},
        {"product": "Brufen 400mg", "batch_number": "B-112", "quantity": 40, "amount": 2000.0, "date": "2026-03-12", "supplier": "Abbott"},
    ])

    # Route classification without failing into generic RAG
    assert classify_route("کل فروخت کتنی ہے؟") == RouteType.ANALYTICS
    assert classify_route("اگلے 30 دنوں میں کون سی دوائیاں ایکسپائر ہو رہی ہیں؟") == RouteType.ANALYTICS
    assert classify_route("کس دوا کا اسٹاک کم ہے؟") == RouteType.ANALYTICS
    assert classify_route("السلام علیکم") == RouteType.CHITCHAT

    # Offline schema planner now resolves Urdu-script total sales & total quantity accurately
    sales_plan = plan_and_answer_offline("کل فروخت کتنی ہے؟", df)
    assert sales_plan is not None
    assert "7,750" in sales_plan["answer"]

    qty_plan = plan_and_answer_offline("کتنی تعداد فروخت ہوئی؟", df)
    assert qty_plan is not None
    assert "70" in qty_plan["answer"]

    # Product names, batch codes, SKUs, and dates survive Urdu normalization untouched
    preserved = normalize_roman_urdu_intent("Panadol 500mg batch B-204 اور SKU-9910 کی قیمت 2026-03-15")
    assert "Panadol 500mg" in preserved
    assert "B-204" in preserved
    assert "SKU-9910" in preserved
    assert "2026-03-15" in preserved


# ---------------------------------------------------------------------------
# 6. General Urdu / Devanagari -> Roman Urdu phonemization (no hardcoded lexicon)
# ---------------------------------------------------------------------------
def test_urdu_and_devanagari_transliterate_to_roman_urdu_preserving_identifiers():
    from app.speech.transliterate import transliterate_to_roman_urdu

    # Everyday unseen Urdu sentence (from live mic test!)
    r_voice = transliterate_to_roman_urdu("تمہیں میری آواز آ رہی ہے")
    assert "tumhein" in r_voice and "meri" in r_voice and "aawaz" in r_voice and "rahi" in r_voice

    # Pharmacy & retail Urdu queries
    r_sales = transliterate_to_roman_urdu("پچھلے ہفتے کل فروخت کتنی تھی؟")
    assert "kul" in r_sales and "farokht" in r_sales and "kitni" in r_sales and r_sales.endswith("?")

    r_low = transliterate_to_roman_urdu("کس دوا کا اسٹاک کم ہے؟")
    assert "kis" in r_low and "dawa" in r_low and "stock" in r_low and "kam" in r_low

    # Preserves Latin medicine names, batch codes, SKUs, dates, and quantities verbatim
    mixed = transliterate_to_roman_urdu("Panadol 500mg batch B-204 اور SKU-9910 کی 25 پیک 2026-12-31 تک")
    assert "Panadol 500mg" in mixed
    assert "B-204" in mixed
    assert "SKU-9910" in mixed
    assert "25" in mixed
    assert "pack" in mixed
    assert "2026-12-31" in mixed

    # Devanagari fallback (when Whisper auto mode outputs Hindi script for spoken Urdu)
    deva = transliterate_to_roman_urdu("तुम्हें मेरी आवाज़ आ रही है")
    assert "tumhein" in deva and "meri" in deva and "aawaz" in deva

    # Pure English stays completely untouched
    eng = "Check Panadol 500mg batch B-204 before 2026-12-31."
    assert transliterate_to_roman_urdu(eng) == eng

    # Business/e-commerce English loanwords written in Urdu script stay clean English
    biz = transliterate_to_roman_urdu("میں اپنے بزنس کو کس کیٹیگری میں گرو کر سکتا ہوں؟")
    assert "business" in biz and "category" in biz and "grow" in biz
    assert "." not in biz.rstrip("?")


def test_small_model_catalog_and_online_router_advice_guidance():
    from app.speech.models import STT_MODEL_CATALOG
    import inspect
    from app.core.online_router import route_and_answer_online

    assert "small-q5_1" in STT_MODEL_CATALOG
    assert STT_MODEL_CATALOG["small-q5_1"]["filename"] == "ggml-small-q5_1.bin"
    src = inspect.getsource(route_and_answer_online)
    assert "business advice, growth ideas, suggestions, or recommendations" in src
    assert "needs_insight" in src


def test_stt_urdu_script_online_vs_roman_urdu_offline():
    from app.speech.stt import _format_transcript_for_mode
    from app.core.online_router import _ensure_roman_urdu_output
    from app.speech.transliterate import contains_urdu_or_devanagari

    urdu_sample = "کیا تمہیں میری آواز آ رہی ہے؟"

    # Both offline and online voice input convert Urdu script strictly to Roman Urdu
    stt_out = _format_transcript_for_mode(urdu_sample)
    assert not contains_urdu_or_devanagari(stt_out)
    assert "tumhein" in stt_out and "aawaz" in stt_out

    # Online router output guard also converts any accidental Urdu script to Roman Urdu
    routed_out = _ensure_roman_urdu_output("جی ہاں، میں آپ کی آواز کو سمجھ رہا ہوں۔")
    assert not contains_urdu_or_devanagari(routed_out)
    assert "aawaz" in routed_out and "samajh" in routed_out

    # Verify 'j'/'jh' bug is fixed: مجھے -> mujhe (not muyhe), سمجھ -> samajh (not samayh), میڈیسن -> medicine
    from app.speech.transliterate import transliterate_to_roman_urdu
    fixed_sentence = transliterate_to_roman_urdu("مجھے ایک سپیسیفک میڈیسن کا نام بتاؤ جو سب سے زیادہ بک رہی ہے")
    assert "mujhe" in fixed_sentence and "muyhe" not in fixed_sentence
    assert "specific" in fixed_sentence and "medicine" in fixed_sentence
    assert "jo" in fixed_sentence and "zyada" in fixed_sentence

    # Roman Urdu language detection routes to Urdu TTS (not English David voice)
    assert detect_speech_language("Ji haan, sab se zyada bikne wali medicine Panadol hai.") == "ur"
    assert detect_speech_language("Total sales were PKR 50,000 across 120 invoices.") == "en"


def test_speech_warmup_endpoint_and_voice_mode_chat_request(tmp_path):
    from app.rag.models import ChatRequest

    # ChatRequest defaults voice_mode=False and accepts voice_mode=True
    req_default = ChatRequest(question="Total sales?", session_id="s1")
    assert req_default.voice_mode is False
    req_voice = ChatRequest(question="Total sales?", session_id="s1", voice_mode=True)
    assert req_voice.voice_mode is True

    # Warmup endpoint degrades cleanly in offline mode when local assets are absent (no 500s)
    client = TestClient(app)
    with (
        patch.object(global_llm, "is_online_mode", return_value=False),
        patch.object(settings, "speech_dir", str(tmp_path)),
        patch.object(settings, "speech_whisper_cli_path", None),
        patch.object(settings, "speech_whisper_server_path", None),
        patch.object(settings, "speech_models_dir", None),
        patch("app.api.speech.tts_service.list_windows_voices", return_value=[]),
        patch("app.api.speech.tts_service.find_mms_urdu_dir", return_value=None),
    ):
        resp = client.post("/api/speech/warmup", json={"language": "auto"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["stt"]["warmed"] is False
        assert body["tts"]["english_warmed"] is False
        assert body["tts"]["urdu_warmed"] is False

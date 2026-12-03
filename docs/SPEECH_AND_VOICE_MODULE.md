# Speech Input, Neural Read-Aloud & Hands-Free Voice Mode

> **Scope**: Complete technical reference for LLM-Konnect's voice input (STT), dual-mode neural read-aloud (TTS for English, Urdu script, and Roman Urdu), and hands-free Voice Mode dock across `backend/app/speech/`, `backend/app/api/speech.py`, and `desktop/src/`.
> For asset provisioning, SHA-256 checksums, and air-gapped installation, see [OFFLINE_SPEECH_SETUP.md](OFFLINE_SPEECH_SETUP.md).

---

## 1. Design Principles & Offline/Online Behavior

1. **Optional & Graceful Degradation**: Speech assets are optional. If no STT or TTS assets are installed, typed chat, analytics, and reports remain 100% functional.
2. **Strict Offline Isolation**:
   - **Speech-to-Text (STT)** is **always 100% local on CPU** (`whisper.cpp` with `--no-gpu`), in both Offline and Online AI Modes. No user microphone audio ever leaves the machine.
   - **Text-to-Speech (TTS)** follows the active AI Mode:
     - **Offline Mode (`llm.is_online_mode() == False`)**: 100% local on-device neural synthesis — **zero network egress**.
     - **Online Mode (`llm.is_online_mode() == True`)**: Automatically upgrades to natural conversational neural voices via Microsoft Edge TTS (`edge-tts`), with automatic fallback to local offline neural engines if the network is unavailable.
3. **Bilingual Coverage (English + Pakistani Urdu / Roman Urdu)**:
   - Automatic language detection (`detect_speech_language()`) handles English, Urdu Nastaliq script, and Latin-script Roman Urdu (e.g., `"Antidiabetic medicines sab se zyada bik rahi hain, kul farokht PKR 142,565 rahi"`).

---

## 2. File Map

### Backend (`backend/app/speech/` & `backend/app/api/speech.py`)

| File | Responsibility |
|---|---|
| `app/api/speech.py` | FastAPI loopback router (`/api/speech`): `GET /capabilities`, `POST /config`, `POST /transcribe`, `POST /synthesize`, `POST /warmup`, disconnect-aware cancellable execution (`_run_cancellable`), and clean shutdown (`shutdown_speech_services`) |
| `app/speech/models.py` | Pydantic request/response schemas (`SpeechConfigRequest`, `SynthesizeRequest`, `SpeechWarmupRequest`, `TranscribeResponse`), preference persistence (`load_speech_prefs`, `save_speech_prefs` → `backend/data/storage/speech_settings.json` including `tts_voice` and `tts_voice_ur`) |
| `app/speech/stt.py` | `LocalSTTService` singleton (`stt_service`): CPU-only `whisper.cpp` (`whisper-server.exe` / `whisper-cli.exe`), idle auto-unload (`180s`), bounded upload/duration checks, silence rejection (`silent_audio` HTTP `422`), Urdu/English transcription (never translation) |
| `app/speech/tts.py` | `LocalTTSService` singleton (`tts_service`): dual-mode English & Urdu/Roman Urdu synthesis engine, voice discovery, Roman Urdu → Urdu script conversion (`_roman_urdu_to_urdu_script_for_tts`), and multi-tier fallback chain |
| `app/speech/audio.py` | WAV validation, 16 kHz mono PCM checks, RMS silence detection |
| `app/speech/text_clean.py` | Language detection (`detect_speech_language`), markdown/citation/table stripping (`prepare_text_for_tts`), and sentence-aware chunking (`segment_text_for_tts`) |
| `app/speech/transliterate.py` | Urdu script ↔ Roman Urdu transliteration helpers for offline MMS-TTS (`mms-tts-urd-latin`) |

### Frontend (`desktop/src/`)

| File | Responsibility |
|---|---|
| `context/SpeechContext.tsx` | Global speech state, capability fetching (`/api/speech/capabilities`), auto-refresh on `models:updated` (when switching Offline ↔ Online AI Mode), audio playback queue, `updateSpeechConfig({ tts_voice, tts_voice_ur, ... })`, and Voice Mode orchestration |
| `components/chat/VoiceControls.tsx` | Inline microphone button (hold/click to record) and per-message Read-Aloud play/stop controls |
| `components/chat/VoiceModeDock.tsx` | Hands-free conversational Voice Mode dock (`Tap to Speak` / Spacebar, `EN` / `UR` toggle, live listening/thinking/speaking states, auto-readout) |
| `components/settings/SpeechSettings.tsx` | **Settings → Voice & Read-Aloud**: Whisper STT model & language selector, **English Voice** dropdown, and **Urdu / Roman Urdu Voice** dropdown |
| `utils/audioCapture.ts` | Browser `AudioContext` 16 kHz mono PCM WAV recorder with duration cap |
| `utils/speechText.ts` | Client-side text sanitization & sentence segmentation for low-latency incremental playback |

---

## 3. Dual-Mode TTS Engine Priority & Fallback Chains

### English (`language="en"`)

| Priority | Mode | Engine | Default / Voices | Output Format | Typical Latency |
|---|---|---|---|---|---|
| 1 | **Online Mode** | `edge-tts` (Microsoft Neural) | `en-US-AvaMultilingualNeural` (default), `en-US-AndrewMultilingualNeural`, `en-GB-SoniaNeural` | `audio/mpeg` (MP3) | ~0.8–1.5s |
| 2 | **Offline Mode** (or Online fallback) | `piper-tts` (ONNX local neural) | `en_US-lessac-medium.onnx` (60.3 MB, `data/speech/tts-piper-en/`) | `audio/wav` (PCM) | ~2.0–2.5s |
| 3 | **Offline optional** | `kokoro-onnx` (ONNX local neural) | `kokoro-v1.0.int8.onnx` (`data/speech/tts-kokoro-en/`) | `audio/wav` (PCM) | ~9s (CPU) |
| 4 | **Offline fallback** | Windows SAPI5 (`System.Speech`) | Installed Windows desktop voices (`David`, `Zira`, etc.) | `audio/wav` (PCM) | ~0.5s |

### Urdu & Roman Urdu (`language="ur"` or auto-detected Roman Urdu / Urdu script)

| Priority | Mode | Engine | Default / Voices | Output Format | Notes |
|---|---|---|---|---|---|
| 1 | **Online Mode** | `edge-tts` (Microsoft Pakistani Urdu Neural) | `ur-PK-UzmaNeural` (default, female), `ur-PK-AsadNeural` (male) | `audio/mpeg` (MP3) | Converts Roman Urdu → fluent Urdu Nastaliq via fast `llm.chat()` (with deterministic dictionary fallback `_ROMAN_TO_URDU_FALLBACK`), preserving English medicine/brand names & numbers; expands `PKR`/`Rs.` → `روپے`, `%` → `فیصد`, `mg` → `ملی گرام`, `ml` → `ملی لیٹر`, `&` → `اور`; strips `*Source: tbl_...*` |
| 2 | **Offline Mode** (or Online fallback) | Meta MMS-TTS (`mms-tts-urd-latin`) | Local HuggingFace VITS model (`data/speech/tts-mms-urd-latin/`) | `audio/wav` (PCM) | Native Latin-script Roman Urdu neural synthesis (100% offline); strips `*Source: tbl_...*` |
| 3 | **Offline fallback** | `eSpeak NG` | External `espeak-ng.exe` (`data/speech/espeak-ng/`) | `audio/wav` (PCM) | Lightweight phonetic fallback |

---

## 4. REST API Endpoints (`/api/speech`)

| Method & Path | Purpose | Key Payload / Response Fields |
|---|---|---|
| `GET /api/speech/capabilities?probe_voices=true` | Inspect STT & TTS readiness without loading heavy models | Returns `{offline, stt: {available, models, selected_model, ...}, tts: {available, voices, selected_voice, urdu_voices, selected_urdu_voice, online_tts_active, ...}}` |
| `POST /api/speech/config` | Persist STT/TTS preferences to `speech_settings.json` | Body: `{stt_model?, stt_language?, stt_threads?, tts_voice?, tts_voice_ur?}` |
| `POST /api/speech/transcribe` | Transcribe a bounded 16 kHz mono PCM WAV recording locally | Multipart `file` or raw WAV body; optional `language` (`auto`/`en`/`ur`), `model`; returns `{text, language, duration_ms, transcribe_ms, model}`; returns `422` (`silent_audio`) or `413` (`audio_too_large`) |
| `POST /api/speech/synthesize` | Synthesize text segment to audio bytes | Body: `{text, language: "auto"|"en"|"ur", voice?}`; returns `audio/mpeg` or `audio/wav` with headers `X-Speech-Engine`, `X-Speech-Language`, `X-Speech-Synthesis-Ms`, `Cache-Control: no-store` |
| `POST /api/speech/warmup` | Pre-warm STT/TTS workers when entering Voice Mode | Body: `{language?: "auto"|"en"|"ur"}` |

---

## 5. Verification & Tests

Run the speech test suite:
```powershell
cd llm-Konnect/backend
.\venv\Scripts\python.exe -m pytest tests/test_speech.py -q
```
Covers audio WAV/silence validation, upload size caps (`413`), text cleaning & segmentation, English/Urdu language detection, unavailable voice error handling (`503`), API endpoints, and chat mode independence (`13/13` tests).

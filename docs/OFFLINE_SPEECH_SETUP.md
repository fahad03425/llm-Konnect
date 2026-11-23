# Voice Input & Neural Read-Aloud Setup Guide (Offline & Online)

LLM-Konnect supports optional, 100% offline **voice input** (CPU-only `whisper.cpp`) and **dual-mode neural read-aloud** (local offline neural voices via `piper-tts` for English and Meta MMS-TTS `mms-tts-urd-latin` for Roman Urdu / Urdu, plus automatic upgrade to Microsoft Edge Neural voices via `edge-tts` when Online AI Mode is active).

> For full architecture, API endpoints, and fallback chains, see [SPEECH_AND_VOICE_MODULE.md](SPEECH_AND_VOICE_MODULE.md).  
> Speech assets are optional at install time: if omitted, typed chat and all analytics remain fully usable.

---

## Pinned Versions, Assets & Checksums

| Component | Version / Model | Filename / Path | Size | SHA-256 / Source |
| :--- | :--- | :--- | ---: | :--- |
| **STT Engine**: `whisper.cpp` (CPU x64) | `v1.9.2` | `whisper-bin-x64.zip` | 7.8 MB | `49dcc16de826f20bd53d44f947a1ae49dfa81f86cad67a64d80820cb192d674a` ([GitHub](https://github.com/ggml-org/whisper.cpp/releases/download/v1.9.2/whisper-bin-x64.zip)) |
| **STT Model (Default, Multilingual)** | `ggml-base-q5_1` | `ggml-base-q5_1.bin` | 56.9 MB | `422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898` ([HuggingFace](https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin)) |
| **STT Model (Best Urdu Accuracy)** | `ggml-small-q5_1` | `ggml-small-q5_1.bin` | 181.3 MB | `ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb` ([HuggingFace](https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin)) |
| **STT Model (Low-Resource)** | `ggml-tiny-q5_1` | `ggml-tiny-q5_1.bin` | 30.7 MB | `818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7` ([HuggingFace](https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin)) |
| **Offline English Neural TTS (Default)** | `piper-tts` (`en_US-lessac-medium`) | `data/speech/tts-piper-en/en_US-lessac-medium.onnx` + `.onnx.json` | 60.3 MB | Fast local CPU neural English (~2.3s/sentence) via `piper-tts` + `onnxruntime` |
| **Offline English Neural TTS (Optional)** | `kokoro-onnx` (`v1.0 int8`) | `data/speech/tts-kokoro-en/kokoro-v1.0.int8.onnx` + `voices-v1.0.bin` | ~115 MB | Optional secondary local English neural voice |
| **Offline Urdu / Roman Urdu Neural TTS** | Meta MMS-TTS (`mms-tts-urd-latin`) | `data/speech/tts-mms-urd-latin/` | Local HF model | Native Latin-script Roman Urdu neural synthesis (100% offline via `transformers` + `torch`) |
| **Online Neural TTS (Automatic in Online Mode)** | `edge-tts` | `en-US-AvaMultilingualNeural`, `en-US-AndrewMultilingualNeural`, `en-GB-SoniaNeural`, `ur-PK-UzmaNeural`, `ur-PK-AsadNeural` | Cloud (0 MB local) | Active only when Online AI Mode is enabled; auto-falls back to local offline neural engines |
| **Offline Fallback (English)** | Windows SAPI5 | Installed Windows desktop voices (`Microsoft David` / `Zira`) | OS built-in | Local Windows `System.Speech` |
| **Offline Fallback (Urdu)** | `eSpeak NG` `1.52.0` | `espeak-ng.msi` | 12.2 MB | `7f673c709ea5dd579d3b5ebb98688cc575328a6ab7438d2bc405b88cedaeafb9` ([GitHub](https://github.com/espeak-ng/espeak-ng/releases/download/1.52.0/espeak-ng.msi)) |

> **Note:** Only install the STT model you plan to use (`ggml-base-q5_1.bin` by default, or `ggml-small-q5_1.bin` for best Urdu speech recognition). All Whisper models are configured in transcription mode (never translation) so spoken Urdu stays Urdu.

---

## Standard Install (Machine with Internet Access)

Run from the `llm-Konnect` directory:

```powershell
# Default: whisper.cpp v1.9.2 + multilingual Base Q5 (~57 MB)
.\scripts\setup_speech.ps1

# Low-resource alternative: whisper.cpp v1.9.2 + multilingual Tiny Q5 (~31 MB)
.\scripts\setup_speech.ps1 -Model tiny

# Optional: also provision eSpeak NG 1.52.0 locally for offline Urdu fallback
.\scripts\setup_speech.ps1 -Model base -IncludeEspeak
```

Python neural TTS packages installed in `backend/venv` (`backend/requirements.txt`):
- `edge-tts` (Online Mode natural conversational English & Pakistani Urdu voices)
- `piper-tts` + `onnxruntime` (Offline Mode fast neural English voice)
- `transformers` + `torch` + `scipy` (Offline Mode Meta MMS-TTS Roman Urdu voice)
- `kokoro-onnx` (Optional secondary local English neural voice)

---

## Air-Gapped / Offline Machine Install (Pre-Staged Files)

1. On a machine with internet access, download the files you need into a USB drive or staging folder (e.g. `D:\staged-speech`):
   - `whisper-bin-x64.zip` (or `whisper-bin-x64-v1.9.2.zip`)
   - `ggml-base-q5_1.bin` **or** `ggml-small-q5_1.bin` **or** `ggml-tiny-q5_1.bin`
   - *(Recommended for offline neural English)* `en_US-lessac-medium.onnx` + `en_US-lessac-medium.onnx.json` → place in `data\speech\tts-piper-en\`
   - *(Recommended for offline neural Roman Urdu)* `tts-mms-urd-latin\` folder → place in `data\speech\tts-mms-urd-latin\`
   - *(Optional fallback)* `espeak-ng.msi`
2. Transfer `D:\staged-speech` to the offline workstation.
3. Run the provisioning script pointing at the staging folder — it verifies every SHA-256 checksum and makes zero network requests:

```powershell
.\scripts\setup_speech.ps1 -OfflineDir D:\staged-speech -Model base
# Or with optional eSpeak NG fallback:
.\scripts\setup_speech.ps1 -OfflineDir D:\staged-speech -Model base -IncludeEspeak
```

4. Launch LLM-Konnect normally via `.\scripts\run_desktop.ps1` (or `run_desktop.bat`).

---

## Directory Layout & Custom Paths

By default assets live under `llm-Konnect\data\speech\`:
- `data\speech\bin\Release\whisper-server.exe` and `whisper-cli.exe` (plus `ggml*.dll`, `whisper.dll`)
- `data\speech\models\ggml-base-q5_1.bin` (and/or `ggml-small-q5_1.bin`, `ggml-tiny-q5_1.bin`)
- `data\speech\tts-piper-en\en_US-lessac-medium.onnx` + `en_US-lessac-medium.onnx.json` *(offline neural English)*
- `data\speech\tts-kokoro-en\kokoro-v1.0.int8.onnx` + `voices-v1.0.bin` *(optional offline neural English)*
- `data\speech\tts-mms-urd-latin\` *(offline neural Roman Urdu / Urdu)*
- `data\speech\espeak-ng\eSpeak NG\espeak-ng.exe` *(optional offline Urdu fallback)*

Persisted user voice & STT preferences live in `backend\data\storage\speech_settings.json` (`stt_model`, `stt_language`, `stt_threads`, `tts_voice`, `tts_voice_ur`).

All paths and resource caps can be overridden via environment variables (`KONNECT_` prefix):
- `KONNECT_SPEECH_ENABLED=true|false`
- `KONNECT_SPEECH_DIR=<path>`
- `KONNECT_SPEECH_WHISPER_CLI_PATH=<path>` / `KONNECT_SPEECH_WHISPER_SERVER_PATH=<path>`
- `KONNECT_SPEECH_MODELS_DIR=<path>`
- `KONNECT_SPEECH_DEFAULT_MODEL=base-q5_1|small-q5_1|tiny-q5_1`
- `KONNECT_SPEECH_STT_THREADS=4` (use `2` on slower or heavily loaded CPUs)
- `KONNECT_SPEECH_STT_MAX_DURATION_SEC=20`
- `KONNECT_SPEECH_STT_IDLE_UNLOAD_SEC=180`
- `KONNECT_SPEECH_ESPEAK_PATH=<path>`

---

## Redistribution & Licensing Notices

- **whisper.cpp (`v1.9.2`)**: MIT License (Georgi Gerganov & contributors). Executed as a separate CPU-only subprocess (`--no-gpu`).
- **OpenAI Whisper models (`ggml-*-q5_1.bin`)**: MIT License (OpenAI; GGML quantization by `ggerganov/whisper.cpp`).
- **Piper TTS (`en_US-lessac-medium`)**: MIT License (Rhasspy / Open Home Foundation).
- **Meta MMS-TTS (`mms-tts-urd-latin`)**: CC-BY-NC 4.0 (Meta AI).
- **Microsoft Edge Neural TTS (`edge-tts`)**: Used only in Online AI Mode; never contacted in Offline Mode.
- **Windows Local Voices (`System.Speech` / SAPI5)**: Provided by the host Windows operating system.
- **eSpeak NG (`1.52.0`, optional)**: GNU General Public License v3.0 (GPL-3.0). Invoked only as an optional, separately installed external executable — not statically linked into LLM-Konnect.

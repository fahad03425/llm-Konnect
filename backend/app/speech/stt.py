"""CPU-only whisper.cpp Speech-to-Text service with cancellation and lazy worker lifecycle.

Supports both:
1. Short-lived native `whisper-cli.exe` invocation (simplest process model).
2. Lazily-started persistent `whisper-server.exe` worker that keeps the selected
   multilingual model warm in CPU RAM and releases it after an idle period.

Key invariants:
- Completely idle at startup; nothing loads until the first transcription request.
- Always CPU-only (--no-gpu) to preserve GPU VRAM exclusively for Ollama.
- Transcription task only (never --translate), so spoken Urdu remains Urdu.
- One active STT job across the application; overlapping requests fail fast (HTTP 409).
- All binaries and models resolve from configured local paths; invocations use argument arrays.
- Audio and transcripts are never written to logs or chat history; any temporary WAV file
  uses a unique name and is removed on success, failure, timeout, and cancellation.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import settings
from app.speech.audio import AudioValidationError, validate_and_normalize_wav
from app.speech.models import (
    STT_MODEL_CATALOG,
    SUPPORTED_STT_LANGUAGES,
    WHISPER_CPP_PINNED_VERSION,
    load_speech_prefs,
    save_speech_prefs,
)
from app.speech.transliterate import (
    contains_urdu_or_devanagari,
    transliterate_to_roman_urdu,
)

logger = logging.getLogger(__name__)

# Filter out whisper.cpp non-speech hallucination markers when an entire clip has only noise
_NON_SPEECH_BRACKET_RE = re.compile(
    r"^\s*(?:\[(?:BLANK_AUDIO|SILENCE|MUSIC|APPLAUSE|NOISE|INAUDIBLE)\]|\((?:blank audio|silence|music|applause|noise|inaudible)\))\s*$",
    re.IGNORECASE,
)

_CLOUD_STT_MODELS: Dict[str, str] = {
    "groq": "whisper-large-v3-turbo",
    "openai": "whisper-1",
}


class SpeechServiceError(RuntimeError):
    """Structured error returned by speech services."""

    def __init__(self, code: str, message: str, status_code: int = 500):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _creation_flags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def _pick_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _clean_whisper_transcript(raw_text: str) -> str:
    text = (raw_text or "").replace("\r\n", "\n").strip()
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    kept = [ln for ln in lines if not _NON_SPEECH_BRACKET_RE.match(ln)]
    joined = re.sub(r"\s+", " ", " ".join(kept)).strip()
    return joined


def _format_transcript_for_mode(text: str) -> str:
    """Strictly convert any Urdu/Devanagari speech output into Roman Urdu in all modes."""
    if not text:
        return text
    if contains_urdu_or_devanagari(text):
        converted = transliterate_to_roman_urdu(text).strip()
        if converted:
            return converted
    return text


class WhisperSTTService:
    """Manages CPU-only whisper.cpp discovery, single-flight transcription, and idle unload."""

    def __init__(self) -> None:
        self._job_lock = threading.Lock()
        self._worker_lock = threading.Lock()
        self._worker_proc: Optional[subprocess.Popen] = None
        self._worker_port: Optional[int] = None
        self._worker_model_id: Optional[str] = None
        self._worker_threads: Optional[int] = None
        self._last_used_monotonic: float = 0.0
        self._idle_timer: Optional[threading.Timer] = None

    # ------------------------------------------------------------------
    # Path & asset discovery (no model loading)
    # ------------------------------------------------------------------
    def _speech_root(self) -> Path:
        return Path(settings.speech_dir).expanduser().resolve()

    def _models_dir(self) -> Path:
        if settings.speech_models_dir:
            return Path(settings.speech_models_dir).expanduser().resolve()
        return self._speech_root() / "models"

    def _resolve_binary(self, configured: Optional[str], names: List[str]) -> Optional[Path]:
        if configured:
            p = Path(configured).expanduser().resolve()
            if p.is_file():
                return p
            return None
        bin_root = self._speech_root() / "bin"
        candidates: List[Path] = []
        for sub in (bin_root, bin_root / "Release"):
            for name in names:
                candidates.append(sub / name)
        for cand in candidates:
            if cand.is_file():
                return cand.resolve()
        return None

    def find_whisper_cli(self) -> Optional[Path]:
        names = ["whisper-cli.exe", "whisper-cli"] if os.name == "nt" else ["whisper-cli"]
        return self._resolve_binary(settings.speech_whisper_cli_path, names)

    def find_whisper_server(self) -> Optional[Path]:
        names = ["whisper-server.exe", "whisper-server"] if os.name == "nt" else ["whisper-server"]
        return self._resolve_binary(settings.speech_whisper_server_path, names)

    def resolve_model_path(self, model_id: str) -> Optional[Path]:
        meta = STT_MODEL_CATALOG.get(model_id)
        if not meta:
            return None
        filename = str(meta["filename"])
        p = (self._models_dir() / filename).resolve()
        if p.is_file() and p.stat().st_size > 1_000_000:
            return p
        return None

    def list_models(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for model_id, meta in STT_MODEL_CATALOG.items():
            path = self.resolve_model_path(model_id)
            out.append(
                {
                    "id": model_id,
                    "label": meta["label"],
                    "filename": meta["filename"],
                    "size_mb": meta["size_mb"],
                    "multilingual": meta["multilingual"],
                    "recommended": meta["recommended"],
                    "installed": path is not None,
                    "path": str(path) if path else None,
                }
            )
        return out

    def get_capabilities(self) -> Dict[str, Any]:
        prefs = load_speech_prefs()
        cli_path = self.find_whisper_cli()
        server_path = self.find_whisper_server()
        models = self.list_models()
        installed_ids = [m["id"] for m in models if m["installed"]]

        selected_model = str(prefs["stt_model"])
        if selected_model not in installed_ids and installed_ids:
            selected_model = installed_ids[0]

        has_runtime = bool(cli_path or server_path)
        has_model = selected_model in installed_ids
        ready = bool(settings.speech_enabled and has_runtime and has_model)

        reason: Optional[str] = None
        action: Optional[str] = None
        if not settings.speech_enabled:
            reason = "Voice input is disabled in local settings."
            action = "Enable KONNECT_SPEECH_ENABLED=true to use voice input."
        elif not has_runtime:
            reason = "Offline speech runtime (whisper.cpp) is not installed."
            action = "Run scripts/setup_speech.ps1 (or follow docs/OFFLINE_SPEECH_SETUP.md) to install whisper.cpp."
        elif not has_model:
            expected_file = STT_MODEL_CATALOG[selected_model]["filename"]
            reason = f"Offline speech model ({expected_file}) is missing."
            action = f"Run scripts/setup_speech.ps1 to provision {expected_file} into data/speech/models/."

        allow_cloud_stt = bool(prefs.get("allow_cloud_stt", False))
        online_mode_active = False
        cloud_stt_provider: Optional[str] = None
        try:
            from app.core.llm import llm as _llm_ref

            online_mode_active = bool(hasattr(_llm_ref, "is_online_mode") and _llm_ref.is_online_mode())
            if online_mode_active:
                online_mgr = getattr(_llm_ref, "_online", None)
                if online_mgr is not None:
                    prov = str(online_mgr.get_provider() or "").strip().lower()
                    if prov in _CLOUD_STT_MODELS:
                        cloud_stt_provider = prov
        except Exception:
            pass
        cloud_stt_active = bool(allow_cloud_stt and online_mode_active and cloud_stt_provider)

        return {
            "enabled": bool(settings.speech_enabled),
            "ready": ready or cloud_stt_active,
            "runtime_found": has_runtime,
            "cli_found": cli_path is not None,
            "server_found": server_path is not None,
            "pinned_runtime_version": WHISPER_CPP_PINNED_VERSION,
            "selected_model": selected_model,
            "selected_language": str(prefs["stt_language"]),
            "threads": int(prefs["stt_threads"]),
            "supported_languages": list(SUPPORTED_STT_LANGUAGES),
            "models": models,
            "installed_models": installed_ids,
            "max_duration_sec": float(settings.speech_stt_max_duration_sec),
            "max_upload_bytes": int(settings.speech_stt_max_upload_bytes),
            "worker_mode": "persistent" if (settings.speech_stt_use_persistent_worker and server_path) else "cli",
            "worker_loaded": self._is_worker_alive(),
            "busy": self._job_lock.locked(),
            "allow_cloud_stt": allow_cloud_stt,
            "online_mode_active": online_mode_active,
            "cloud_stt_provider": cloud_stt_provider,
            "cloud_stt_active": cloud_stt_active,
            "reason": reason,
            "action": action,
        }

    def update_config(
        self,
        *,
        stt_model: Optional[str] = None,
        stt_language: Optional[str] = None,
        stt_threads: Optional[int] = None,
        allow_cloud_stt: Optional[bool] = None,
    ) -> Dict[str, Any]:
        updates: Dict[str, object] = {}
        if stt_model is not None:
            if stt_model not in STT_MODEL_CATALOG:
                raise SpeechServiceError("invalid_model", f"Unsupported speech model '{stt_model}'.", 400)
            if self.resolve_model_path(stt_model) is None:
                filename = STT_MODEL_CATALOG[stt_model]["filename"]
                raise SpeechServiceError(
                    "missing_model",
                    f"Model {filename} is not installed. Run scripts/setup_speech.ps1 to install it.",
                    400,
                )
            updates["stt_model"] = stt_model
        if stt_language is not None:
            if stt_language not in SUPPORTED_STT_LANGUAGES:
                raise SpeechServiceError("invalid_language", f"Unsupported language '{stt_language}'.", 400)
            updates["stt_language"] = stt_language
        if stt_threads is not None:
            updates["stt_threads"] = max(1, min(8, int(stt_threads)))
        if allow_cloud_stt is not None:
            updates["allow_cloud_stt"] = bool(allow_cloud_stt)

        prefs = save_speech_prefs(updates)

        # If the persistent worker is loaded with a different model or thread count, release it cleanly
        with self._worker_lock:
            if self._worker_proc is not None and (
                self._worker_model_id != prefs["stt_model"]
                or self._worker_threads != prefs["stt_threads"]
            ):
                self._stop_worker_locked()
        return self.get_capabilities()

    # ------------------------------------------------------------------
    # Persistent whisper-server.exe worker (lazy start + idle unload)
    # ------------------------------------------------------------------
    def _is_worker_alive(self) -> bool:
        proc = self._worker_proc
        return proc is not None and proc.poll() is None

    def _schedule_idle_unload_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        idle_sec = max(15.0, float(settings.speech_stt_idle_unload_sec))
        timer = threading.Timer(idle_sec, self._maybe_unload_idle_worker)
        timer.daemon = True
        timer.start()
        self._idle_timer = timer

    def _maybe_unload_idle_worker(self) -> None:
        with self._worker_lock:
            if not self._is_worker_alive():
                return
            if self._job_lock.locked():
                self._schedule_idle_unload_locked()
                return
            elapsed = time.monotonic() - self._last_used_monotonic
            if elapsed >= max(10.0, float(settings.speech_stt_idle_unload_sec) - 1.0):
                logger.info("Unloading idle whisper-server worker after %.0fs inactivity", elapsed)
                self._stop_worker_locked()
            else:
                self._schedule_idle_unload_locked()

    def _stop_worker_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        proc = self._worker_proc
        self._worker_proc = None
        self._worker_port = None
        self._worker_model_id = None
        self._worker_threads = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:
                    pass

    def _ensure_worker_started(
        self,
        server_path: Path,
        model_id: str,
        model_path: Path,
        threads: int,
        cancel_event: threading.Event,
    ) -> int:
        with self._worker_lock:
            if (
                self._is_worker_alive()
                and self._worker_model_id == model_id
                and self._worker_threads == threads
                and self._worker_port is not None
            ):
                self._last_used_monotonic = time.monotonic()
                self._schedule_idle_unload_locked()
                return self._worker_port

            self._stop_worker_locked()
            port = _pick_free_loopback_port()
            cmd = [
                str(server_path),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--model",
                str(model_path),
                "--threads",
                str(threads),
                "--language",
                "auto",
                "--no-gpu",
                "--no-timestamps",
                "--best-of",
                "1",
                "--no-fallback",
            ]
            # Only restrict audio-ctx on tiny/base/small; large-v3-turbo requires full context to avoid garbled output
            if not model_id.startswith("large-"):
                max_audio_ctx = min(1500, max(512, int(round(float(settings.speech_stt_max_duration_sec) * 50)) + 64))
                cmd.extend(["--audio-ctx", str(max_audio_ctx)])
            logger.info("Starting lazy CPU whisper-server worker (model=%s, threads=%d)", model_id, threads)
            proc = subprocess.Popen(
                cmd,
                cwd=str(server_path.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_creation_flags(),
            )
            self._worker_proc = proc
            self._worker_port = port
            self._worker_model_id = model_id
            self._worker_threads = threads
            self._last_used_monotonic = time.monotonic()

        # Poll /health until ready (up to 10s) while honoring cancellation
        deadline = time.monotonic() + 10.0
        health_url = f"http://127.0.0.1:{port}/health"
        with httpx.Client(timeout=0.5, trust_env=False) as client:
            while time.monotonic() < deadline:
                if cancel_event.is_set():
                    with self._worker_lock:
                        self._stop_worker_locked()
                    raise SpeechServiceError("cancelled", "Transcription cancelled.", 499)
                if proc.poll() is not None:
                    with self._worker_lock:
                        self._stop_worker_locked()
                    raise SpeechServiceError(
                        "stt_worker_failed",
                        "Local speech worker failed to start. Verify whisper.cpp installation.",
                        503,
                    )
                try:
                    resp = client.get(health_url)
                    if resp.status_code == 200:
                        with self._worker_lock:
                            self._last_used_monotonic = time.monotonic()
                            self._schedule_idle_unload_locked()
                        return port
                except Exception:
                    pass
                time.sleep(0.05)

        with self._worker_lock:
            self._stop_worker_locked()
        raise SpeechServiceError(
            "stt_worker_timeout",
            "Local speech worker took too long to initialize.",
            504,
        )

    def _transcribe_via_server(
        self,
        wav_bytes: bytes,
        *,
        server_path: Path,
        model_id: str,
        model_path: Path,
        language: str,
        threads: int,
        timeout_sec: float,
        cancel_event: threading.Event,
    ) -> str:
        port = self._ensure_worker_started(server_path, model_id, model_path, threads, cancel_event)
        url = f"http://127.0.0.1:{port}/inference"

        result_holder: Dict[str, Any] = {}
        done_event = threading.Event()

        def _call_server() -> None:
            try:
                form_data = {
                    "temperature": "0.0",
                    "response_format": "json",
                    "language": language,
                    "translate": "false",
                }
                files = {"file": ("clip.wav", wav_bytes, "audio/wav")}
                with httpx.Client(timeout=timeout_sec, trust_env=False) as client:
                    resp = client.post(url, data=form_data, files=files)
                result_holder["status"] = resp.status_code
                result_holder["body"] = resp.text
            except Exception as exc:
                result_holder["error"] = exc
            finally:
                done_event.set()

        req_thread = threading.Thread(target=_call_server, daemon=True, name="whisper-server-req")
        req_thread.start()

        deadline = time.monotonic() + timeout_sec
        while not done_event.is_set():
            if cancel_event.is_set():
                # Interrupt active server work by restarting worker cleanly on next call
                with self._worker_lock:
                    self._stop_worker_locked()
                raise SpeechServiceError("cancelled", "Transcription cancelled.", 499)
            if time.monotonic() > deadline:
                with self._worker_lock:
                    self._stop_worker_locked()
                raise SpeechServiceError(
                    "stt_timeout",
                    f"Transcription timed out after {int(timeout_sec)} seconds. Try a shorter clip or switch to Tiny Q5.",
                    504,
                )
            done_event.wait(timeout=0.05)

        with self._worker_lock:
            self._last_used_monotonic = time.monotonic()
            self._schedule_idle_unload_locked()

        if "error" in result_holder:
            with self._worker_lock:
                self._stop_worker_locked()
            raise SpeechServiceError(
                "stt_failed",
                "Local speech transcription failed. Please try again.",
                502,
            )

        status = int(result_holder.get("status", 500))
        if status != 200:
            raise SpeechServiceError(
                "stt_failed",
                f"Local speech engine returned status {status}. Please retry.",
                502,
            )

        try:
            payload = json.loads(result_holder.get("body", "{}"))
            return _clean_whisper_transcript(str(payload.get("text", "")))
        except json.JSONDecodeError:
            return _clean_whisper_transcript(str(result_holder.get("body", "")))

    # ------------------------------------------------------------------
    # Short-lived whisper-cli.exe path (always available as fallback or benchmark mode)
    # ------------------------------------------------------------------
    def _transcribe_via_cli(
        self,
        wav_bytes: bytes,
        *,
        cli_path: Path,
        model_path: Path,
        language: str,
        threads: int,
        timeout_sec: float,
        cancel_event: threading.Event,
        duration_sec: float = 20.0,
    ) -> str:
        tmp_path: Optional[Path] = None
        proc: Optional[subprocess.Popen] = None
        try:
            with tempfile.NamedTemporaryFile(prefix="lk_stt_", suffix=".wav", delete=False) as tmp:
                tmp.write(wav_bytes)
                tmp_path = Path(tmp.name)

            cmd = [
                str(cli_path),
                "-m",
                str(model_path),
                "-f",
                str(tmp_path),
                "-t",
                str(threads),
                "-l",
                language,
                "--no-gpu",
                "--no-timestamps",
                "--no-prints",
                "-bo",
                "1",
                "-nf",
            ]
            if "large-" not in model_path.name.lower():
                audio_ctx = min(1500, max(512, int(round(duration_sec * 50)) + 128))
                cmd.extend(["-ac", str(audio_ctx)])
            proc = subprocess.Popen(
                cmd,
                cwd=str(cli_path.parent),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=_creation_flags(),
            )

            deadline = time.monotonic() + timeout_sec
            while proc.poll() is None:
                if cancel_event.is_set():
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.5)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    raise SpeechServiceError("cancelled", "Transcription cancelled.", 499)
                if time.monotonic() > deadline:
                    try:
                        proc.kill()
                        proc.wait(timeout=1.5)
                    except Exception:
                        pass
                    raise SpeechServiceError(
                        "stt_timeout",
                        f"Transcription timed out after {int(timeout_sec)} seconds. Try a shorter clip or switch to Tiny Q5.",
                        504,
                    )
                time.sleep(0.03)

            stdout_bytes, _ = proc.communicate(timeout=2.0)
            if proc.returncode != 0:
                raise SpeechServiceError(
                    "stt_failed",
                    "Local speech transcription failed. Please try again.",
                    502,
                )
            return _clean_whisper_transcript(stdout_bytes.decode("utf-8", errors="replace"))
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Optional fast cloud Whisper when Online Mode + Groq/OpenAI is active
    # (zero local CPU/RAM load, full-precision Large-v3-Turbo for Urdu accents;
    # automatically falls back to local whisper.cpp on any error)
    # ------------------------------------------------------------------
    def _try_transcribe_via_online_cloud(
        self,
        wav_bytes: bytes,
        *,
        language: str,
        cancel_event: threading.Event,
    ) -> Optional[tuple[str, str, str]]:
        # Require explicit user opt-in before transmitting microphone audio to a cloud API.
        if not bool(load_speech_prefs().get("allow_cloud_stt", False)):
            return None
        try:
            from app.core.llm import llm

            if not (hasattr(llm, "is_online_mode") and llm.is_online_mode()):
                return None
            online_mgr = getattr(llm, "_online", None)
            if online_mgr is None:
                return None
            provider = online_mgr.get_provider().strip().lower()
            cloud_model = _CLOUD_STT_MODELS.get(provider)
            if not cloud_model:
                return None
            _, _, base_url, _, api_key = online_mgr._resolve_endpoint(provider=provider)
        except Exception:
            return None

        if cancel_event.is_set():
            raise SpeechServiceError("cancelled", "Transcription cancelled.", 499)

        url = f"{base_url.rstrip('/')}/audio/transcriptions"
        form_data: Dict[str, str] = {
            "model": cloud_model,
            "temperature": "0",
            "response_format": "json",
        }
        if language in ("ur", "en"):
            form_data["language"] = language

        try:
            with httpx.Client(timeout=20.0, trust_env=False) as client:
                resp = client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    data=form_data,
                    files={"file": ("clip.wav", wav_bytes, "audio/wav")},
                )
            if resp.status_code != 200:
                logger.warning("Online cloud STT (%s) returned %s; falling back to local whisper.cpp", provider, resp.status_code)
                return None
            payload = resp.json()
            cleaned = _clean_whisper_transcript(str(payload.get("text", "")))
            if not cleaned:
                return None
            return cleaned, cloud_model, f"cloud-{provider}"
        except Exception as exc:
            logger.warning("Online cloud STT (%s) failed (%s); falling back to local whisper.cpp", provider, exc)
            return None

    # ------------------------------------------------------------------
    # Public transcription entry point
    # ------------------------------------------------------------------
    def transcribe(
        self,
        raw_audio_bytes: bytes,
        *,
        language: Optional[str] = None,
        model_id: Optional[str] = None,
        threads: Optional[int] = None,
        force_engine: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        if not settings.speech_enabled:
            raise SpeechServiceError("speech_disabled", "Offline voice input is disabled.", 503)

        cancel_ev = cancel_event or threading.Event()
        prefs = load_speech_prefs()

        eff_lang = (language or str(prefs["stt_language"]) or "auto").strip().lower()
        if eff_lang not in SUPPORTED_STT_LANGUAGES:
            raise SpeechServiceError("invalid_language", f"Unsupported language '{eff_lang}'. Use auto, en, or ur.", 400)

        eff_model = (model_id or str(prefs["stt_model"])).strip()
        if eff_model not in STT_MODEL_CATALOG:
            raise SpeechServiceError("invalid_model", f"Unsupported speech model '{eff_model}'.", 400)

        model_path = self.resolve_model_path(eff_model)
        if model_path is None:
            # Fallback to another installed model only if user didn't explicitly request a missing one
            if model_id is None:
                for fallback_id in STT_MODEL_CATALOG:
                    fb = self.resolve_model_path(fallback_id)
                    if fb is not None:
                        eff_model = fallback_id
                        model_path = fb
                        break
            if model_path is None:
                expected = STT_MODEL_CATALOG[eff_model]["filename"]
                raise SpeechServiceError(
                    "missing_model",
                    f"Speech model {expected} is not installed. Run scripts/setup_speech.ps1 to enable voice input.",
                    503,
                )

        cli_path = self.find_whisper_cli()
        server_path = self.find_whisper_server()
        if cli_path is None and server_path is None:
            raise SpeechServiceError(
                "missing_runtime",
                "Offline speech runtime (whisper.cpp) is missing. Run scripts/setup_speech.ps1 to install it.",
                503,
            )

        # Validate & normalize WAV BEFORE acquiring inference slot so silent/invalid clips fail immediately
        try:
            validated = validate_and_normalize_wav(
                raw_audio_bytes,
                max_upload_bytes=int(settings.speech_stt_max_upload_bytes),
                max_duration_sec=float(settings.speech_stt_max_duration_sec),
                min_duration_sec=float(settings.speech_stt_min_duration_sec),
                silence_rms_threshold=float(settings.speech_stt_silence_rms_threshold),
            )
        except AudioValidationError as exc:
            raise SpeechServiceError(exc.code, exc.message, exc.status_code) from exc

        if cancel_ev.is_set():
            raise SpeechServiceError("cancelled", "Transcription cancelled.", 499)

        # Strict single active STT job across the entire app
        if not self._job_lock.acquire(blocking=False):
            raise SpeechServiceError(
                "stt_busy",
                "Another voice transcription is already running. Wait a moment or cancel it first.",
                409,
            )

        eff_threads = max(1, min(8, int(threads if threads is not None else prefs["stt_threads"])))
        timeout_sec = max(5.0, float(settings.speech_stt_timeout_sec))

        use_server = bool(
            (force_engine == "server")
            or (force_engine is None and settings.speech_stt_use_persistent_worker and server_path is not None)
        )
        if use_server and server_path is None:
            use_server = False

        t0 = time.perf_counter()
        try:
            cloud_result = (
                self._try_transcribe_via_online_cloud(
                    validated.wav_bytes,
                    language=eff_lang,
                    cancel_event=cancel_ev,
                )
                if force_engine is None
                else None
            )
            if cloud_result is not None:
                text, eff_model, engine = cloud_result
            elif use_server and server_path is not None:
                engine = "whisper-server"
                text = self._transcribe_via_server(
                    validated.wav_bytes,
                    server_path=server_path,
                    model_id=eff_model,
                    model_path=model_path,
                    language=eff_lang,
                    threads=eff_threads,
                    timeout_sec=timeout_sec,
                    cancel_event=cancel_ev,
                )
            elif cli_path is not None:
                engine = "whisper-cli"
                text = self._transcribe_via_cli(
                    validated.wav_bytes,
                    cli_path=cli_path,
                    model_path=model_path,
                    language=eff_lang,
                    threads=eff_threads,
                    timeout_sec=timeout_sec,
                    cancel_event=cancel_ev,
                    duration_sec=validated.duration_sec,
                )
            else:
                raise SpeechServiceError(
                    "missing_runtime",
                    "Offline speech runtime (whisper.cpp) is missing.",
                    503,
                )
        finally:
            self._job_lock.release()

        inference_ms = int(round((time.perf_counter() - t0) * 1000))
        if not text:
            raise SpeechServiceError(
                "silent_audio",
                "Could not recognize clear speech in that recording. Please speak closer to the mic and try again.",
                422,
            )

        text = _format_transcript_for_mode(text)

        return {
            "text": text,
            "language": eff_lang,
            "model": eff_model,
            "duration_sec": validated.duration_sec,
            "inference_ms": inference_ms,
            "engine": engine,
        }

    def warmup(self, *, cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
        """Pre-warm persistent whisper-server.exe when entering Voice Mode (no-op in Online cloud STT)."""
        if not settings.speech_enabled:
            return {"warmed": False, "engine": None, "reason": "speech_disabled"}

        # Skip local CPU warmup if Online cloud STT (Groq/OpenAI) is active
        try:
            from app.core.llm import llm

            if hasattr(llm, "is_online_mode") and llm.is_online_mode():
                online_mgr = getattr(llm, "_online", None)
                provider = online_mgr.get_provider().strip().lower() if online_mgr else ""
                if provider in _CLOUD_STT_MODELS:
                    return {"warmed": True, "engine": f"cloud-{provider}", "reason": "cloud_stt_active"}
        except Exception:
            pass

        server_path = self.find_whisper_server()
        if not settings.speech_stt_use_persistent_worker or server_path is None:
            cli_path = self.find_whisper_cli()
            return {
                "warmed": False,
                "engine": "whisper-cli" if cli_path else None,
                "reason": "persistent_worker_unavailable",
            }

        prefs = load_speech_prefs()
        eff_model = str(prefs["stt_model"])
        model_path = self.resolve_model_path(eff_model)
        if model_path is None:
            for fallback_id in STT_MODEL_CATALOG:
                fb = self.resolve_model_path(fallback_id)
                if fb is not None:
                    eff_model = fallback_id
                    model_path = fb
                    break
        if model_path is None:
            return {"warmed": False, "engine": None, "reason": "missing_model"}

        eff_threads = max(1, min(8, int(prefs["stt_threads"])))
        cancel_ev = cancel_event or threading.Event()
        try:
            self._ensure_worker_started(server_path, eff_model, model_path, eff_threads, cancel_ev)
            return {"warmed": True, "engine": "whisper-server", "model": eff_model, "reason": None}
        except SpeechServiceError as exc:
            return {"warmed": False, "engine": "whisper-server", "reason": exc.code}
        except Exception as exc:
            logger.warning("STT warmup skipped: %s", exc)
            return {"warmed": False, "engine": "whisper-server", "reason": "warmup_failed"}

    def shutdown(self) -> None:
        with self._worker_lock:
            self._stop_worker_locked()


stt_service = WhisperSTTService()

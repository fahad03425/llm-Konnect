"""Loopback API endpoints for optional, fully offline voice input (STT) and read-aloud (TTS)."""
from __future__ import annotations

import asyncio
import threading
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.speech.models import SpeechConfigRequest, SpeechWarmupRequest, SynthesizeRequest, TranscribeResponse
from app.speech.stt import SpeechServiceError, stt_service
from app.speech.tts import tts_service

router = APIRouter(prefix="/api/speech", tags=["speech"])


def _raise_speech_http_error(exc: SpeechServiceError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    )


async def _run_cancellable(request: Request, fn, *args, **kwargs):
    """Run blocking speech work off the event loop and trigger cancel_event if client disconnects."""
    cancel_event = threading.Event()
    kwargs["cancel_event"] = cancel_event
    task = asyncio.create_task(run_in_threadpool(fn, *args, **kwargs))

    async def _watch_disconnect() -> None:
        try:
            while not task.done():
                if await request.is_disconnected():
                    cancel_event.set()
                    return
                await asyncio.sleep(0.1)
        except Exception:
            pass

    watcher = asyncio.create_task(_watch_disconnect())
    try:
        return await task
    except asyncio.CancelledError:
        cancel_event.set()
        raise
    finally:
        watcher.cancel()
        try:
            await watcher
        except asyncio.CancelledError:
            pass


@router.get("/capabilities")
async def get_speech_capabilities(
    probe_voices: bool = Query(True, description="Inspect installed local Windows voices"),
):
    """Detect local STT/TTS readiness without loading any speech model."""
    stt_caps = await run_in_threadpool(stt_service.get_capabilities)
    tts_caps = await run_in_threadpool(tts_service.get_capabilities, probe_voices=probe_voices)
    return {
        "offline": not bool(stt_caps.get("cloud_stt_active", False)),
        "stt": stt_caps,
        "tts": tts_caps,
    }


@router.post("/config")
async def update_speech_config(payload: SpeechConfigRequest):
    """Update selected local STT model/language/threads or TTS voice."""
    try:
        stt_caps = await run_in_threadpool(
            stt_service.update_config,
            stt_model=payload.stt_model,
            stt_language=payload.stt_language,
            stt_threads=payload.stt_threads,
            allow_cloud_stt=payload.allow_cloud_stt,
        )
        tts_caps = (
            await run_in_threadpool(
                tts_service.update_voice,
                payload.tts_voice,
                voice_ur=payload.tts_voice_ur,
            )
            if (payload.tts_voice is not None or payload.tts_voice_ur is not None)
            else await run_in_threadpool(tts_service.get_capabilities, probe_voices=False)
        )
        return {
            "status": "ok",
            "stt": stt_caps,
            "tts": tts_caps,
        }
    except SpeechServiceError as exc:
        _raise_speech_http_error(exc)


@router.post("/transcribe", response_model=TranscribeResponse)
async def transcribe_audio(
    request: Request,
    file: Optional[UploadFile] = File(None),
    language: Optional[str] = Form(None),
    model: Optional[str] = Form(None),
    q_language: Optional[str] = Query(None, alias="language"),
    q_model: Optional[str] = Query(None, alias="model"),
):
    """Transcribe a bounded 16 kHz mono PCM WAV clip completely offline on CPU."""
    max_bytes = int(settings.speech_stt_max_upload_bytes)
    eff_lang = language or q_language
    eff_model = model or q_model

    if file is not None:
        chunks = []
        total = 0
        try:
            while True:
                chunk = await file.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise SpeechServiceError(
                        "audio_too_large",
                        f"Recording exceeds the maximum size limit ({max_bytes // 1024} KB).",
                        413,
                    )
                chunks.append(chunk)
        except SpeechServiceError as exc:
            _raise_speech_http_error(exc)
        finally:
            await file.close()
        raw_audio = b"".join(chunks)
    else:
        chunks = []
        total = 0
        try:
            async for chunk in request.stream():
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise SpeechServiceError(
                        "audio_too_large",
                        f"Recording exceeds the maximum size limit ({max_bytes // 1024} KB).",
                        413,
                    )
                chunks.append(chunk)
        except SpeechServiceError as exc:
            _raise_speech_http_error(exc)
        raw_audio = b"".join(chunks)

    try:
        result = await _run_cancellable(
            request,
            stt_service.transcribe,
            raw_audio,
            language=eff_lang,
            model_id=eff_model,
        )
        return TranscribeResponse(**result)
    except SpeechServiceError as exc:
        _raise_speech_http_error(exc)


@router.post("/synthesize")
async def synthesize_speech(request: Request, payload: SynthesizeRequest):
    """Synthesize a bounded plain-text segment to WAV audio using local voices only."""
    try:
        result = await _run_cancellable(
            request,
            tts_service.synthesize,
            payload.text,
            language=payload.language,
            voice=payload.voice,
        )
        return Response(
            content=result["wav_bytes"],
            media_type=str(result.get("media_type") or "audio/wav"),
            headers={
                "Cache-Control": "no-store",
                "X-Speech-Engine": str(result["engine"]),
                "X-Speech-Language": str(result["language"]),
                "X-Speech-Synthesis-Ms": str(result["synthesis_ms"]),
            },
        )
    except SpeechServiceError as exc:
        _raise_speech_http_error(exc)


@router.post("/warmup")
async def warmup_speech_workers(
    request: Request,
    payload: Optional[SpeechWarmupRequest] = None,
):
    """Pre-warm local STT/TTS workers when entering hands-free Voice Mode."""
    lang = payload.language if payload is not None else "auto"
    stt_res = await _run_cancellable(request, stt_service.warmup)
    tts_res = await _run_cancellable(request, tts_service.warmup, language=lang)
    return {
        "status": "ok",
        "stt": stt_res,
        "tts": tts_res,
    }


def shutdown_speech_services() -> None:
    """Release any lazily-started STT/TTS workers cleanly on backend shutdown."""
    stt_service.shutdown()
    tts_service.shutdown()

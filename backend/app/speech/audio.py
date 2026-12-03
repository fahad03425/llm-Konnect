"""Pure-Python 16 kHz mono PCM WAV validation, normalization, and silence gating.

Avoids FFmpeg by validating and normalizing browser-captured PCM WAV payloads
strictly in memory before any native whisper.cpp invocation.
"""
from __future__ import annotations

import array
import io
import math
import struct
import sys
import wave
from dataclasses import dataclass

TARGET_SAMPLE_RATE = 16000
TARGET_CHANNELS = 1
TARGET_SAMPLE_WIDTH = 2  # 16-bit signed little-endian PCM


class AudioValidationError(ValueError):
    """Structured audio validation error surfaced to the API layer."""

    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ValidatedAudio:
    wav_bytes: bytes
    duration_sec: float
    sample_rate: int
    channels: int
    rms: float
    peak: float


def _resample_linear(samples: array.array, src_rate: int, dst_rate: int) -> array.array:
    if src_rate == dst_rate or not samples:
        return samples
    n_src = len(samples)
    n_dst = max(1, int(round(n_src * (dst_rate / float(src_rate)))))
    ratio = src_rate / float(dst_rate)
    out = array.array("h", [0]) * n_dst
    for i in range(n_dst):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        s0 = samples[idx]
        s1 = samples[idx + 1] if idx + 1 < n_src else s0
        val = int(round(s0 + (s1 - s0) * frac))
        if val > 32767:
            val = 32767
        elif val < -32768:
            val = -32768
        out[i] = val
    return out


def _encode_pcm16_wav(samples: array.array, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        wf.setframerate(sample_rate)
        if sys.byteorder != "little":
            out = array.array("h", samples)
            out.byteswap()
            wf.writeframes(out.tobytes())
        else:
            wf.writeframes(samples.tobytes())
    return buf.getvalue()


def _decode_pcm_samples(raw_frames: bytes, sample_width: int, channels: int) -> array.array:
    if sample_width == 2:
        samples = array.array("h")
        samples.frombytes(raw_frames)
        if sys.byteorder != "little":
            samples.byteswap()
    elif sample_width == 1:
        samples = array.array("h", ((b - 128) << 8 for b in raw_frames))
    elif sample_width == 4:
        count = len(raw_frames) // 4
        unpacked = struct.unpack(f"<{count}i", raw_frames[: count * 4])
        samples = array.array("h", (max(-32768, min(32767, v >> 16)) for v in unpacked))
    else:
        raise AudioValidationError(
            "unsupported_audio_format",
            f"Unsupported PCM sample width ({sample_width * 8}-bit). Expected 16-bit PCM WAV.",
            status_code=400,
        )

    if channels == 1:
        return samples
    if channels == 2:
        n_frames = len(samples) // 2
        mono = array.array("h", [0]) * n_frames
        for i in range(n_frames):
            mono[i] = (samples[2 * i] + samples[2 * i + 1]) // 2
        return mono
    raise AudioValidationError(
        "unsupported_audio_format",
        f"Unsupported channel count ({channels}). Expected mono or stereo PCM WAV.",
        status_code=400,
    )


def _compute_energy_metrics(samples: array.array, sample_rate: int) -> tuple[float, float, float]:
    """Return (overall_rms, peak, max_window_rms) normalized to [0.0, 1.0]."""
    n = len(samples)
    if n == 0:
        return 0.0, 0.0, 0.0

    scale = 1.0 / 32768.0
    sum_sq = 0.0
    peak_int = 0
    for s in samples:
        a = -s if s < 0 else s
        if a > peak_int:
            peak_int = a
        sum_sq += s * s
    overall_rms = math.sqrt(sum_sq / n) * scale
    peak = peak_int * scale

    win = max(1, int(sample_rate * 0.1))
    max_win_rms = overall_rms
    if n >= win:
        step = max(1, win // 2)
        for start in range(0, n - win + 1, step):
            w_sq = 0.0
            for s in samples[start : start + win]:
                w_sq += s * s
            w_rms = math.sqrt(w_sq / win) * scale
            if w_rms > max_win_rms:
                max_win_rms = w_rms
    return overall_rms, peak, max_win_rms


def validate_and_normalize_wav(
    raw_bytes: bytes,
    *,
    max_upload_bytes: int,
    max_duration_sec: float,
    min_duration_sec: float = 0.25,
    silence_rms_threshold: float = 0.004,
) -> ValidatedAudio:
    """Validate uploaded WAV bytes, normalize once to 16 kHz mono 16-bit PCM, and reject silent clips."""
    if not raw_bytes:
        raise AudioValidationError(
            "empty_audio",
            "No audio was received. Please try recording again.",
            status_code=400,
        )
    if len(raw_bytes) > max_upload_bytes:
        raise AudioValidationError(
            "audio_too_large",
            f"Recording exceeds the maximum size limit ({max_upload_bytes // 1024} KB). Keep clips under {int(max_duration_sec)} seconds.",
            status_code=413,
        )
    if len(raw_bytes) < 44 or raw_bytes[:4] != b"RIFF" or raw_bytes[8:12] != b"WAVE":
        raise AudioValidationError(
            "invalid_audio_format",
            "Invalid audio clip. Expected a 16 kHz mono PCM WAV recording.",
            status_code=400,
        )

    try:
        with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
            comptype = wf.getcomptype()
            if comptype != "NONE":
                raise AudioValidationError(
                    "unsupported_audio_format",
                    "Compressed audio is not supported. Please record uncompressed PCM WAV.",
                    status_code=400,
                )
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            n_frames = wf.getnframes()
            if sample_rate < 8000 or sample_rate > 96000:
                raise AudioValidationError(
                    "unsupported_sample_rate",
                    f"Unsupported sample rate ({sample_rate} Hz).",
                    status_code=400,
                )
            max_expected_frames = int((max_duration_sec + 1.0) * sample_rate)
            raw_frames = wf.readframes(min(n_frames, max_expected_frames + 1))
    except AudioValidationError:
        raise
    except (wave.Error, EOFError, struct.error):
        raise AudioValidationError(
            "invalid_audio_format",
            "Could not read the audio recording. Please try recording again.",
            status_code=400,
        )

    frame_size = channels * sample_width
    if frame_size <= 0:
        raise AudioValidationError("invalid_audio_format", "Invalid WAV framing.", status_code=400)
    actual_frames = len(raw_frames) // frame_size
    raw_frames = raw_frames[: actual_frames * frame_size]
    duration_sec = actual_frames / float(sample_rate)

    if actual_frames == 0 or duration_sec < min_duration_sec:
        raise AudioValidationError(
            "audio_too_short",
            "Recording was too short. Hold the recording a little longer and speak clearly.",
            status_code=422,
        )
    if duration_sec > max_duration_sec + 0.5:
        raise AudioValidationError(
            "audio_too_long",
            f"Recording exceeds the {int(max_duration_sec)}-second limit.",
            status_code=413,
        )

    samples = _decode_pcm_samples(raw_frames, sample_width, channels)
    if sample_rate != TARGET_SAMPLE_RATE:
        samples = _resample_linear(samples, sample_rate, TARGET_SAMPLE_RATE)
        duration_sec = len(samples) / float(TARGET_SAMPLE_RATE)

    overall_rms, peak, max_win_rms = _compute_energy_metrics(samples, TARGET_SAMPLE_RATE)
    if max_win_rms < silence_rms_threshold and peak < max(0.015, silence_rms_threshold * 3.0):
        raise AudioValidationError(
            "silent_audio",
            "No speech detected in the clip. Check that your microphone is unmuted and try again.",
            status_code=422,
        )

    normalized_wav = _encode_pcm16_wav(samples, TARGET_SAMPLE_RATE)
    return ValidatedAudio(
        wav_bytes=normalized_wav,
        duration_sec=round(duration_sec, 3),
        sample_rate=TARGET_SAMPLE_RATE,
        channels=TARGET_CHANNELS,
        rms=round(overall_rms, 5),
        peak=round(peak, 5),
    )

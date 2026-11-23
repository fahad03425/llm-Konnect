/**
 * Browser-native 16 kHz mono 16-bit PCM WAV microphone capture.
 *
 * Works in the launcher's Microsoft Edge app window (127.0.0.1 is a secure context)
 * and Tauri WebView2 without requiring FFmpeg or codec transcoding.
 */

export interface CapturedAudioClip {
    wavBlob: Blob;
    durationSec: number;
    rms: number;
    peak: number;
}

export interface VadConfig {
    enabled: boolean;
    calibrationMs?: number;
    minThreshold?: number;
    noiseMultiplier?: number;
    minSpeechMs?: number;
    endSilenceMs?: number;
    noSpeechTimeoutMs?: number;
}

export interface AudioCaptureCallbacks {
    onTick?: (elapsedSec: number) => void;
    onLevel?: (level: number) => void;
    onMaxDurationReached?: () => void;
    vad?: VadConfig;
    onSpeechStart?: () => void;
    onSpeechEnd?: () => void;
    onNoSpeech?: () => void;
}

export const TARGET_SAMPLE_RATE = 16000;
export const DEFAULT_MAX_DURATION_SEC = 20;

const WORKLET_PROCESSOR_SOURCE = `
class PcmCaptureProcessor extends AudioWorkletProcessor {
    process(inputs) {
        const input = inputs[0];
        if (input && input[0] && input[0].length > 0) {
            this.port.postMessage(new Float32Array(input[0]));
        }
        return true;
    }
}
registerProcessor('lk-pcm-capture', PcmCaptureProcessor);
`;

export function mapMicErrorToMessage(err: unknown): string {
    if (typeof window !== 'undefined' && !window.isSecureContext) {
        return 'Microphone access requires a local secure window (127.0.0.1 or localhost). Launch via run_desktop.ps1.';
    }
    if (!navigator?.mediaDevices?.getUserMedia) {
        return 'This browser window does not support microphone capture. You can keep using typed chat.';
    }
    const name = (err as { name?: string })?.name || '';
    if (name === 'NotAllowedError' || name === 'PermissionDeniedError' || name === 'SecurityError') {
        return 'Microphone access was denied. Allow microphone permission for this window in Edge/Windows settings, then retry.';
    }
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
        return 'No microphone was found. Connect or enable an input device in Windows Sound settings, then retry.';
    }
    if (name === 'NotReadableError' || name === 'TrackStartError') {
        return 'Microphone is in use by another app or unavailable. Close the other app and try again.';
    }
    const msg = (err as { message?: string })?.message;
    return msg ? `Could not start microphone: ${msg}` : 'Could not access microphone. Typed chat remains available.';
}

export function resampleMonoFloat32(
    input: Float32Array,
    sourceRate: number,
    targetRate: number = TARGET_SAMPLE_RATE
): Float32Array {
    if (sourceRate === targetRate || input.length === 0) {
        return input;
    }
    const outLength = Math.max(1, Math.round(input.length * (targetRate / sourceRate)));
    const output = new Float32Array(outLength);
    const ratio = sourceRate / targetRate;
    for (let i = 0; i < outLength; i++) {
        const pos = i * ratio;
        const idx = Math.floor(pos);
        const frac = pos - idx;
        const s0 = input[idx] ?? 0;
        const s1 = idx + 1 < input.length ? input[idx + 1] : s0;
        output[i] = s0 + (s1 - s0) * frac;
    }
    return output;
}

export function encodePcm16Wav(samples: Float32Array, sampleRate: number = TARGET_SAMPLE_RATE): Blob {
    const numSamples = samples.length;
    const dataByteLength = numSamples * 2;
    const buffer = new ArrayBuffer(44 + dataByteLength);
    const view = new DataView(buffer);

    const writeStr = (offset: number, str: string) => {
        for (let i = 0; i < str.length; i++) {
            view.setUint8(offset + i, str.charCodeAt(i));
        }
    };

    writeStr(0, 'RIFF');
    view.setUint32(4, 36 + dataByteLength, true);
    writeStr(8, 'WAVE');
    writeStr(12, 'fmt ');
    view.setUint32(16, 16, true); // PCM chunk size
    view.setUint16(20, 1, true); // AudioFormat = PCM
    view.setUint16(22, 1, true); // NumChannels = 1 (mono)
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true); // ByteRate = sampleRate * channels * bytesPerSample
    view.setUint16(32, 2, true); // BlockAlign
    view.setUint16(34, 16, true); // BitsPerSample
    writeStr(36, 'data');
    view.setUint32(40, dataByteLength, true);

    let offset = 44;
    for (let i = 0; i < numSamples; i++) {
        const clamped = Math.max(-1, Math.min(1, samples[i]));
        const int16 = clamped < 0 ? Math.round(clamped * 32768) : Math.round(clamped * 32767);
        view.setInt16(offset, int16, true);
        offset += 2;
    }

    return new Blob([buffer], { type: 'audio/wav' });
}

export function computeAudioEnergy(samples: Float32Array, sampleRate: number): { rms: number; peak: number; maxWindowRms: number } {
    if (samples.length === 0) {
        return { rms: 0, peak: 0, maxWindowRms: 0 };
    }
    let sumSq = 0;
    let peak = 0;
    for (let i = 0; i < samples.length; i++) {
        const v = samples[i];
        const a = Math.abs(v);
        if (a > peak) peak = a;
        sumSq += v * v;
    }
    const rms = Math.sqrt(sumSq / samples.length);
    const win = Math.max(1, Math.floor(sampleRate * 0.1));
    let maxWindowRms = rms;
    if (samples.length >= win) {
        const step = Math.max(1, Math.floor(win / 2));
        for (let start = 0; start <= samples.length - win; start += step) {
            let wSq = 0;
            for (let j = start; j < start + win; j++) {
                wSq += samples[j] * samples[j];
            }
            const wRms = Math.sqrt(wSq / win);
            if (wRms > maxWindowRms) maxWindowRms = wRms;
        }
    }
    return { rms, peak, maxWindowRms };
}

export class MicrophoneRecorder {
    private stream: MediaStream | null = null;
    private audioContext: AudioContext | null = null;
    private sourceNode: MediaStreamAudioSourceNode | null = null;
    private workletNode: AudioWorkletNode | null = null;
    private scriptNode: ScriptProcessorNode | null = null;
    private silentGain: GainNode | null = null;
    private workletBlobUrl: string | null = null;
    private chunks: Float32Array[] = [];
    private totalFrames = 0;
    private sampleRate = 48000;
    private startedAt = 0;
    private tickInterval: ReturnType<typeof setInterval> | null = null;
    private maxTimeout: ReturnType<typeof setTimeout> | null = null;
    private active = false;

    async start(maxDurationSec: number = DEFAULT_MAX_DURATION_SEC, callbacks: AudioCaptureCallbacks = {}): Promise<void> {
        if (this.active) {
            this.cleanup();
        }
        if (!navigator?.mediaDevices?.getUserMedia) {
            throw new Error(mapMicErrorToMessage(null));
        }

        const stream = await navigator.mediaDevices.getUserMedia({
            audio: {
                channelCount: { ideal: 1 },
                echoCancellation: true,
                noiseSuppression: true,
                autoGainControl: true,
            },
            video: false,
        });

        try {
            const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
            const ctx = new AudioCtx();
            if (ctx.state === 'suspended') {
                await ctx.resume();
            }

            this.stream = stream;
            this.audioContext = ctx;
            this.sampleRate = ctx.sampleRate || 48000;
            this.chunks = [];
            this.totalFrames = 0;
            this.active = true;
            this.startedAt = performance.now();

            const source = ctx.createMediaStreamSource(stream);
            const silentGain = ctx.createGain();
            silentGain.gain.value = 0;
            this.sourceNode = source;
            this.silentGain = silentGain;

            const vadCfg = callbacks.vad?.enabled ? callbacks.vad : null;
            const vadCalibrationMs = vadCfg?.calibrationMs ?? 350;
            const vadMinThreshold = vadCfg?.minThreshold ?? 0.015;
            const vadNoiseMultiplier = vadCfg?.noiseMultiplier ?? 2.4;
            const vadMinSpeechMs = vadCfg?.minSpeechMs ?? 300;
            const vadEndSilenceMs = vadCfg?.endSilenceMs ?? 1300;
            const vadNoSpeechTimeoutMs = vadCfg?.noSpeechTimeoutMs ?? 7000;

            let noiseFloorSum = 0;
            let noiseFloorFrames = 0;
            let noiseFloor = 0.005;
            let speechDetected = false;
            let speechAccumMs = 0;
            let lastSpeechAt = 0;
            let vadTriggered = false;

            const pushFrame = (frame: Float32Array) => {
                if (!this.active) return;
                this.chunks.push(frame);
                this.totalFrames += frame.length;
                let rms = 0;
                if (callbacks.onLevel || vadCfg) {
                    let sq = 0;
                    for (let i = 0; i < frame.length; i++) sq += frame[i] * frame[i];
                    rms = Math.sqrt(sq / Math.max(1, frame.length));
                    if (callbacks.onLevel) {
                        callbacks.onLevel(Math.min(1, rms * 5));
                    }
                }
                if (vadCfg && !vadTriggered) {
                    const now = performance.now();
                    const elapsedMs = now - this.startedAt;
                    const frameMs = (frame.length / Math.max(8000, this.sampleRate)) * 1000;

                    if (elapsedMs <= vadCalibrationMs) {
                        noiseFloorSum += rms;
                        noiseFloorFrames += 1;
                        noiseFloor = noiseFloorSum / Math.max(1, noiseFloorFrames);
                        return;
                    }

                    const threshold = Math.max(vadMinThreshold, noiseFloor * vadNoiseMultiplier);
                    if (rms >= threshold) {
                        speechAccumMs += frameMs;
                        lastSpeechAt = now;
                        if (!speechDetected && speechAccumMs >= vadMinSpeechMs) {
                            speechDetected = true;
                            callbacks.onSpeechStart?.();
                        }
                    } else if (speechDetected) {
                        if (now - lastSpeechAt >= vadEndSilenceMs) {
                            vadTriggered = true;
                            callbacks.onSpeechEnd?.();
                        }
                    } else if (elapsedMs >= vadNoSpeechTimeoutMs) {
                        vadTriggered = true;
                        callbacks.onNoSpeech?.();
                    }
                }
            };

            let usedWorklet = false;
            if (ctx.audioWorklet && typeof AudioWorkletNode !== 'undefined') {
                try {
                    const blob = new Blob([WORKLET_PROCESSOR_SOURCE], { type: 'application/javascript' });
                    this.workletBlobUrl = URL.createObjectURL(blob);
                    await ctx.audioWorklet.addModule(this.workletBlobUrl);
                    const worklet = new AudioWorkletNode(ctx, 'lk-pcm-capture');
                    worklet.port.onmessage = (evt: MessageEvent<Float32Array>) => {
                        if (evt.data instanceof Float32Array) {
                            pushFrame(evt.data);
                        }
                    };
                    source.connect(worklet);
                    worklet.connect(silentGain);
                    silentGain.connect(ctx.destination);
                    this.workletNode = worklet;
                    usedWorklet = true;
                } catch {
                    usedWorklet = false;
                }
            }

            if (!usedWorklet) {
                const scriptNode = ctx.createScriptProcessor(4096, 1, 1);
                scriptNode.onaudioprocess = (event) => {
                    const ch = event.inputBuffer.getChannelData(0);
                    pushFrame(new Float32Array(ch));
                };
                source.connect(scriptNode);
                scriptNode.connect(silentGain);
                silentGain.connect(ctx.destination);
                this.scriptNode = scriptNode;
            }

            this.tickInterval = setInterval(() => {
                if (!this.active) return;
                const elapsed = Math.min(maxDurationSec, (performance.now() - this.startedAt) / 1000);
                callbacks.onTick?.(elapsed);
            }, 120);

            this.maxTimeout = setTimeout(() => {
                if (this.active) {
                    callbacks.onMaxDurationReached?.();
                }
            }, Math.round(maxDurationSec * 1000));
        } catch (err) {
            stream.getTracks().forEach(t => t.stop());
            this.cleanup();
            throw err;
        }
    }

    stop(): CapturedAudioClip {
        const merged = new Float32Array(this.totalFrames);
        let offset = 0;
        for (const chunk of this.chunks) {
            merged.set(chunk, offset);
            offset += chunk.length;
        }
        const srcRate = this.sampleRate;
        this.cleanup();

        const resampled = resampleMonoFloat32(merged, srcRate, TARGET_SAMPLE_RATE);
        const durationSec = resampled.length / TARGET_SAMPLE_RATE;
        const { rms, peak } = computeAudioEnergy(resampled, TARGET_SAMPLE_RATE);
        const wavBlob = encodePcm16Wav(resampled, TARGET_SAMPLE_RATE);
        return { wavBlob, durationSec, rms, peak };
    }

    cancel(): void {
        this.cleanup();
    }

    isActive(): boolean {
        return this.active;
    }

    private cleanup(): void {
        this.active = false;
        if (this.tickInterval !== null) {
            clearInterval(this.tickInterval);
            this.tickInterval = null;
        }
        if (this.maxTimeout !== null) {
            clearTimeout(this.maxTimeout);
            this.maxTimeout = null;
        }
        try { this.workletNode?.disconnect(); } catch {}
        try { this.scriptNode?.disconnect(); } catch {}
        try { this.sourceNode?.disconnect(); } catch {}
        try { this.silentGain?.disconnect(); } catch {}
        this.workletNode = null;
        this.scriptNode = null;
        this.sourceNode = null;
        this.silentGain = null;

        if (this.stream) {
            this.stream.getTracks().forEach(track => {
                try { track.stop(); } catch {}
            });
            this.stream = null;
        }
        if (this.audioContext) {
            const ctx = this.audioContext;
            this.audioContext = null;
            void ctx.close().catch(() => {});
        }
        if (this.workletBlobUrl) {
            URL.revokeObjectURL(this.workletBlobUrl);
            this.workletBlobUrl = null;
        }
        this.chunks = [];
        this.totalFrames = 0;
    }
}

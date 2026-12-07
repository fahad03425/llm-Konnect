import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { apiFetch } from '../utils/api';
import { useChat } from './ChatContext';
import { useUser } from './UserContext';
import {
    DEFAULT_MAX_DURATION_SEC,
    MicrophoneRecorder,
    mapMicErrorToMessage,
} from '../utils/audioCapture';
import {
    detectTextSpeechLang,
    extractReadySpeechSentences,
    segmentTextForSpeech,
} from '../utils/speechText';

export type SpeechLanguage = 'auto' | 'en' | 'ur';
export type SpeechModelId = 'large-v3-turbo-q5_0' | 'small-q5_1' | 'base-q5_1' | 'tiny-q5_1';
export type RecordingStatus = 'idle' | 'recording' | 'transcribing';
export type PlaybackStatus = 'idle' | 'loading' | 'playing' | 'error';
export type VoiceModeState =
    | 'off'
    | 'warming'
    | 'listening'
    | 'transcribing'
    | 'thinking'
    | 'speaking'
    | 'paused'
    | 'error';

export interface SpeechModelInfo {
    id: SpeechModelId;
    label: string;
    filename: string;
    size_mb: number;
    multilingual: boolean;
    recommended: boolean;
    installed: boolean;
    path: string | null;
}

export interface SpeechVoiceInfo {
    name: string;
    label?: string;
    culture: string;
    gender: string;
    engine?: string;
}

export interface SpeechCapabilities {
    offline: boolean;
    stt: {
        enabled: boolean;
        ready: boolean;
        runtime_found: boolean;
        cli_found: boolean;
        server_found: boolean;
        pinned_runtime_version: string;
        selected_model: SpeechModelId;
        selected_language: SpeechLanguage;
        threads: number;
        supported_languages: SpeechLanguage[];
        models: SpeechModelInfo[];
        installed_models: SpeechModelId[];
        max_duration_sec: number;
        max_upload_bytes: number;
        worker_mode: 'cli' | 'persistent';
        worker_loaded: boolean;
        busy: boolean;
        allow_cloud_stt?: boolean;
        cloud_stt_active?: boolean;
        cloud_stt_provider?: string | null;
        online_mode_active?: boolean;
        reason: string | null;
        action: string | null;
    };
    tts: {
        enabled: boolean;
        ready: boolean;
        english_ready: boolean;
        urdu_ready: boolean;
        engine_en: string | null;
        engine_ur: string | null;
        espeak_pinned_version: string;
        voices: SpeechVoiceInfo[];
        selected_voice: string | null;
        urdu_voices?: SpeechVoiceInfo[];
        selected_urdu_voice?: string | null;
        max_chars: number;
        reason: string | null;
        action: string | null;
    };
}

export interface PlaybackState {
    status: PlaybackStatus;
    messageId: string | null;
    error: string | null;
    canRetry: boolean;
}

interface SpeechContextType {
    capabilities: SpeechCapabilities | null;
    isLoadingCapabilities: boolean;
    refreshCapabilities: () => Promise<SpeechCapabilities | null>;
    updateSpeechConfig: (patch: {
        stt_model?: SpeechModelId;
        stt_language?: SpeechLanguage;
        stt_threads?: number;
        allow_cloud_stt?: boolean;
        tts_voice?: string;
        tts_voice_ur?: string;
    }) => Promise<boolean>;

    // STT Recording state & actions
    recordingStatus: RecordingStatus;
    elapsedSec: number;
    maxDurationSec: number;
    audioLevel: number;
    sttLanguage: SpeechLanguage;
    setSttLanguage: (lang: SpeechLanguage) => void;
    sttError: string | null;
    clearSttError: () => void;
    startRecording: (onTranscript: (text: string) => void) => Promise<void>;
    stopRecording: () => Promise<void>;
    cancelRecording: () => void;

    // TTS Read-aloud state & actions
    playback: PlaybackState;
    readAloud: (messageId: string, content: string) => Promise<void>;
    retryPlayback: () => Promise<void>;
    stopPlayback: () => void;

    // Hands-free Voice Mode state & actions
    voiceModeState: VoiceModeState;
    voiceModeError: string | null;
    voiceSpeechDetected: boolean;
    enterVoiceMode: () => Promise<void>;
    exitVoiceMode: () => void;
    pauseVoiceMode: () => void;
    resumeVoiceMode: () => Promise<void>;
    sendVoiceTurnNow: () => Promise<void>;
    interruptAndListen: () => Promise<void>;
}

const SpeechContext = createContext<SpeechContextType | null>(null);

async function parseApiError(res: Response, fallback: string): Promise<{ code: string; message: string }> {
    const body = await res.json().catch(() => null);
    if (body?.detail && typeof body.detail === 'object') {
        return {
            code: String(body.detail.code || 'error'),
            message: String(body.detail.message || fallback),
        };
    }
    if (typeof body?.detail === 'string') {
        return { code: 'error', message: body.detail };
    }
    return { code: 'error', message: fallback };
}

export function SpeechProvider({ children }: { children: React.ReactNode }) {
    const { sessionId, handleSend, handleStopGeneration } = useChat();
    const { user, appMode } = useUser();

    const [capabilities, setCapabilities] = useState<SpeechCapabilities | null>(null);
    const [isLoadingCapabilities, setIsLoadingCapabilities] = useState(false);

    const [recordingStatus, setRecordingStatus] = useState<RecordingStatus>('idle');
    const [elapsedSec, setElapsedSec] = useState(0);
    const [audioLevel, setAudioLevel] = useState(0);
    const [sttLanguage, setSttLanguageState] = useState<SpeechLanguage>('en');
    const [sttError, setSttError] = useState<string | null>(null);

    const [voiceModeState, setVoiceModeState] = useState<VoiceModeState>('off');
    const [voiceModeError, setVoiceModeError] = useState<string | null>(null);
    const [voiceSpeechDetected, setVoiceSpeechDetected] = useState(false);

    const [playback, setPlayback] = useState<PlaybackState>({
        status: 'idle',
        messageId: null,
        error: null,
        canRetry: false,
    });

    // Mutable refs to keep async callbacks race-free and cancel cleanly
    const recorderRef = useRef<MicrophoneRecorder | null>(null);
    const sttAbortRef = useRef<AbortController | null>(null);
    const sttJobTokenRef = useRef(0);
    const onTranscriptRef = useRef<((text: string) => void) | null>(null);
    const sttTargetSessionRef = useRef<string>(sessionId);
    const sttTargetDomainRef = useRef<string>(user.domain);
    const activeSessionRef = useRef<string>(sessionId);
    const activeDomainRef = useRef<string>(user.domain);
    const recordingStatusRef = useRef<RecordingStatus>('idle');
    const sttLanguageRef = useRef<SpeechLanguage>('en');

    // Hands-free Voice Mode refs
    const voiceModeStateRef = useRef<VoiceModeState>('off');
    const voiceTurnTokenRef = useRef(0);
    const voiceRecorderRef = useRef<MicrophoneRecorder | null>(null);
    const voiceSttAbortRef = useRef<AbortController | null>(null);
    const voiceRearmTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const consecutiveSilentTurnsRef = useRef(0);
    const streamBufferRef = useRef('');
    const streamQueueRef = useRef<string[]>([]);
    const streamDoneRef = useRef(false);
    const streamConsumerActiveRef = useRef(false);
    const streamWakeResolveRef = useRef<(() => void) | null>(null);
    const handleSendRef = useRef(handleSend);
    const handleStopGenerationRef = useRef(handleStopGeneration);

    useEffect(() => {
        handleSendRef.current = handleSend;
    }, [handleSend]);

    useEffect(() => {
        handleStopGenerationRef.current = handleStopGeneration;
    }, [handleStopGeneration]);

    const updateVoiceModeState = useCallback((next: VoiceModeState) => {
        voiceModeStateRef.current = next;
        setVoiceModeState(next);
    }, []);

    // Playback refs
    const playbackTokenRef = useRef(0);
    const playbackAbortRef = useRef<AbortController | null>(null);
    const audioElRef = useRef<HTMLAudioElement | null>(null);
    const objectUrlsRef = useRef<string[]>([]);
    const retryPayloadRef = useRef<{
        messageId: string;
        content: string;
        cachedBlobUrl?: string;
        segmentIndex?: number;
        segments?: string[];
    } | null>(null);

    useEffect(() => {
        activeSessionRef.current = sessionId;
    }, [sessionId]);

    useEffect(() => {
        activeDomainRef.current = user.domain;
    }, [user.domain]);

    useEffect(() => {
        recordingStatusRef.current = recordingStatus;
    }, [recordingStatus]);

    useEffect(() => {
        sttLanguageRef.current = sttLanguage;
    }, [sttLanguage]);

    const revokeObjectUrls = useCallback(() => {
        for (const url of objectUrlsRef.current) {
            try { URL.revokeObjectURL(url); } catch { }
        }
        objectUrlsRef.current = [];
    }, []);

    const stopPlayback = useCallback(() => {
        playbackTokenRef.current += 1;
        if (playbackAbortRef.current) {
            playbackAbortRef.current.abort();
            playbackAbortRef.current = null;
        }
        if (audioElRef.current) {
            try {
                audioElRef.current.onended = null;
                audioElRef.current.onerror = null;
                audioElRef.current.pause();
                audioElRef.current.removeAttribute('src');
                audioElRef.current.load();
            } catch { }
            audioElRef.current = null;
        }
        revokeObjectUrls();
        retryPayloadRef.current = null;
        setPlayback({ status: 'idle', messageId: null, error: null, canRetry: false });
    }, [revokeObjectUrls]);

    const cancelRecording = useCallback(() => {
        sttJobTokenRef.current += 1;
        onTranscriptRef.current = null;
        if (recorderRef.current) {
            recorderRef.current.cancel();
            recorderRef.current = null;
        }
        if (sttAbortRef.current) {
            sttAbortRef.current.abort();
            sttAbortRef.current = null;
        }
        setRecordingStatus('idle');
        recordingStatusRef.current = 'idle';
        setElapsedSec(0);
        setAudioLevel(0);
    }, []);

    const refreshCapabilities = useCallback(async (): Promise<SpeechCapabilities | null> => {
        setIsLoadingCapabilities(true);
        try {
            const res = await apiFetch('/api/speech/capabilities');
            if (!res.ok) return null;
            const data: SpeechCapabilities = await res.json();
            setCapabilities(data);
            if (data?.stt?.selected_language) {
                const normalizedLang: SpeechLanguage = data.stt.selected_language === 'ur' ? 'ur' : 'en';
                setSttLanguageState(normalizedLang);
                sttLanguageRef.current = normalizedLang;
            }
            return data;
        } catch {
            return null;
        } finally {
            setIsLoadingCapabilities(false);
        }
    }, []);

    const updateSpeechConfig = useCallback(
        async (patch: {
            stt_model?: SpeechModelId;
            stt_language?: SpeechLanguage;
            stt_threads?: number;
            tts_voice?: string;
            tts_voice_ur?: string;
        }): Promise<boolean> => {
            try {
                const res = await apiFetch('/api/speech/config', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(patch),
                });
                if (!res.ok) {
                    const err = await parseApiError(res, 'Could not update speech settings.');
                    setSttError(err.message);
                    return false;
                }
                const data = await res.json();
                setCapabilities(prev => ({
                    offline: true,
                    stt: data.stt || prev?.stt,
                    tts: data.tts || prev?.tts,
                }));
                if (data?.stt?.selected_language) {
                    const normalizedLang: SpeechLanguage = data.stt.selected_language === 'ur' ? 'ur' : 'en';
                    setSttLanguageState(normalizedLang);
                    sttLanguageRef.current = normalizedLang;
                }
                return true;
            } catch {
                return false;
            }
        },
        []
    );

    const setSttLanguage = useCallback(
        (lang: SpeechLanguage) => {
            setSttLanguageState(lang);
            sttLanguageRef.current = lang;
            void updateSpeechConfig({ stt_language: lang });
        },
        [updateSpeechConfig]
    );

    // Fetch capability metadata lazily on mount and when Online/Offline mode changes
    useEffect(() => {
        void refreshCapabilities();
        const onModelsUpdated = () => void refreshCapabilities();
        window.addEventListener('models:updated', onModelsUpdated);
        return () => window.removeEventListener('models:updated', onModelsUpdated);
    }, [refreshCapabilities]);

    // Stop playback and invalidate any in-flight voice work on chat switch, domain switch, or mode switch
    const prevSessionRef = useRef(sessionId);
    const prevDomainRef = useRef(user.domain);
    const prevModeRef = useRef(appMode);
    useEffect(() => {
        const changed =
            prevSessionRef.current !== sessionId ||
            prevDomainRef.current !== user.domain ||
            prevModeRef.current !== appMode;
        if (changed) {
            prevSessionRef.current = sessionId;
            prevDomainRef.current = user.domain;
            prevModeRef.current = appMode;
            stopPlayback();
            if (recordingStatusRef.current !== 'idle') {
                cancelRecording();
            }
            setSttError(null);
        }
    }, [sessionId, user.domain, appMode, stopPlayback, cancelRecording]);

    // Clean up mic tracks and audio resources on unmount or tab close
    useEffect(() => {
        const handleUnload = () => {
            recorderRef.current?.cancel();
            audioElRef.current?.pause();
        };
        window.addEventListener('beforeunload', handleUnload);
        return () => {
            window.removeEventListener('beforeunload', handleUnload);
            recorderRef.current?.cancel();
            sttAbortRef.current?.abort();
            playbackAbortRef.current?.abort();
            if (audioElRef.current) {
                try { audioElRef.current.pause(); } catch { }
            }
            revokeObjectUrls();
        };
    }, [revokeObjectUrls]);

    const maxDurationSec = capabilities?.stt?.max_duration_sec || DEFAULT_MAX_DURATION_SEC;

    const transcribeClip = useCallback(
        async (wavBlob: Blob, token: number, targetSession: string, targetDomain: string) => {
            const abort = new AbortController();
            sttAbortRef.current = abort;
            setRecordingStatus('transcribing');
            recordingStatusRef.current = 'transcribing';
            setAudioLevel(0);

            try {
                const form = new FormData();
                form.append('file', wavBlob, 'clip.wav');
                form.append('language', sttLanguageRef.current);

                const res = await apiFetch('/api/speech/transcribe', {
                    method: 'POST',
                    body: form,
                    signal: abort.signal,
                });

                // Ignore stale result if cancelled or chat/domain switched while transcribing
                if (
                    sttJobTokenRef.current !== token ||
                    activeSessionRef.current !== targetSession ||
                    activeDomainRef.current !== targetDomain
                ) {
                    return;
                }

                if (!res.ok) {
                    const err = await parseApiError(res, 'Voice transcription failed. Please try again.');
                    setSttError(err.message);
                    if (err.code === 'missing_model' || err.code === 'missing_runtime') {
                        void refreshCapabilities();
                    }
                    return;
                }

                const data = await res.json();
                const transcript = String(data?.text || '').trim();
                if (!transcript) {
                    setSttError('No speech was recognized in that clip. Please try again.');
                    return;
                }

                // Final staleness guard before inserting into the active draft
                if (
                    sttJobTokenRef.current !== token ||
                    activeSessionRef.current !== targetSession ||
                    activeDomainRef.current !== targetDomain
                ) {
                    return;
                }

                const cb = onTranscriptRef.current;
                onTranscriptRef.current = null;
                cb?.(transcript);
            } catch (err: unknown) {
                if (abort.signal.aborted || sttJobTokenRef.current !== token) {
                    return;
                }
                const message = err instanceof Error ? err.message : 'Voice transcription failed. Please try again.';
                setSttError(message);
            } finally {
                if (sttAbortRef.current === abort) {
                    sttAbortRef.current = null;
                }
                if (sttJobTokenRef.current === token) {
                    setRecordingStatus('idle');
                    recordingStatusRef.current = 'idle';
                    setElapsedSec(0);
                    onTranscriptRef.current = null;
                }
            }
        },
        [refreshCapabilities]
    );

    const stopRecording = useCallback(async () => {
        const rec = recorderRef.current;
        if (!rec || recordingStatusRef.current !== 'recording') {
            return;
        }
        const token = sttJobTokenRef.current;
        const targetSession = sttTargetSessionRef.current;
        const targetDomain = sttTargetDomainRef.current;

        recorderRef.current = null;
        const clip = rec.stop();

        if (clip.durationSec < 0.25) {
            setRecordingStatus('idle');
            recordingStatusRef.current = 'idle';
            setElapsedSec(0);
            setAudioLevel(0);
            onTranscriptRef.current = null;
            setSttError('Recording was too short. Speak clearly and press Stop when finished.');
            return;
        }
        if (clip.rms < 0.002 && clip.peak < 0.012) {
            setRecordingStatus('idle');
            recordingStatusRef.current = 'idle';
            setElapsedSec(0);
            setAudioLevel(0);
            onTranscriptRef.current = null;
            setSttError('No speech detected in that clip. Check that your microphone is unmuted and retry.');
            return;
        }

        await transcribeClip(clip.wavBlob, token, targetSession, targetDomain);
    }, [transcribeClip]);

    const startRecording = useCallback(
        async (onTranscript: (text: string) => void) => {
            if (recordingStatusRef.current !== 'idle') {
                return;
            }
            setSttError(null);

            // Starting recording immediately stops any active read-aloud playback
            stopPlayback();

            // Check capability readiness (refresh if unknown or previously missing)
            let caps = capabilities;
            if (!caps || !caps.stt.ready) {
                caps = await refreshCapabilities();
            }
            if (!caps) {
                setSttError('Cannot reach local speech service on port 8760. Typed chat remains available.');
                return;
            }
            if (!caps.stt.ready) {
                const detail = [caps.stt.reason, caps.stt.action].filter(Boolean).join(' ');
                setSttError(detail || 'Offline voice assets are not installed. Run scripts/setup_speech.ps1.');
                return;
            }

            const token = sttJobTokenRef.current + 1;
            sttJobTokenRef.current = token;
            onTranscriptRef.current = onTranscript;
            sttTargetSessionRef.current = activeSessionRef.current;
            sttTargetDomainRef.current = activeDomainRef.current;

            const recorder = new MicrophoneRecorder();
            recorderRef.current = recorder;

            try {
                await recorder.start(caps.stt.max_duration_sec || DEFAULT_MAX_DURATION_SEC, {
                    onTick: sec => {
                        if (sttJobTokenRef.current === token) {
                            setElapsedSec(sec);
                        }
                    },
                    onLevel: lvl => {
                        if (sttJobTokenRef.current === token) {
                            setAudioLevel(lvl);
                        }
                    },
                    onMaxDurationReached: () => {
                        if (sttJobTokenRef.current === token && recordingStatusRef.current === 'recording') {
                            void stopRecording();
                        }
                    },
                });
                if (sttJobTokenRef.current !== token) {
                    recorder.cancel();
                    return;
                }
                setElapsedSec(0);
                setRecordingStatus('recording');
                recordingStatusRef.current = 'recording';
            } catch (err) {
                recorder.cancel();
                recorderRef.current = null;
                onTranscriptRef.current = null;
                setRecordingStatus('idle');
                recordingStatusRef.current = 'idle';
                setSttError(mapMicErrorToMessage(err));
            }
        },
        [capabilities, refreshCapabilities, stopPlayback, stopRecording]
    );

    // ------------------------------------------------------------------
    // Read-aloud synthesis & segmented playback
    // ------------------------------------------------------------------
    const fetchSegmentAudioUrl = useCallback(
        async (segmentText: string, signal: AbortSignal): Promise<string> => {
            const lang = detectTextSpeechLang(segmentText);
            const res = await apiFetch('/api/speech/synthesize', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    text: segmentText,
                    language: lang === 'ur' ? 'ur' : 'auto',
                }),
                signal,
            });
            if (!res.ok) {
                const err = await parseApiError(res, 'Could not synthesize audio locally.');
                throw new Error(err.message);
            }
            const blob = await res.blob();
            const url = URL.createObjectURL(blob);
            objectUrlsRef.current.push(url);
            return url;
        },
        []
    );

    const playSegmentsFrom = useCallback(
        async (
            messageId: string,
            content: string,
            segments: string[],
            startIndex: number,
            preloadedFirstUrl?: string
        ) => {
            const token = playbackTokenRef.current + 1;
            playbackTokenRef.current = token;
            if (playbackAbortRef.current) {
                playbackAbortRef.current.abort();
            }
            const abort = new AbortController();
            playbackAbortRef.current = abort;

            setPlayback({ status: 'loading', messageId, error: null, canRetry: false });
            retryPayloadRef.current = { messageId, content, segments, segmentIndex: startIndex };

            try {
                let nextUrlPromise: Promise<string> | null = preloadedFirstUrl
                    ? Promise.resolve(preloadedFirstUrl)
                    : fetchSegmentAudioUrl(segments[startIndex], abort.signal);

                for (let idx = startIndex; idx < segments.length; idx++) {
                    if (playbackTokenRef.current !== token || abort.signal.aborted) {
                        return;
                    }

                    const audioUrl = await nextUrlPromise!;
                    if (playbackTokenRef.current !== token || abort.signal.aborted) {
                        return;
                    }

                    // Prefetch next segment on demand while current segment plays
                    if (idx + 1 < segments.length) {
                        nextUrlPromise = fetchSegmentAudioUrl(segments[idx + 1], abort.signal);
                    } else {
                        nextUrlPromise = null;
                    }

                    retryPayloadRef.current = {
                        messageId,
                        content,
                        segments,
                        segmentIndex: idx,
                        cachedBlobUrl: audioUrl,
                    };

                    const audio = new Audio(audioUrl);
                    audioElRef.current = audio;

                    setPlayback({ status: 'playing', messageId, error: null, canRetry: false });

                    await new Promise<void>((resolve, reject) => {
                        audio.onended = () => resolve();
                        audio.onerror = () => reject(new Error('Audio playback failed in the browser.'));
                        const playPromise = audio.play();
                        if (playPromise && typeof playPromise.then === 'function') {
                            playPromise.catch(playErr => {
                                reject(
                                    playErr instanceof Error
                                        ? new Error(`Browser blocked or failed audio playback (${playErr.name}). Click Retry.`)
                                        : new Error('Browser audio playback failed. Click Retry.')
                                );
                            });
                        }
                    });
                }

                if (playbackTokenRef.current === token) {
                    stopPlayback();
                }
            } catch (err: unknown) {
                if (abort.signal.aborted || playbackTokenRef.current !== token) {
                    return;
                }
                const message = err instanceof Error ? err.message : 'Read-aloud failed. Click Retry to try again.';
                setPlayback({
                    status: 'error',
                    messageId,
                    error: message,
                    canRetry: true,
                });
            }
        },
        [fetchSegmentAudioUrl, stopPlayback]
    );

    const readAloud = useCallback(
        async (messageId: string, content: string) => {
            // Stop any active playback first (one playback at a time)
            const wasSameAndActive =
                playback.messageId === messageId &&
                (playback.status === 'loading' || playback.status === 'playing');
            stopPlayback();
            if (wasSameAndActive) {
                return;
            }

            const segments = segmentTextForSpeech(content, 200, 450);
            if (segments.length === 0) {
                setPlayback({
                    status: 'error',
                    messageId,
                    error: 'There is no readable text in this response.',
                    canRetry: false,
                });
                return;
            }

            await playSegmentsFrom(messageId, content, segments, 0);
        },
        [playback.messageId, playback.status, playSegmentsFrom, stopPlayback]
    );

    const retryPlayback = useCallback(async () => {
        const saved = retryPayloadRef.current;
        if (!saved) return;
        const segments = saved.segments || segmentTextForSpeech(saved.content, 200, 450);
        if (segments.length === 0) return;
        await playSegmentsFrom(
            saved.messageId,
            saved.content,
            segments,
            saved.segmentIndex ?? 0,
            saved.cachedBlobUrl
        );
    }, [playSegmentsFrom]);

    // ------------------------------------------------------------------
    // Hands-free Voice Mode (VAD + auto-send + streaming sentence TTS)
    // ------------------------------------------------------------------
    const clearVoiceModeResources = useCallback((stopChatGen: boolean = false) => {
        voiceTurnTokenRef.current += 1;
        if (voiceRearmTimerRef.current !== null) {
            clearTimeout(voiceRearmTimerRef.current);
            voiceRearmTimerRef.current = null;
        }
        if (voiceRecorderRef.current) {
            voiceRecorderRef.current.cancel();
            voiceRecorderRef.current = null;
        }
        if (voiceSttAbortRef.current) {
            voiceSttAbortRef.current.abort();
            voiceSttAbortRef.current = null;
        }
        streamBufferRef.current = '';
        streamQueueRef.current = [];
        streamDoneRef.current = true;
        streamConsumerActiveRef.current = false;
        if (streamWakeResolveRef.current) {
            const wake = streamWakeResolveRef.current;
            streamWakeResolveRef.current = null;
            wake();
        }
        stopPlayback();
        if (stopChatGen) {
            handleStopGenerationRef.current();
        }
        setElapsedSec(0);
        setAudioLevel(0);
        setVoiceSpeechDetected(false);
    }, [stopPlayback]);

    const exitVoiceMode = useCallback(() => {
        clearVoiceModeResources(true);
        consecutiveSilentTurnsRef.current = 0;
        setVoiceModeError(null);
        updateVoiceModeState('off');
    }, [clearVoiceModeResources, updateVoiceModeState]);

    const pauseVoiceMode = useCallback(() => {
        clearVoiceModeResources(true);
        setVoiceModeError(null);
        updateVoiceModeState('paused');
    }, [clearVoiceModeResources, updateVoiceModeState]);

    // Forward ref so mutually-recursive turn functions stay clean
    const beginVoiceListeningRef = useRef<(token: number) => Promise<void>>(async () => {});

    const wakeStreamConsumer = useCallback(() => {
        if (streamWakeResolveRef.current) {
            const wake = streamWakeResolveRef.current;
            streamWakeResolveRef.current = null;
            wake();
        }
    }, []);

    const runStreamingTtsConsumer = useCallback(
        async (turnToken: number, messageId: string) => {
            if (streamConsumerActiveRef.current) return;
            streamConsumerActiveRef.current = true;

            const playbackToken = playbackTokenRef.current + 1;
            playbackTokenRef.current = playbackToken;
            if (playbackAbortRef.current) {
                playbackAbortRef.current.abort();
            }
            const abort = new AbortController();
            playbackAbortRef.current = abort;

            let prefetchedUrlPromise: Promise<string> | null = null;
            let playedAny = false;

            try {
                while (voiceTurnTokenRef.current === turnToken && !abort.signal.aborted) {
                    if (streamQueueRef.current.length === 0) {
                        if (streamDoneRef.current) {
                            break;
                        }
                        await new Promise<void>(resolve => {
                            streamWakeResolveRef.current = resolve;
                        });
                        continue;
                    }

                    const segment = streamQueueRef.current.shift()!;
                    const currentUrlPromise =
                        prefetchedUrlPromise ?? fetchSegmentAudioUrl(segment, abort.signal);
                    prefetchedUrlPromise = null;

                    const audioUrl = await currentUrlPromise;
                    if (voiceTurnTokenRef.current !== turnToken || abort.signal.aborted) {
                        return;
                    }

                    // Prefetch next queued segment while current segment plays
                    if (streamQueueRef.current.length > 0) {
                        prefetchedUrlPromise = fetchSegmentAudioUrl(streamQueueRef.current[0], abort.signal);
                    }

                    if (voiceModeStateRef.current !== 'speaking') {
                        updateVoiceModeState('speaking');
                    }
                    setPlayback({ status: 'playing', messageId, error: null, canRetry: false });

                    const audio = new Audio(audioUrl);
                    audioElRef.current = audio;
                    playedAny = true;

                    await new Promise<void>((resolve, reject) => {
                        audio.onended = () => resolve();
                        audio.onerror = () => reject(new Error('Audio playback failed in the browser.'));
                        const p = audio.play();
                        if (p && typeof p.then === 'function') {
                            p.catch(err =>
                                reject(
                                    err instanceof Error
                                        ? new Error(`Audio playback blocked (${err.name}). Tap Retry.`)
                                        : new Error('Audio playback failed.')
                                )
                            );
                        }
                    });
                }

                if (voiceTurnTokenRef.current === turnToken) {
                    stopPlayback();
                    if (playedAny || streamDoneRef.current) {
                        // Auto-rearm next listening turn after a short pause to avoid room echo
                        voiceRearmTimerRef.current = setTimeout(() => {
                            voiceRearmTimerRef.current = null;
                            if (voiceTurnTokenRef.current === turnToken) {
                                void beginVoiceListeningRef.current(turnToken);
                            }
                        }, 400);
                    }
                }
            } catch (err: unknown) {
                if (abort.signal.aborted || voiceTurnTokenRef.current !== turnToken) {
                    return;
                }
                const message = err instanceof Error ? err.message : 'Voice playback failed.';
                stopPlayback();
                setVoiceModeError(message);
                updateVoiceModeState('error');
            } finally {
                streamConsumerActiveRef.current = false;
            }
        },
        [fetchSegmentAudioUrl, stopPlayback, updateVoiceModeState]
    );

    const finishVoiceListening = useCallback(
        async (turnToken: number) => {
            const rec = voiceRecorderRef.current;
            if (!rec || voiceTurnTokenRef.current !== turnToken || voiceModeStateRef.current !== 'listening') {
                return;
            }
            voiceRecorderRef.current = null;
            const clip = rec.stop();
            setAudioLevel(0);
            setVoiceSpeechDetected(false);

            if (clip.durationSec < 0.25 || (clip.rms < 0.002 && clip.peak < 0.012)) {
                consecutiveSilentTurnsRef.current += 1;
                if (consecutiveSilentTurnsRef.current >= 2) {
                    updateVoiceModeState('paused');
                    return;
                }
                voiceRearmTimerRef.current = setTimeout(() => {
                    voiceRearmTimerRef.current = null;
                    if (voiceTurnTokenRef.current === turnToken) {
                        void beginVoiceListeningRef.current(turnToken);
                    }
                }, 250);
                return;
            }

            consecutiveSilentTurnsRef.current = 0;
            updateVoiceModeState('transcribing');

            const abort = new AbortController();
            voiceSttAbortRef.current = abort;

            try {
                const form = new FormData();
                form.append('file', clip.wavBlob, 'clip.wav');
                form.append('language', sttLanguageRef.current);

                const res = await apiFetch('/api/speech/transcribe', {
                    method: 'POST',
                    body: form,
                    signal: abort.signal,
                });

                if (voiceTurnTokenRef.current !== turnToken) {
                    return;
                }

                if (!res.ok) {
                    const err = await parseApiError(res, 'Voice transcription failed.');
                    if (err.code === 'silent_audio') {
                        consecutiveSilentTurnsRef.current += 1;
                        if (consecutiveSilentTurnsRef.current >= 2) {
                            updateVoiceModeState('paused');
                        } else {
                            void beginVoiceListeningRef.current(turnToken);
                        }
                        return;
                    }
                    setVoiceModeError(err.message);
                    updateVoiceModeState('error');
                    return;
                }

                const data = await res.json();
                const transcript = String(data?.text || '').trim();
                if (!transcript) {
                    void beginVoiceListeningRef.current(turnToken);
                    return;
                }

                if (voiceTurnTokenRef.current !== turnToken) {
                    return;
                }

                // Auto-send into the active ChatContext session with streaming TTS hooks
                updateVoiceModeState('thinking');
                streamBufferRef.current = '';
                streamQueueRef.current = [];
                streamDoneRef.current = false;

                await handleSendRef.current(transcript, {
                    voiceMode: true,
                    onStreamDelta: (delta, _full, msgId) => {
                        if (voiceTurnTokenRef.current !== turnToken) return;
                        streamBufferRef.current += delta;
                        const { ready, remainder } = extractReadySpeechSentences(streamBufferRef.current, false);
                        streamBufferRef.current = remainder;
                        if (ready.length > 0) {
                            streamQueueRef.current.push(...ready);
                            if (!streamConsumerActiveRef.current) {
                                void runStreamingTtsConsumer(turnToken, msgId);
                            } else {
                                wakeStreamConsumer();
                            }
                        }
                    },
                    onStreamComplete: finalMsg => {
                        if (voiceTurnTokenRef.current !== turnToken) return;
                        const { ready } = extractReadySpeechSentences(streamBufferRef.current, true);
                        streamBufferRef.current = '';
                        if (ready.length > 0) {
                            streamQueueRef.current.push(...ready);
                        }
                        streamDoneRef.current = true;
                        if (streamQueueRef.current.length > 0 && !streamConsumerActiveRef.current) {
                            void runStreamingTtsConsumer(turnToken, finalMsg.id);
                        } else if (streamConsumerActiveRef.current) {
                            wakeStreamConsumer();
                        } else {
                            // No speakable text in response: re-arm listening
                            voiceRearmTimerRef.current = setTimeout(() => {
                                voiceRearmTimerRef.current = null;
                                if (voiceTurnTokenRef.current === turnToken) {
                                    void beginVoiceListeningRef.current(turnToken);
                                }
                            }, 400);
                        }
                    },
                    onStreamError: errMessage => {
                        if (voiceTurnTokenRef.current !== turnToken) return;
                        streamDoneRef.current = true;
                        wakeStreamConsumer();
                        setVoiceModeError(errMessage);
                        updateVoiceModeState('error');
                    },
                });
            } catch (err: unknown) {
                if (abort.signal.aborted || voiceTurnTokenRef.current !== turnToken) {
                    return;
                }
                const message = err instanceof Error ? err.message : 'Voice transcription failed.';
                setVoiceModeError(message);
                updateVoiceModeState('error');
            } finally {
                if (voiceSttAbortRef.current === abort) {
                    voiceSttAbortRef.current = null;
                }
            }
        },
        [runStreamingTtsConsumer, updateVoiceModeState, wakeStreamConsumer]
    );

    const beginVoiceListening = useCallback(
        async (turnToken: number) => {
            if (voiceTurnTokenRef.current !== turnToken) return;
            stopPlayback();
            setVoiceModeError(null);
            setElapsedSec(0);
            setAudioLevel(0);
            setVoiceSpeechDetected(false);

            const recorder = new MicrophoneRecorder();
            voiceRecorderRef.current = recorder;

            try {
                await recorder.start(capabilities?.stt?.max_duration_sec || DEFAULT_MAX_DURATION_SEC, {
                    onTick: sec => {
                        if (voiceTurnTokenRef.current === turnToken) {
                            setElapsedSec(sec);
                        }
                    },
                    onLevel: lvl => {
                        if (voiceTurnTokenRef.current === turnToken) {
                            setAudioLevel(lvl);
                        }
                    },
                    onMaxDurationReached: () => {
                        if (voiceTurnTokenRef.current === turnToken && voiceModeStateRef.current === 'listening') {
                            void finishVoiceListening(turnToken);
                        }
                    },
                    vad: {
                        enabled: true,
                        calibrationMs: 350,
                        minThreshold: 0.015,
                        noiseMultiplier: 2.4,
                        minSpeechMs: 300,
                        endSilenceMs: 1300,
                        noSpeechTimeoutMs: 7000,
                    },
                    onSpeechStart: () => {
                        if (voiceTurnTokenRef.current === turnToken) {
                            consecutiveSilentTurnsRef.current = 0;
                            setVoiceSpeechDetected(true);
                        }
                    },
                    onSpeechEnd: () => {
                        if (voiceTurnTokenRef.current === turnToken && voiceModeStateRef.current === 'listening') {
                            void finishVoiceListening(turnToken);
                        }
                    },
                    onNoSpeech: () => {
                        if (voiceTurnTokenRef.current !== turnToken || voiceModeStateRef.current !== 'listening') {
                            return;
                        }
                        if (voiceRecorderRef.current === recorder) {
                            recorder.cancel();
                            voiceRecorderRef.current = null;
                        }
                        setAudioLevel(0);
                        setVoiceSpeechDetected(false);
                        consecutiveSilentTurnsRef.current += 1;
                        if (consecutiveSilentTurnsRef.current >= 2) {
                            updateVoiceModeState('paused');
                        } else {
                            voiceRearmTimerRef.current = setTimeout(() => {
                                voiceRearmTimerRef.current = null;
                                if (voiceTurnTokenRef.current === turnToken) {
                                    void beginVoiceListeningRef.current(turnToken);
                                }
                            }, 250);
                        }
                    },
                });

                if (voiceTurnTokenRef.current !== turnToken) {
                    recorder.cancel();
                    return;
                }
                updateVoiceModeState('listening');
            } catch (err) {
                recorder.cancel();
                if (voiceRecorderRef.current === recorder) {
                    voiceRecorderRef.current = null;
                }
                setVoiceModeError(mapMicErrorToMessage(err));
                updateVoiceModeState('error');
            }
        },
        [capabilities, finishVoiceListening, stopPlayback, updateVoiceModeState]
    );

    useEffect(() => {
        beginVoiceListeningRef.current = beginVoiceListening;
    }, [beginVoiceListening]);

    const enterVoiceMode = useCallback(async () => {
        if (voiceModeStateRef.current !== 'off') return;

        // Cancel any active single-shot dictation or read-aloud first
        if (recordingStatusRef.current !== 'idle') {
            cancelRecording();
        }
        clearVoiceModeResources(false);
        consecutiveSilentTurnsRef.current = 0;
        setVoiceModeError(null);

        const token = voiceTurnTokenRef.current;

        let caps = capabilities;
        if (!caps || !caps.stt.ready || !caps.tts.ready) {
            caps = await refreshCapabilities();
        }
        if (voiceTurnTokenRef.current !== token) return;

        if (!caps) {
            setVoiceModeError('Cannot reach local speech service on port 8760. Typed chat remains available.');
            updateVoiceModeState('error');
            return;
        }
        if (!caps.stt.ready) {
            const detail = [caps.stt.reason, caps.stt.action].filter(Boolean).join(' ');
            setVoiceModeError(detail || 'Offline speech recognition is not installed. Run scripts/setup_speech.ps1.');
            updateVoiceModeState('error');
            return;
        }
        if (!caps.tts.ready) {
            const detail = [caps.tts.reason, caps.tts.action].filter(Boolean).join(' ');
            setVoiceModeError(detail || 'No local read-aloud voice is available.');
            updateVoiceModeState('error');
            return;
        }

        updateVoiceModeState('warming');
        try {
            const warmAbort = new AbortController();
            const warmTimeout = setTimeout(() => warmAbort.abort(), 10_000);
            try {
                await apiFetch('/api/speech/warmup', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ language: sttLanguageRef.current }),
                    signal: warmAbort.signal,
                });
            } finally {
                clearTimeout(warmTimeout);
            }
        } catch {
            // Non-fatal: workers still lazy-start on first request
        }

        if (voiceTurnTokenRef.current !== token) return;
        await beginVoiceListening(token);
    }, [beginVoiceListening, cancelRecording, capabilities, clearVoiceModeResources, refreshCapabilities, updateVoiceModeState]);

    const resumeVoiceMode = useCallback(async () => {
        clearVoiceModeResources(false);
        consecutiveSilentTurnsRef.current = 0;
        setVoiceModeError(null);
        const token = voiceTurnTokenRef.current;
        await beginVoiceListening(token);
    }, [beginVoiceListening, clearVoiceModeResources]);

    const sendVoiceTurnNow = useCallback(async () => {
        if (voiceModeStateRef.current !== 'listening') return;
        await finishVoiceListening(voiceTurnTokenRef.current);
    }, [finishVoiceListening]);

    const interruptAndListen = useCallback(async () => {
        clearVoiceModeResources(true);
        consecutiveSilentTurnsRef.current = 0;
        setVoiceModeError(null);
        const token = voiceTurnTokenRef.current;
        await beginVoiceListening(token);
    }, [beginVoiceListening, clearVoiceModeResources]);

    // Exit Voice Mode cleanly on session, domain, or mode switch
    useEffect(() => {
        if (voiceModeStateRef.current !== 'off') {
            exitVoiceMode();
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [sessionId, user.domain, appMode]);

    // Clean up Voice Mode resources on unmount
    useEffect(() => {
        return () => {
            voiceRecorderRef.current?.cancel();
            voiceSttAbortRef.current?.abort();
            if (voiceRearmTimerRef.current !== null) {
                clearTimeout(voiceRearmTimerRef.current);
            }
        };
    }, []);

    return (
        <SpeechContext.Provider
            value={{
                capabilities,
                isLoadingCapabilities,
                refreshCapabilities,
                updateSpeechConfig,
                recordingStatus,
                elapsedSec,
                maxDurationSec,
                audioLevel,
                sttLanguage,
                setSttLanguage,
                sttError,
                clearSttError: () => setSttError(null),
                startRecording,
                stopRecording,
                cancelRecording,
                playback,
                readAloud,
                retryPlayback,
                stopPlayback,
                voiceModeState,
                voiceModeError,
                voiceSpeechDetected,
                enterVoiceMode,
                exitVoiceMode,
                pauseVoiceMode,
                resumeVoiceMode,
                sendVoiceTurnNow,
                interruptAndListen,
            }}
        >
            {children}
        </SpeechContext.Provider>
    );
}

export function useSpeech(): SpeechContextType {
    const ctx = useContext(SpeechContext);
    if (!ctx) {
        throw new Error('useSpeech must be used within a SpeechProvider');
    }
    return ctx;
}

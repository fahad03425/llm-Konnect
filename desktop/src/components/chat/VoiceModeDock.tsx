import React, { useEffect } from 'react';
import {
    Headphones,
    Mic,
    Pause,
    Play,
    Send,
    Square,
    X,
    Loader2,
    Volume2,
    AlertCircle,
    RotateCcw,
    Settings,
} from 'lucide-react';
import { useSpeech, type SpeechLanguage } from '../../context/SpeechContext';
import { useUser } from '../../context/UserContext';

interface VoiceModeDockProps {
    variant?: 'lite' | 'pro';
}

const LANG_OPTIONS: { value: SpeechLanguage; label: string; title: string }[] = [
    { value: 'auto', label: 'Auto', title: 'Auto-detect English or Urdu' },
    { value: 'en', label: 'EN', title: 'English' },
    { value: 'ur', label: 'UR', title: 'Urdu (Roman Urdu)' },
];

function formatSeconds(sec: number): string {
    const total = Math.max(0, Math.floor(sec));
    const mins = Math.floor(total / 60);
    const rem = total % 60;
    return `${mins}:${rem.toString().padStart(2, '0')}`;
}

export const VoiceModeDock: React.FC<VoiceModeDockProps> = ({ variant = 'lite' }) => {
    const { openSettings } = useUser();
    const {
        voiceModeState,
        voiceModeError,
        voiceSpeechDetected,
        elapsedSec,
        maxDurationSec,
        audioLevel,
        sttLanguage,
        setSttLanguage,
        capabilities,
        sendVoiceTurnNow,
        pauseVoiceMode,
        resumeVoiceMode,
        interruptAndListen,
        exitVoiceMode,
    } = useSpeech();

    // Keyboard shortcuts while Voice Mode is open:
    // Space: Send now (while listening) or Interrupt & listen (while speaking/paused)
    // Esc: Pause current turn, or exit if already paused/error
    useEffect(() => {
        if (voiceModeState === 'off') return;

        const onKeyDown = (e: KeyboardEvent) => {
            const target = e.target as HTMLElement | null;
            if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) {
                return;
            }
            if (e.code === 'Space') {
                e.preventDefault();
                if (voiceModeState === 'listening') {
                    void sendVoiceTurnNow();
                } else if (voiceModeState === 'speaking' || voiceModeState === 'thinking') {
                    void interruptAndListen();
                } else if (voiceModeState === 'paused' || voiceModeState === 'error') {
                    void resumeVoiceMode();
                }
            } else if (e.key === 'Escape') {
                e.preventDefault();
                if (voiceModeState === 'paused' || voiceModeState === 'error' || voiceModeState === 'warming') {
                    exitVoiceMode();
                } else {
                    pauseVoiceMode();
                }
            }
        };

        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, [
        voiceModeState,
        sendVoiceTurnNow,
        interruptAndListen,
        resumeVoiceMode,
        pauseVoiceMode,
        exitVoiceMode,
    ]);

    if (voiceModeState === 'off') {
        return null;
    }

    const cycleLanguage = () => {
        const idx = LANG_OPTIONS.findIndex(o => o.value === sttLanguage);
        const next = LANG_OPTIONS[(idx + 1) % LANG_OPTIONS.length];
        setSttLanguage(next.value);
    };

    const currentLangMeta = LANG_OPTIONS.find(o => o.value === sttLanguage) || LANG_OPTIONS[0];
    const orbScale = voiceModeState === 'listening' ? 1 + Math.min(0.28, audioLevel * 0.35) : 1;
    const assetsMissing = Boolean(capabilities && (!capabilities.stt.ready || !capabilities.tts.ready));

    let statusTitle = 'Voice Mode';
    let statusHint = '';

    switch (voiceModeState) {
        case 'warming':
            statusTitle = 'Preparing offline voice engines…';
            statusHint = 'Warming local speech workers for faster response';
            break;
        case 'listening':
            statusTitle = voiceSpeechDetected
                ? `Listening… (${formatSeconds(elapsedSec)} / ${formatSeconds(maxDurationSec)})`
                : 'Listening… speak in English or Urdu';
            statusHint = voiceSpeechDetected
                ? 'Stops automatically when you pause — or press Space to send now'
                : 'Auto-detects when you finish speaking';
            break;
        case 'transcribing':
            statusTitle = 'Understanding your question…';
            statusHint = 'Transcribing speech locally';
            break;
        case 'thinking':
            statusTitle = 'Checking your data…';
            statusHint = 'Computing answer from your connected sources';
            break;
        case 'speaking':
            statusTitle = 'Speaking answer…';
            statusHint = 'Full figures & tables are visible above · Press Space to interrupt';
            break;
        case 'paused':
            statusTitle = 'Voice Mode paused';
            statusHint = 'Tap the mic orb or press Space when ready to ask';
            break;
        case 'error':
            statusTitle = 'Voice Mode needs attention';
            statusHint = voiceModeError || 'Could not complete that voice turn.';
            break;
    }

    const handleOrbClick = () => {
        if (voiceModeState === 'listening') {
            void sendVoiceTurnNow();
        } else if (voiceModeState === 'speaking' || voiceModeState === 'thinking') {
            void interruptAndListen();
        } else if (voiceModeState === 'paused' || voiceModeState === 'error') {
            void resumeVoiceMode();
        }
    };

    return (
        <div
            className={`voice-mode-dock voice-mode-dock--${variant} is-${voiceModeState}`}
            role="region"
            aria-label="Hands-free Voice Mode"
        >
            <div className="voice-mode-dock-header">
                <div className="voice-mode-dock-badge">
                    <Headphones size={14} />
                    <span>Voice Mode</span>
                </div>

                <div className="voice-mode-dock-header-actions">
                    <button
                        type="button"
                        className="voice-lang-btn"
                        onClick={cycleLanguage}
                        disabled={voiceModeState === 'transcribing' || voiceModeState === 'warming'}
                        title={`Voice language: ${currentLangMeta.title}. Click to switch (Auto / EN / UR).`}
                    >
                        {currentLangMeta.label}
                    </button>

                    <button
                        type="button"
                        className="voice-mode-close-btn"
                        onClick={exitVoiceMode}
                        title="Exit Voice Mode (Esc)"
                        aria-label="Exit Voice Mode"
                    >
                        <X size={15} />
                        <span>Exit</span>
                    </button>
                </div>
            </div>

            <div className="voice-mode-dock-body">
                <button
                    type="button"
                    className={`voice-mode-orb is-${voiceModeState}`}
                    onClick={handleOrbClick}
                    disabled={voiceModeState === 'warming' || voiceModeState === 'transcribing'}
                    style={{ transform: `scale(${orbScale.toFixed(3)})` }}
                    title={
                        voiceModeState === 'listening'
                            ? 'Tap to send now'
                            : voiceModeState === 'speaking'
                            ? 'Tap to interrupt and ask'
                            : 'Tap to speak'
                    }
                    aria-label={statusTitle}
                >
                    {voiceModeState === 'warming' || voiceModeState === 'transcribing' || voiceModeState === 'thinking' ? (
                        <Loader2 size={24} className="animate-spin" />
                    ) : voiceModeState === 'speaking' ? (
                        <Volume2 size={24} />
                    ) : voiceModeState === 'error' ? (
                        <AlertCircle size={24} />
                    ) : (
                        <Mic size={24} />
                    )}
                </button>

                <div className="voice-mode-status" aria-live="polite">
                    <div className="voice-mode-status-title">{statusTitle}</div>
                    <div className="voice-mode-status-hint">{statusHint}</div>
                </div>

                <div className="voice-mode-dock-controls">
                    {voiceModeState === 'listening' && (
                        <>
                            <button
                                type="button"
                                className="voice-mode-btn voice-mode-btn--primary"
                                onClick={() => void sendVoiceTurnNow()}
                                title="Send recording now (Space)"
                            >
                                <Send size={13} />
                                <span>Send Now</span>
                            </button>
                            <button
                                type="button"
                                className="voice-mode-btn"
                                onClick={pauseVoiceMode}
                                title="Pause listening (Esc)"
                            >
                                <Pause size={13} />
                                <span>Pause</span>
                            </button>
                        </>
                    )}

                    {(voiceModeState === 'transcribing' || voiceModeState === 'thinking') && (
                        <button
                            type="button"
                            className="voice-mode-btn voice-mode-btn--danger"
                            onClick={pauseVoiceMode}
                            title="Stop current turn (Esc)"
                        >
                            <Square size={12} fill="currentColor" />
                            <span>Stop</span>
                        </button>
                    )}

                    {voiceModeState === 'speaking' && (
                        <>
                            <button
                                type="button"
                                className="voice-mode-btn voice-mode-btn--primary"
                                onClick={() => void interruptAndListen()}
                                title="Interrupt playback and speak (Space)"
                            >
                                <Mic size={13} />
                                <span>Interrupt &amp; Ask</span>
                            </button>
                            <button
                                type="button"
                                className="voice-mode-btn"
                                onClick={pauseVoiceMode}
                                title="Stop speaking and pause (Esc)"
                            >
                                <Pause size={13} />
                                <span>Pause</span>
                            </button>
                        </>
                    )}

                    {voiceModeState === 'paused' && (
                        <button
                            type="button"
                            className="voice-mode-btn voice-mode-btn--primary"
                            onClick={() => void resumeVoiceMode()}
                            title="Start listening (Space)"
                        >
                            <Play size={13} />
                            <span>Tap to Speak</span>
                        </button>
                    )}

                    {voiceModeState === 'error' && (
                        <>
                            <button
                                type="button"
                                className="voice-mode-btn voice-mode-btn--primary"
                                onClick={() => void resumeVoiceMode()}
                            >
                                <RotateCcw size={13} />
                                <span>Retry</span>
                            </button>
                            {assetsMissing && (
                                <button
                                    type="button"
                                    className="voice-mode-btn"
                                    onClick={() => {
                                        exitVoiceMode();
                                        openSettings();
                                    }}
                                >
                                    <Settings size={13} />
                                    <span>Voice Settings</span>
                                </button>
                            )}
                        </>
                    )}
                </div>
            </div>
        </div>
    );
};

export default VoiceModeDock;

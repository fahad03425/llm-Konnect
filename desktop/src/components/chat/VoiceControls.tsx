import React from 'react';
import { Mic, Square, X, Loader2, AlertCircle, Headphones } from 'lucide-react';
import { useSpeech, type SpeechLanguage } from '../../context/SpeechContext';

interface VoiceRecordControlsProps {
    onStartRequest: () => void;
    disabled?: boolean;
    variant?: 'pro' | 'lite';
}

function formatSeconds(sec: number): string {
    const total = Math.max(0, Math.floor(sec));
    const mins = Math.floor(total / 60);
    const rem = total % 60;
    return `${mins}:${rem.toString().padStart(2, '0')}`;
}

const LANG_OPTIONS: { value: SpeechLanguage; label: string; title: string }[] = [
    { value: 'auto', label: 'Auto', title: 'Auto-detect English or Urdu (Urdu outputs in Roman Urdu)' },
    { value: 'en', label: 'EN', title: 'English transcription' },
    { value: 'ur', label: 'UR', title: 'Urdu transcription (outputs in Roman Urdu)' },
];

export const VoiceRecordControls: React.FC<VoiceRecordControlsProps> = ({
    onStartRequest,
    disabled = false,
    variant = 'pro',
}) => {
    const {
        capabilities,
        recordingStatus,
        elapsedSec,
        maxDurationSec,
        sttLanguage,
        setSttLanguage,
        stopRecording,
        cancelRecording,
        enterVoiceMode,
    } = useSpeech();

    const sttMissing = capabilities !== null && !capabilities.stt.ready;

    const cycleLanguage = () => {
        const idx = LANG_OPTIONS.findIndex(o => o.value === sttLanguage);
        const next = LANG_OPTIONS[(idx + 1) % LANG_OPTIONS.length];
        setSttLanguage(next.value);
    };

    const currentLangMeta = LANG_OPTIONS.find(o => o.value === sttLanguage) || LANG_OPTIONS[0];

    if (recordingStatus === 'recording') {
        return (
            <div className={`voice-controls voice-controls--${variant} is-recording`} role="group" aria-label="Voice recording active">
                <span className="voice-rec-pill" aria-live="polite">
                    <span className="voice-rec-dot" />
                    <span className="voice-rec-timer">
                        {formatSeconds(elapsedSec)} / {formatSeconds(maxDurationSec)}
                    </span>
                </span>
                <button
                    type="button"
                    className="voice-action-btn voice-stop-btn"
                    onClick={() => void stopRecording()}
                    title="Stop recording and transcribe"
                    aria-label="Stop recording and transcribe"
                >
                    <Square size={12} fill="currentColor" />
                    <span>Stop</span>
                </button>
                <button
                    type="button"
                    className="voice-action-btn voice-cancel-btn"
                    onClick={cancelRecording}
                    title="Cancel and discard recording"
                    aria-label="Cancel and discard recording"
                >
                    <X size={14} />
                    <span>Cancel</span>
                </button>
            </div>
        );
    }

    if (recordingStatus === 'transcribing') {
        return (
            <div className={`voice-controls voice-controls--${variant} is-transcribing`} role="group" aria-label="Transcribing voice clip">
                <span className="voice-transcribing-pill" aria-live="polite">
                    <Loader2 size={13} className="animate-spin" />
                    <span>Transcribing…</span>
                </span>
                <button
                    type="button"
                    className="voice-action-btn voice-cancel-btn"
                    onClick={cancelRecording}
                    title="Cancel transcription"
                    aria-label="Cancel transcription"
                >
                    <X size={14} />
                    <span>Cancel</span>
                </button>
            </div>
        );
    }

    return (
        <div className={`voice-controls voice-controls--${variant}`}>
            <button
                type="button"
                className="voice-lang-btn"
                onClick={cycleLanguage}
                disabled={disabled}
                title={`Voice language: ${currentLangMeta.title}. Click to switch (Auto / EN / UR).`}
                aria-label={`Voice language ${currentLangMeta.label}. Activate to switch.`}
            >
                {currentLangMeta.label}
            </button>
            <button
                type="button"
                className={`voice-record-btn ${sttMissing ? 'is-unconfigured' : ''}`}
                onClick={onStartRequest}
                disabled={disabled}
                title={
                    sttMissing
                        ? capabilities?.stt.reason || 'Offline voice setup required — click for details'
                        : `Record voice question (${currentLangMeta.title}, up to ${Math.round(maxDurationSec)}s)`
                }
                aria-label="Record voice input"
            >
                <Mic size={16} />
            </button>
            <button
                type="button"
                className={`voice-mode-trigger-btn ${sttMissing ? 'is-unconfigured' : ''}`}
                onClick={() => void enterVoiceMode()}
                disabled={disabled}
                title="Hands-free Voice Mode (talk in English or Urdu and hear answers automatically)"
                aria-label="Start hands-free Voice Mode"
            >
                <Headphones size={15} />
                <span>Voice</span>
            </button>
        </div>
    );
};

export const VoiceStatusBanner: React.FC<{ variant?: 'pro' | 'lite' }> = ({ variant = 'pro' }) => {
    const { sttError, clearSttError } = useSpeech();
    if (!sttError) return null;

    return (
        <div className={`voice-error-banner voice-error-banner--${variant}`} role="alert">
            <AlertCircle size={15} className="voice-error-icon" />
            <span className="voice-error-text">{sttError}</span>
            <button
                type="button"
                className="voice-error-dismiss"
                onClick={clearSttError}
                title="Dismiss notice"
                aria-label="Dismiss voice notice"
            >
                <X size={13} />
            </button>
        </div>
    );
};

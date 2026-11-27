import React, { useState } from 'react';
import { Mic, Volume2, RefreshCw, CheckCircle2, AlertCircle } from 'lucide-react';
import { useSpeech, type SpeechLanguage, type SpeechModelId } from '../../context/SpeechContext';
import { AdvancedSection } from './AdvancedSection';

export const SpeechSettings: React.FC = () => {
    const {
        capabilities,
        isLoadingCapabilities,
        refreshCapabilities,
        updateSpeechConfig,
    } = useSpeech();
    const [saving, setSaving] = useState(false);

    const stt = capabilities?.stt;
    const tts = capabilities?.tts;

    const handleModelChange = async (modelId: SpeechModelId) => {
        setSaving(true);
        try {
            await updateSpeechConfig({ stt_model: modelId });
        } finally {
            setSaving(false);
        }
    };

    const handleLanguageChange = async (lang: SpeechLanguage) => {
        setSaving(true);
        try {
            await updateSpeechConfig({ stt_language: lang });
        } finally {
            setSaving(false);
        }
    };

    const handleVoiceChange = async (voice: string) => {
        setSaving(true);
        try {
            await updateSpeechConfig({ tts_voice: voice });
        } finally {
            setSaving(false);
        }
    };

    const handleUrduVoiceChange = async (voiceUr: string) => {
        setSaving(true);
        try {
            await updateSpeechConfig({ tts_voice_ur: voiceUr });
        } finally {
            setSaving(false);
        }
    };

    return (
        <div className="settings-section" style={{ gap: '1.1rem' }}>
            <div className="settings-section-header">
                <span className="settings-section-title">Voice &amp; Read-Aloud</span>
                <button
                    type="button"
                    className="settings-refresh-btn"
                    onClick={() => void refreshCapabilities()}
                    disabled={isLoadingCapabilities}
                    title="Re-check installed offline voice files"
                >
                    <RefreshCw size={12} className={isLoadingCapabilities ? 'spin' : ''} />
                    <span>Refresh</span>
                </button>
            </div>

            <div className="speech-settings-grid">
                {/* Voice Typing (Simple) */}
                <div className="speech-settings-card">
                    <div className="speech-settings-row">
                        <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                            <Mic size={14} />
                            Voice Typing
                        </strong>
                        {stt?.ready ? (
                            <span className="speech-badge speech-badge--ok">
                                <CheckCircle2 size={12} /> Ready
                            </span>
                        ) : (
                            <span className="speech-badge speech-badge--warn">
                                <AlertCircle size={12} /> Setup needed
                            </span>
                        )}
                    </div>

                    {!stt?.ready && stt?.reason && (
                        <p className="speech-settings-hint">
                            {stt.reason} {stt.action}
                        </p>
                    )}

                    <div className="settings-form-group" style={{ marginTop: 10 }}>
                        <label className="settings-label">Spoken Language</label>
                        <select
                            className="settings-input"
                            value={stt?.selected_language || 'auto'}
                            disabled={saving}
                            onChange={e => void handleLanguageChange(e.target.value as SpeechLanguage)}
                        >
                            <option value="auto">Auto (English &amp; Urdu)</option>
                            <option value="en">English</option>
                            <option value="ur">Urdu (Roman Urdu)</option>
                        </select>
                    </div>
                </div>

                {/* Read Aloud (Simple) */}
                <div className="speech-settings-card">
                    <div className="speech-settings-row">
                        <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                            <Volume2 size={14} />
                            Read Aloud
                        </strong>
                        {tts?.english_ready ? (
                            <span className="speech-badge speech-badge--ok">
                                <CheckCircle2 size={12} /> Ready
                            </span>
                        ) : (
                            <span className="speech-badge speech-badge--warn">
                                <AlertCircle size={12} /> No voice found
                            </span>
                        )}
                    </div>

                    {!tts?.english_ready && tts?.reason && (
                        <p className="speech-settings-hint">
                            {tts.reason} {tts.action}
                        </p>
                    )}

                    {tts && tts.voices.length > 0 && (
                        <div className="settings-form-group" style={{ marginTop: 10 }}>
                            <label className="settings-label">English Voice</label>
                            <select
                                className="settings-input"
                                value={tts.selected_voice || tts.voices[0].name}
                                disabled={saving}
                                onChange={e => void handleVoiceChange(e.target.value)}
                            >
                                {tts.voices.map(v => (
                                    <option key={v.name} value={v.name}>
                                        {v.label || `${v.name} (${v.culture})`}
                                    </option>
                                ))}
                            </select>
                        </div>
                    )}

                    {tts && tts.urdu_voices && tts.urdu_voices.length > 0 ? (
                        <div className="settings-form-group" style={{ marginTop: 10 }}>
                            <label className="settings-label">Urdu / Roman Urdu Voice</label>
                            <select
                                className="settings-input"
                                value={tts.selected_urdu_voice || tts.urdu_voices[0].name}
                                disabled={saving}
                                onChange={e => void handleUrduVoiceChange(e.target.value)}
                            >
                                {tts.urdu_voices.map(v => (
                                    <option key={v.name} value={v.name}>
                                        {v.label || `${v.name} (${v.culture})`}
                                    </option>
                                ))}
                            </select>
                        </div>
                    ) : (
                        <p className="speech-settings-meta">
                            Urdu &amp; Roman Urdu read-aloud:{' '}
                            <strong>
                                {tts?.urdu_ready
                                    ? tts.engine_ur === 'edge-tts'
                                        ? 'Ready (Pakistani Urdu Neural)'
                                        : tts.engine_ur === 'mms-tts-urd-latin'
                                            ? 'Ready (Neural Roman Urdu)'
                                            : 'Ready'
                                    : 'Not installed'}
                            </strong>
                        </p>
                    )}
                </div>
            </div>

            {/* Advanced Voice Settings */}
            <AdvancedSection label="Advanced voice settings" badge="Speech engine & model">
                <div className="settings-form-group">
                    <label className="settings-label">Speech Recognition Model (Whisper)</label>
                    <select
                        className="settings-input"
                        value={stt?.selected_model || 'large-v3-turbo-q5_0'}
                        disabled={saving || !stt?.installed_models?.length}
                        onChange={e => void handleModelChange(e.target.value as SpeechModelId)}
                    >
                        {(stt?.models || []).map(m => (
                            <option key={m.id} value={m.id} disabled={!m.installed}>
                                {m.label} ({m.size_mb} MB){m.installed ? '' : ' — Not installed'}
                            </option>
                        ))}
                    </select>
                </div>
                {stt?.online_mode_active && (
                    <label
                        style={{
                            display: 'flex',
                            alignItems: 'flex-start',
                            gap: 8,
                            fontSize: 12,
                            marginTop: 8,
                            marginBottom: 8,
                            cursor: 'pointer',
                        }}
                    >
                        <input
                            type="checkbox"
                            checked={Boolean(stt?.allow_cloud_stt)}
                            disabled={saving}
                            onChange={async e => {
                                setSaving(true);
                                try {
                                    await updateSpeechConfig({ allow_cloud_stt: e.target.checked });
                                } finally {
                                    setSaving(false);
                                }
                            }}
                            style={{ marginTop: 2 }}
                        />
                        <span>
                            <strong>Opt-in Cloud Whisper (Online Mode only):</strong> Allow short microphone audio clips
                            to be transcribed via your configured cloud provider ({stt?.cloud_stt_provider || 'Groq / OpenAI'}).
                            Leave unchecked to keep all voice transcription 100% offline on CPU.
                        </span>
                    </label>
                )}
                <p className="speech-settings-meta" style={{ margin: 0 }}>
                    {stt?.cloud_stt_active
                        ? `Opt-in cloud voice transcription active (${stt.cloud_stt_provider || 'Cloud API'}) · Audio clips are sent to the configured provider and automatically fall back to local whisper.cpp on error.`
                        : `Runs offline on CPU (${stt?.threads || 4} threads) · Max ${Math.round(stt?.max_duration_sec || 20)}s per clip · Audio stays local and is never saved.`}
                </p>
            </AdvancedSection>
        </div>
    );
};

export default SpeechSettings;

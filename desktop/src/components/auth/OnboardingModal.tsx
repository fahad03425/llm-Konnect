import { useState, useEffect, useCallback } from 'react';
import { useUser, DOMAIN_METAS } from '../../context/UserContext';
import type { DomainType } from '../../context/UserContext';
import { apiFetch } from '../../utils/api';
import {
    CheckCircle2,
    AlertCircle,
    ArrowRight,
    ArrowLeft,
    Sparkles,
    Building,
    User,
    Cpu,
    Download,
    RotateCcw,
    Loader2,
    ShieldCheck,
} from 'lucide-react';
import './Onboarding.css';

type OnboardingReadinessState = {
    active_model?: string;
    models?: string[];
    ollama?: { available?: boolean; resolved_model?: string | null; error?: string | null };
    hardware?: {
        gpu_available?: boolean;
        gpu_name?: string | null;
        vram_mb?: number;
        available_vram_mb?: number | null;
        cpu_cores?: number;
        ram_mb?: number | null;
        available_ram_mb?: number | null;
        recommended_profile?: string;
        recommended_models?: string[];
        primary_recommendation?: string;
        hardware_summary?: string;
        recommendation_reason?: string;
    };
    embeddings?: {
        ready?: boolean;
        status?: string;
        model?: string;
        error?: string | null;
    };
    readiness?: {
        overall_ready?: boolean;
        chat_model?: {
            ready?: boolean;
            resolved_model?: string | null;
            recommended_model?: string;
            error?: string | null;
        };
        features_available_without_model?: string[];
        features_requiring_setup?: string[];
    };
};

type DownloadProgress = {
    model: string;
    status: string;
    completed: number;
    total: number;
    percent: number;
};

function formatBytes(bytes: number): string {
    if (!bytes || bytes <= 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return `${(bytes / Math.pow(k, i)).toFixed(1)} ${sizes[i]}`;
}

function formatMbToGb(mb?: number | null): string {
    if (mb === null || mb === undefined || mb <= 0) return 'N/A';
    return `${(mb / 1024).toFixed(1)} GB`;
}

function matchesModelTag(candidate: string, list: string[]): boolean {
    if (!candidate || !list || list.length === 0) return false;
    const canonical = candidate.includes(':') ? candidate : `${candidate}:latest`;
    return list.some(
        item =>
            item === candidate ||
            item === canonical ||
            (candidate.includes(':') && item.startsWith(`${candidate}-`))
    );
}

export default function OnboardingModal() {
    const { user, completeOnboarding } = useUser();

    const [step, setStep] = useState<number>(1);
    const [accountName, setAccountName] = useState(user.accountName || '');
    const [organization, setOrganization] = useState(user.organization || '');
    const [email, setEmail] = useState(user.email || '');
    const [selectedDomain, setSelectedDomain] = useState<DomainType>(user.domain || 'pharmacy');
    const [error, setError] = useState<string | null>(null);

    // Step 3: Guided AI Model & Readiness State
    const [aiState, setAiState] = useState<OnboardingReadinessState | null>(null);
    const [checkingReadiness, setCheckingReadiness] = useState(false);
    const [downloading, setDownloading] = useState(false);
    const [downloadProgress, setDownloadProgress] = useState<DownloadProgress | null>(null);
    const [downloadError, setDownloadError] = useState<string | null>(null);
    const [downloadStatus, setDownloadStatus] = useState<string | null>(null);
    const [lastFailedModel, setLastFailedModel] = useState<string | null>(null);

    const checkReadiness = useCallback(
        async (autostart = false) => {
            setCheckingReadiness(true);
            setDownloadError(null);
            try {
                if (autostart) {
                    await apiFetch(
                        `/api/models/readiness?domain=${encodeURIComponent(selectedDomain)}&refresh=true`
                    ).catch(() => null);
                }
                const response = await apiFetch(`/api/models?domain=${encodeURIComponent(selectedDomain)}`);
                if (!response.ok) throw new Error('The local backend could not report model readiness.');
                const data: OnboardingReadinessState = await response.json();
                setAiState(data);
                window.dispatchEvent(new Event('models:updated'));
            } catch (err) {
                setAiState(null);
                setDownloadError(err instanceof Error ? err.message : String(err));
            } finally {
                setCheckingReadiness(false);
            }
        },
        [selectedDomain]
    );

    useEffect(() => {
        if (!user.isSetupComplete && (step === 3 || step === 4)) {
            checkReadiness(false);
        }
    }, [step, selectedDomain, user.isSetupComplete, checkReadiness]);

    // Only render if setup has not been completed
    if (user.isSetupComplete) {
        return null;
    }

    const hw = aiState?.hardware;
    const recommendedModel =
        hw?.primary_recommendation ||
        aiState?.readiness?.chat_model?.recommended_model ||
        hw?.recommended_models?.[0] ||
        'phi4-mini';

    const installedModels = aiState?.models || [];
    const ollamaReady = Boolean(aiState?.ollama?.available);
    const chatModelReady = Boolean(
        aiState?.readiness?.chat_model?.ready ?? (ollamaReady && Boolean(aiState?.ollama?.resolved_model))
    );
    const embeddingReady = Boolean(aiState?.embeddings?.ready);
    const isRecommendedInstalled = matchesModelTag(recommendedModel, installedModels);

    const handleDownloadRecommended = async (targetModel = recommendedModel) => {
        if (!targetModel) return;
        setDownloading(true);
        setDownloadError(null);
        setLastFailedModel(null);
        setDownloadStatus(`Starting download for ${targetModel}…`);
        setDownloadProgress({
            model: targetModel,
            status: 'Connecting to Ollama…',
            completed: 0,
            total: 0,
            percent: 0,
        });

        try {
            const response = await apiFetch('/api/models/pull', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ model: targetModel, stream: true }),
            });
            if (!response.ok) {
                const body = await response.json().catch(() => null);
                throw new Error(body?.detail || `Download failed (${response.status})`);
            }
            if (!response.body) {
                throw new Error('Download stream is unavailable.');
            }

            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let pending = '';
            let failure = '';
            let complete = false;

            const consume = (line: string) => {
                if (!line.trim()) return;
                try {
                    const update = JSON.parse(line);
                    if (String(update.status).toLowerCase().startsWith('error:')) {
                        failure = update.status;
                    }
                    if (update.status === 'success') complete = true;

                    const completedBytes = typeof update.completed === 'number' ? update.completed : 0;
                    const totalBytes = typeof update.total === 'number' ? update.total : 0;
                    const percent =
                        typeof update.percent === 'number'
                            ? update.percent
                            : totalBytes > 0
                              ? Math.round((completedBytes / totalBytes) * 100)
                              : 0;

                    setDownloadProgress({
                        model: targetModel,
                        status: update.status || 'Downloading…',
                        completed: completedBytes,
                        total: totalBytes,
                        percent: Math.min(100, Math.max(0, percent)),
                    });

                    if (update.status === 'success') {
                        setDownloadStatus(`✓ ${targetModel} downloaded and ready`);
                    } else if (totalBytes > 0) {
                        setDownloadStatus(
                            `Downloading ${targetModel}: ${formatBytes(completedBytes)} / ${formatBytes(totalBytes)} (${percent}%)`
                        );
                    } else {
                        setDownloadStatus(`${update.status || 'Downloading'} ${targetModel}…`);
                    }
                } catch {
                    // Ignore malformed NDJSON chunk
                }
            };

            while (true) {
                const { value, done } = await reader.read();
                pending += decoder.decode(value || new Uint8Array(), { stream: !done });
                const lines = pending.split('\n');
                pending = lines.pop() || '';
                for (const line of lines) consume(line);
                if (done) break;
            }
            consume(pending);

            if (failure) throw new Error(failure);
            if (!complete) throw new Error('Download was interrupted before completion. Click Retry to resume.');

            await apiFetch('/api/models/select', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ model: targetModel }),
            }).catch(() => null);

            await checkReadiness(false);
            setDownloadStatus(`✓ ${targetModel} installed and activated`);
            setTimeout(() => setDownloadProgress(null), 2500);
        } catch (err) {
            setLastFailedModel(targetModel);
            setDownloadError(err instanceof Error ? err.message : String(err));
            setDownloadProgress(null);
        } finally {
            setDownloading(false);
        }
    };

    const handleWarmEmbeddings = async () => {
        setCheckingReadiness(true);
        setDownloadError(null);
        try {
            const res = await apiFetch(
                `/api/models/embeddings/warmup?domain=${encodeURIComponent(selectedDomain)}`,
                { method: 'POST' }
            );
            if (res.ok) {
                await checkReadiness(false);
            } else {
                const body = await res.json().catch(() => null);
                setDownloadError(body?.detail || 'Could not warm local embedding model.');
            }
        } catch (err) {
            setDownloadError(err instanceof Error ? err.message : String(err));
        } finally {
            setCheckingReadiness(false);
        }
    };

    const handleNext = () => {
        if (step === 1) {
            if (!accountName.trim()) {
                setError('Please enter your name or admin username');
                return;
            }
            setError(null);
            setStep(2);
        } else if (step === 2) {
            setStep(3);
        } else if (step === 3) {
            setStep(4);
        } else if (step === 4) {
            completeOnboarding({
                accountName: accountName.trim(),
                organization: organization.trim() || 'My Enterprise',
                email: email.trim() || 'admin@konnect.ai',
                domain: selectedDomain,
            });
        }
    };

    const handleBack = () => {
        setError(null);
        setStep(prev => Math.max(1, prev - 1));
    };

    const domainMeta = DOMAIN_METAS[selectedDomain];
    const featuresWithoutModel = aiState?.readiness?.features_available_without_model || [
        'Dashboard KPIs, revenue trends, and deterministic sales forecasts',
        'Connecting and validating CSV, Excel, SQL, and Shopify data sources',
        'Exact record lookups, invoice searches, and deterministic tabular calculations',
        'Verified report KPI tables, anomaly detection, and static charts',
    ];
    const featuresRequiringSetup = aiState?.readiness?.features_requiring_setup || [
        'Open-ended AI chat narration and multi-record conversational explanations',
        'AI-written executive report narratives (reports use deterministic verified summaries until a chat model is ready)',
    ];

    return (
        <div className="onboarding-overlay">
            <div className="onboarding-card">
                {/* Header */}
                <div className="onboarding-header">
                    <div className="onboarding-badge">
                        <Sparkles size={14} /> Initial Setup & Customization
                    </div>
                    <h2 className="onboarding-title">Welcome to LLM-Konnect</h2>
                    <p className="onboarding-subtitle">
                        {step === 1 && "Let's set up your administrator profile to get started with local data intelligence."}
                        {step === 2 && "Choose your primary business domain. The entire interface, data ingestion, and AI pipelines will be tailored for you."}
                        {step === 3 && "Check your local AI runtime, hardware recommendation, and model readiness. You can download your recommended model now or continue with features that work without a model."}
                        {step === 4 && "Review your configuration and launch your customized LLM-Konnect workspace."}
                    </p>

                    {/* Stepper */}
                    <div className="onboarding-stepper">
                        <div className={`stepper-step ${step === 1 ? 'active' : step > 1 ? 'completed' : ''}`}>
                            <div className="stepper-num">{step > 1 ? '✓' : '1'}</div>
                            <span>Profile</span>
                        </div>
                        <div className="stepper-divider" />
                        <div className={`stepper-step ${step === 2 ? 'active' : step > 2 ? 'completed' : ''}`}>
                            <div className="stepper-num">{step > 2 ? '✓' : '2'}</div>
                            <span>Choose Niche</span>
                        </div>
                        <div className="stepper-divider" />
                        <div className={`stepper-step ${step === 3 ? 'active' : step > 3 ? 'completed' : ''}`}>
                            <div className="stepper-num">{step > 3 ? '✓' : '3'}</div>
                            <span>AI Setup</span>
                        </div>
                        <div className="stepper-divider" />
                        <div className={`stepper-step ${step === 4 ? 'active' : ''}`}>
                            <div className="stepper-num">4</div>
                            <span>Launch</span>
                        </div>
                    </div>
                </div>

                {/* Body Content */}
                <div className="onboarding-body">
                    {step === 1 && (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
                            <div className="onboarding-form-group">
                                <label className="onboarding-label">Your Name / Username *</label>
                                <div style={{ position: 'relative' }}>
                                    <input
                                        type="text"
                                        className="onboarding-input"
                                        style={{ width: '100%', boxSizing: 'border-box' }}
                                        placeholder="e.g. Dr. Alex Mercer / John Doe"
                                        value={accountName}
                                        onChange={e => setAccountName(e.target.value)}
                                        autoFocus
                                    />
                                </div>
                            </div>

                            <div className="onboarding-form-group">
                                <label className="onboarding-label">Company / Organization Name</label>
                                <input
                                    type="text"
                                    className="onboarding-input"
                                    placeholder="e.g. Apex HealthCare / Global Retail Ltd."
                                    value={organization}
                                    onChange={e => setOrganization(e.target.value)}
                                />
                            </div>

                            <div className="onboarding-form-group">
                                <label className="onboarding-label">Email Address (Optional)</label>
                                <input
                                    type="email"
                                    className="onboarding-input"
                                    placeholder="e.g. admin@company.com"
                                    value={email}
                                    onChange={e => setEmail(e.target.value)}
                                />
                            </div>

                            {error && (
                                <div style={{ color: '#ef4444', fontSize: 'var(--text-size-control)', fontWeight: 500 }}>
                                    {error}
                                </div>
                            )}
                        </div>
                    )}

                    {step === 2 && (
                        <div>
                            <div className="onboarding-niche-grid">
                                {(Object.keys(DOMAIN_METAS) as DomainType[]).map(key => {
                                    const meta = DOMAIN_METAS[key];
                                    const isSelected = selectedDomain === key;
                                    return (
                                        <div
                                            key={key}
                                            className={`onboarding-niche-card ${isSelected ? 'selected' : ''}`}
                                            onClick={() => setSelectedDomain(key)}
                                        >
                                            <div className="onboarding-niche-top">
                                                <span className="onboarding-niche-icon">{meta.icon}</span>
                                                {isSelected && <CheckCircle2 size={18} color="#10b981" />}
                                            </div>
                                            <div className="onboarding-niche-title">{meta.name}</div>
                                            <p className="onboarding-niche-desc">{meta.description}</p>
                                            <span className="onboarding-niche-tag">
                                                {isSelected ? 'Selected Domain' : 'Click to select'}
                                            </span>
                                        </div>
                                    );
                                })}
                            </div>
                        </div>
                    )}

                    {step === 3 && (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.9rem' }}>
                            {/* Readiness Checklist */}
                            <div
                                style={{
                                    display: 'grid',
                                    gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))',
                                    gap: '0.6rem',
                                }}
                            >
                                <div
                                    style={{
                                        padding: '0.65rem 0.75rem',
                                        borderRadius: '8px',
                                        border: `1px solid ${ollamaReady ? 'rgba(16, 185, 129, 0.35)' : 'rgba(239, 68, 68, 0.35)'}`,
                                        background: ollamaReady ? 'rgba(16, 185, 129, 0.08)' : 'rgba(239, 68, 68, 0.08)',
                                    }}
                                >
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.35rem', fontSize: 'var(--text-size-label)', fontWeight: 600 }}>
                                        {ollamaReady ? <CheckCircle2 size={14} color="#10b981" /> : <AlertCircle size={14} color="#ef4444" />}
                                        <span>Ollama Runtime</span>
                                    </div>
                                    <div style={{ fontSize: 'var(--text-size-meta)', opacity: 0.85, marginTop: '0.2rem' }}>
                                        {ollamaReady ? 'Available & Connected' : 'Offline / Not Running'}
                                    </div>
                                </div>

                                <div
                                    style={{
                                        padding: '0.65rem 0.75rem',
                                        borderRadius: '8px',
                                        border: `1px solid ${chatModelReady ? 'rgba(16, 185, 129, 0.35)' : 'rgba(245, 158, 11, 0.35)'}`,
                                        background: chatModelReady ? 'rgba(16, 185, 129, 0.08)' : 'rgba(245, 158, 11, 0.08)',
                                    }}
                                >
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.35rem', fontSize: 'var(--text-size-label)', fontWeight: 600 }}>
                                        {chatModelReady ? <CheckCircle2 size={14} color="#10b981" /> : <AlertCircle size={14} color="#f59e0b" />}
                                        <span>Chat Model</span>
                                    </div>
                                    <div style={{ fontSize: 'var(--text-size-meta)', opacity: 0.85, marginTop: '0.2rem' }}>
                                        {chatModelReady
                                            ? `Ready (${aiState?.ollama?.resolved_model || aiState?.active_model})`
                                            : 'Needs setup / download'}
                                    </div>
                                </div>

                                <div
                                    style={{
                                        padding: '0.65rem 0.75rem',
                                        borderRadius: '8px',
                                        border: `1px solid ${embeddingReady ? 'rgba(16, 185, 129, 0.35)' : 'rgba(245, 158, 11, 0.35)'}`,
                                        background: embeddingReady ? 'rgba(16, 185, 129, 0.08)' : 'rgba(245, 158, 11, 0.08)',
                                    }}
                                >
                                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 'var(--text-size-label)', fontWeight: 600 }}>
                                        <span style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
                                            {embeddingReady ? <CheckCircle2 size={14} color="#10b981" /> : <AlertCircle size={14} color="#f59e0b" />}
                                            <span>Embeddings</span>
                                        </span>
                                        {!embeddingReady && (
                                            <button
                                                type="button"
                                                onClick={handleWarmEmbeddings}
                                                disabled={checkingReadiness || downloading}
                                                style={{
                                                    background: 'transparent',
                                                    border: 'none',
                                                    color: '#60a5fa',
                                                    fontSize: 'var(--text-size-meta)',
                                                    cursor: 'pointer',
                                                    padding: 0,
                                                }}
                                            >
                                                Retry
                                            </button>
                                        )}
                                    </div>
                                    <div style={{ fontSize: 'var(--text-size-meta)', opacity: 0.85, marginTop: '0.2rem' }}>
                                        {embeddingReady
                                            ? `Ready (${aiState?.embeddings?.model?.split('/').pop() || 'multilingual-e5-small'})`
                                            : `Status: ${aiState?.embeddings?.status || 'checking'}`}
                                    </div>
                                </div>
                            </div>

                            {/* Detected Hardware & Plain-Language Explanation */}
                            <div
                                style={{
                                    padding: '0.8rem 0.9rem',
                                    borderRadius: '8px',
                                    border: '1px solid rgba(148, 163, 184, 0.22)',
                                    background: 'rgba(15, 23, 42, 0.45)',
                                }}
                            >
                                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '0.5rem', marginBottom: '0.4rem' }}>
                                    <span style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: 'var(--text-size-label)', fontWeight: 600 }}>
                                        <Cpu size={14} color="#10b981" /> Your Hardware & Recommended Model
                                    </span>
                                    <button
                                        type="button"
                                        onClick={() => checkReadiness(true)}
                                        disabled={checkingReadiness || downloading}
                                        style={{
                                            display: 'inline-flex',
                                            alignItems: 'center',
                                            gap: '0.3rem',
                                            background: 'rgba(255,255,255,0.06)',
                                            border: '1px solid rgba(255,255,255,0.14)',
                                            borderRadius: '6px',
                                            color: '#e2e8f0',
                                            padding: '0.25rem 0.55rem',
                                            fontSize: 'var(--text-size-meta)',
                                            cursor: 'pointer',
                                        }}
                                    >
                                        <RotateCcw size={12} className={checkingReadiness ? 'spin' : ''} />
                                        <span>{checkingReadiness ? 'Checking…' : 'Re-check Readiness'}</span>
                                    </button>
                                </div>

                                <div
                                    style={{
                                        display: 'grid',
                                        gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))',
                                        gap: '0.45rem',
                                        fontSize: 'var(--text-size-label)',
                                        marginBottom: '0.45rem',
                                    }}
                                >
                                    <div>
                                        <span style={{ opacity: 0.68 }}>CPU:</span>{' '}
                                        <strong>{hw?.cpu_cores ? `${hw.cpu_cores} cores` : 'Detected'}</strong>
                                    </div>
                                    <div>
                                        <span style={{ opacity: 0.68 }}>RAM:</span>{' '}
                                        <strong>{hw?.ram_mb ? formatMbToGb(hw.ram_mb) : 'System RAM'}</strong>
                                    </div>
                                    <div>
                                        <span style={{ opacity: 0.68 }}>GPU:</span>{' '}
                                        <strong>{hw?.gpu_available ? hw.gpu_name || 'Detected GPU' : 'None (CPU mode)'}</strong>
                                    </div>
                                    <div>
                                        <span style={{ opacity: 0.68 }}>VRAM:</span>{' '}
                                        <strong>{hw?.gpu_available && hw?.vram_mb ? formatMbToGb(hw.vram_mb) : 'Shared / CPU'}</strong>
                                    </div>
                                </div>

                                <p style={{ margin: '0 0 0.65rem 0', fontSize: 'var(--text-size-label)', lineHeight: 1.45, color: '#d1d5db' }}>
                                    {hw?.recommendation_reason ||
                                        `We recommend ${recommendedModel} for your computer so local chat and report narration run smoothly.`}
                                </p>

                                {/* One-click Recommended Model Action */}
                                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '0.6rem' }}>
                                    <div style={{ fontSize: 'var(--text-size-label)' }}>
                                        Recommended model: <strong>{recommendedModel}</strong>
                                    </div>
                                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                                        {!isRecommendedInstalled ? (
                                            <button
                                                type="button"
                                                className="btn-onboarding-next"
                                                style={{ padding: '0.4rem 0.85rem', fontSize: 'var(--text-size-label)' }}
                                                disabled={downloading || !ollamaReady}
                                                onClick={() => handleDownloadRecommended(recommendedModel)}
                                            >
                                                <Download size={14} />
                                                <span>
                                                    {lastFailedModel === recommendedModel
                                                        ? `Retry ${recommendedModel}`
                                                        : `Download ${recommendedModel}`}
                                                </span>
                                            </button>
                                        ) : (
                                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.3rem', color: '#10b981', fontSize: 'var(--text-size-label)', fontWeight: 600 }}>
                                                <CheckCircle2 size={14} /> Installed & Ready
                                            </span>
                                        )}
                                        {lastFailedModel && !downloading && (
                                            <button
                                                type="button"
                                                className="btn-onboarding-back"
                                                style={{ padding: '0.4rem 0.75rem', fontSize: 'var(--text-size-label)' }}
                                                onClick={() => handleDownloadRecommended(lastFailedModel)}
                                            >
                                                <RotateCcw size={13} /> Retry Download
                                            </button>
                                        )}
                                    </div>
                                </div>

                                {downloadProgress && (
                                    <div style={{ marginTop: '0.65rem' }}>
                                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 'var(--text-size-meta)', marginBottom: '0.25rem' }}>
                                            <span style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
                                                <Loader2 size={12} className="spin" /> {downloadProgress.status}
                                            </span>
                                            <span>
                                                {downloadProgress.total > 0
                                                    ? `${formatBytes(downloadProgress.completed)} / ${formatBytes(downloadProgress.total)} (${downloadProgress.percent}%)`
                                                    : `${downloadProgress.percent}%`}
                                            </span>
                                        </div>
                                        <div style={{ height: '6px', borderRadius: '999px', background: 'rgba(255,255,255,0.1)', overflow: 'hidden' }}>
                                            <div
                                                style={{
                                                    height: '100%',
                                                    width: `${downloadProgress.percent}%`,
                                                    background: '#10b981',
                                                    transition: 'width 0.2s ease',
                                                }}
                                            />
                                        </div>
                                    </div>
                                )}

                                {downloadStatus && !downloadError && (
                                    <div style={{ marginTop: '0.45rem', fontSize: 'var(--text-size-label)', color: '#34d399' }}>
                                        {downloadStatus}
                                    </div>
                                )}

                                {downloadError && (
                                    <div style={{ marginTop: '0.45rem', fontSize: 'var(--text-size-label)', color: '#f87171' }}>
                                        {downloadError}
                                    </div>
                                )}
                            </div>

                            {/* What works without a model vs what still needs setup */}
                            <div
                                style={{
                                    display: 'grid',
                                    gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
                                    gap: '0.65rem',
                                    padding: '0.75rem 0.85rem',
                                    borderRadius: '8px',
                                    background: 'rgba(255, 255, 255, 0.03)',
                                    border: '1px solid rgba(255, 255, 255, 0.08)',
                                    fontSize: 'var(--text-size-meta)',
                                }}
                            >
                                <div>
                                    <div style={{ fontWeight: 600, color: '#10b981', marginBottom: '0.25rem', display: 'flex', alignItems: 'center', gap: '0.3rem' }}>
                                        <ShieldCheck size={13} /> Available Without a Model
                                    </div>
                                    <ul style={{ margin: 0, paddingLeft: '1.1rem', lineHeight: 1.45, color: '#d1d5db' }}>
                                        {featuresWithoutModel.map(item => (
                                            <li key={item}>{item}</li>
                                        ))}
                                    </ul>
                                </div>
                                <div>
                                    <div style={{ fontWeight: 600, color: chatModelReady ? '#10b981' : '#f59e0b', marginBottom: '0.25rem' }}>
                                        {chatModelReady ? '✓ Ready with Local AI Model' : 'Requires Local AI Model Setup'}
                                    </div>
                                    <ul style={{ margin: 0, paddingLeft: '1.1rem', lineHeight: 1.45, color: '#d1d5db' }}>
                                        {featuresRequiringSetup.map(item => (
                                            <li key={item}>{item}</li>
                                        ))}
                                    </ul>
                                </div>
                            </div>
                        </div>
                    )}

                    {step === 4 && (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
                            <div className="onboarding-summary-box">
                                <div className="summary-row">
                                    <span className="summary-label">Administrator</span>
                                    <span className="summary-val"><User size={16} color="#10b981" /> {accountName || 'Admin'}</span>
                                </div>
                                <div className="summary-row">
                                    <span className="summary-label">Organization</span>
                                    <span className="summary-val"><Building size={16} color="#10b981" /> {organization || 'My Enterprise'}</span>
                                </div>
                                <div className="summary-row">
                                    <span className="summary-label">Selected Business Niche</span>
                                    <span className="summary-val" style={{ color: domainMeta.color }}>
                                        {domainMeta.icon} {domainMeta.name}
                                    </span>
                                </div>
                                <div className="summary-row">
                                    <span className="summary-label">Local AI Readiness</span>
                                    <span className="summary-val">
                                        {chatModelReady
                                            ? `Ready (${aiState?.ollama?.resolved_model || aiState?.active_model})`
                                            : 'Deterministic mode active (AI model can be added anytime in Settings)'}
                                    </span>
                                </div>
                                <div className="summary-row">
                                    <span className="summary-label">Ingestion Schema</span>
                                    <span className="summary-val">Custom canonical validation & RAG active</span>
                                </div>
                            </div>

                            <div style={{ background: 'rgba(16, 185, 129, 0.08)', border: '1px solid rgba(16, 185, 129, 0.2)', borderRadius: '8px', padding: '1rem', fontSize: 'var(--text-size-control)', color: '#d1d5db', lineHeight: 1.5 }}>
                                ✨ <strong>Tailored Workspace Ready:</strong> Connect Source, Knowledge Base indexing, Dashboard metrics, and AI queries will now operate automatically in <strong>{domainMeta.name}</strong> mode. You can switch domains or manage models anytime in Settings.
                            </div>
                        </div>
                    )}
                </div>

                {/* Footer Controls */}
                <div className="onboarding-footer">
                    {step > 1 ? (
                        <button className="btn-onboarding-back" onClick={handleBack} disabled={downloading}>
                            <ArrowLeft size={16} /> Back
                        </button>
                    ) : (
                        <div />
                    )}

                    <button className="btn-onboarding-next" onClick={handleNext} disabled={downloading}>
                        {step === 4 ? (
                            <>Launch Workspace <CheckCircle2 size={16} /></>
                        ) : step === 3 && !chatModelReady ? (
                            <>Continue with Available Features <ArrowRight size={16} /></>
                        ) : (
                            <>Continue <ArrowRight size={16} /></>
                        )}
                    </button>
                </div>
            </div>
        </div>
    );
}

import { apiFetch } from '../../utils/api';
import { useEffect, useState, useCallback } from 'react';
import { useUser } from '../../context/UserContext';
import {
    Download,
    Trash2,
    CheckCircle2,
    AlertCircle,
    RotateCcw,
    Loader2,
    Cpu,
    HardDrive,
    MemoryStick,
    Sparkles,
    Play,
    Square,
    ShieldCheck,
} from 'lucide-react';

type RunningModelInfo = {
    name: string;
    size_bytes?: number;
    size_mb?: number;
    size_vram_bytes?: number;
    size_vram_mb?: number;
    expires_at?: string;
};

type EmbeddingReadiness = {
    ready: boolean;
    status: string;
    model: string;
    device?: string;
    loaded_in_memory?: boolean;
    provisioned?: boolean;
    error?: string | null;
};

type HardwareInfo = {
    gpu_available?: boolean;
    gpu_name?: string | null;
    vram_mb?: number;
    available_vram_mb?: number | null;
    cpu_cores?: number;
    ram_mb?: number | null;
    available_ram_mb?: number | null;
    device_type?: string;
    recommended_profile?: string;
    recommended_models?: string[];
    primary_recommendation?: string;
    hardware_summary?: string;
    recommendation_reason?: string;
};

type ReadinessReport = {
    overall_ready: boolean;
    domain?: string;
    ollama?: {
        available: boolean;
        host?: string;
        executable_found?: boolean;
        resolved_model?: string | null;
        error?: string | null;
    };
    chat_model?: {
        ready: boolean;
        active_model: string;
        resolved_model?: string | null;
        installed_models?: string[];
        compatible_models?: string[];
        running_models?: RunningModelInfo[];
        loaded_models?: string[];
        is_active_downloaded?: boolean;
        is_active_loaded?: boolean;
        recommended_model?: string;
        error?: string | null;
    };
    embeddings?: EmbeddingReadiness;
    hardware?: HardwareInfo;
    can_continue_without_model?: boolean;
    features_available_without_model?: string[];
    features_requiring_setup?: string[];
};

type ModelState = {
    models: string[];
    active_model: string;
    running_models?: RunningModelInfo[];
    loaded_models?: string[];
    ollama?: { available?: boolean; error?: string | null; resolved_model?: string | null };
    hardware?: HardwareInfo;
    embeddings?: EmbeddingReadiness;
    readiness?: ReadinessReport;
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

const POPULAR_OLLAMA_MODELS: { category: string; models: string[] }[] = [
    {
        category: 'Fast & Lightweight (CPU / Low VRAM — Phi-4-mini, Qwen 2.5)',
        models: [
            'phi4-mini',
            'qwen2.5:1.5b',
            'qwen2.5:3b',
            'llama3.2:3b',
            'phi3:mini',
            'qwen2.5:0.5b',
            'llama3.2:1b',
            'gemma2:2b',
            'gemma3:1b',
            'tinyllama',
            'smollm2:1.7b',
        ],
    },
    {
        category: 'Standard & High Quality (GPU recommended — Qwen 2.5, Mistral)',
        models: [
            'qwen2.5:7b',
            'mistral:7b',
            'llama3.1:8b',
            'qwen2.5:14b',
            'llama3:8b',
            'gemma2:9b',
            'gemma3:4b',
            'phi4:14b',
        ],
    },
    {
        category: 'Reasoning & DeepSeek',
        models: [
            'deepseek-r1:1.5b',
            'deepseek-r1:7b',
            'deepseek-r1:8b',
            'deepseek-coder:6.7b',
            'deepseek-r1:14b',
        ],
    },
    {
        category: 'Coding Specialists',
        models: [
            'qwen2.5-coder:1.5b',
            'qwen2.5-coder:7b',
            'starcoder2:3b',
            'codellama:7b',
        ],
    },
];

async function readError(response: Response): Promise<string> {
    const body = await response.json().catch(() => null);
    return body?.detail || `Request failed (${response.status})`;
}

export default function ModelSettings() {
    const { user, appMode } = useUser();
    const isLite = appMode === 'lite';

    const [state, setState] = useState<ModelState | null>(null);
    const [selected, setSelected] = useState('');
    const [selectedDownloadModel, setSelectedDownloadModel] = useState('phi4-mini');
    const [customModelName, setCustomModelName] = useState('');
    const [isCustomMode, setIsCustomMode] = useState(false);
    const [busy, setBusy] = useState(false);
    const [isRefreshing, setIsRefreshing] = useState(false);
    const [downloadProgress, setDownloadProgress] = useState<DownloadProgress | null>(null);
    const [lastFailedDownloadModel, setLastFailedDownloadModel] = useState<string | null>(null);
    const [deletingModel, setDeletingModel] = useState<string | null>(null);
    const [status, setStatus] = useState('');
    const [error, setError] = useState('');

    const refresh = useCallback(async (autostart = false) => {
        try {
            if (autostart) {
                await apiFetch(
                    `/api/models/readiness?domain=${encodeURIComponent(user.domain)}&autostart=true&refresh=true`
                ).catch(() => null);
            }
            const response = await apiFetch(`/api/models?domain=${encodeURIComponent(user.domain)}`);
            if (!response.ok) throw new Error(await readError(response));
            const next: ModelState = await response.json();
            setState(next);
            setSelected(current => {
                if (current && (next.models || []).includes(current)) {
                    return current;
                }
                return next.active_model;
            });
            const primaryRec =
                next.hardware?.primary_recommendation ||
                next.hardware?.recommended_models?.[0] ||
                'phi4-mini';
            setSelectedDownloadModel(current =>
                current && current !== 'phi4-mini' ? current : primaryRec
            );
            window.dispatchEvent(new Event('models:updated'));
            if (next.ollama?.available === false) {
                setError(
                    'Ollama runtime is unavailable. Start Ollama or click "Re-check Readiness" to launch it.'
                );
            } else {
                setError('');
            }
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        }
    }, [user.domain]);

    const handleManualRefresh = async (autostart = false) => {
        setIsRefreshing(true);
        try {
            await refresh(autostart);
        } finally {
            setIsRefreshing(false);
        }
    };

    useEffect(() => {
        refresh(false);
    }, [refresh]);

    const action = async (path: string, body: { model?: string; keep_alive?: string }, success: string) => {
        setBusy(true);
        setError('');
        setStatus('');
        const previousActive = state?.active_model || selected;
        try {
            const response = await apiFetch(`/api/models/${path}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
            if (!response.ok) throw new Error(await readError(response));
            await refresh(false);
            setStatus(success);
        } catch (err) {
            // Never silently change the active model on failure
            if (previousActive) {
                setSelected(previousActive);
            }
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setBusy(false);
        }
    };

    const warmEmbeddings = async () => {
        setBusy(true);
        setError('');
        setStatus('Verifying local embedding model…');
        try {
            const response = await apiFetch(
                `/api/models/embeddings/warmup?domain=${encodeURIComponent(user.domain)}`,
                { method: 'POST' }
            );
            if (!response.ok) throw new Error(await readError(response));
            const payload = await response.json();
            await refresh(false);
            if (payload.embeddings?.ready) {
                setStatus('✓ Local embedding model verified and ready');
            } else {
                setError(payload.embeddings?.error || 'Local embedding model could not be loaded.');
            }
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setBusy(false);
        }
    };

    const deleteModel = async (modelName: string) => {
        if (!window.confirm(`Are you sure you want to delete model "${modelName}" from Ollama storage?`)) {
            return;
        }
        setDeletingModel(modelName);
        setBusy(true);
        setError('');
        setStatus(`Deleting ${modelName}…`);
        try {
            const response = await apiFetch(`/api/models/${encodeURIComponent(modelName)}`, {
                method: 'DELETE',
            });
            if (!response.ok) throw new Error(await readError(response));
            await refresh(false);
            setStatus(`Model ${modelName} deleted successfully`);
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setDeletingModel(null);
            setBusy(false);
        }
    };

    const pullModelByName = async (targetModelName: string, activateOnComplete = false) => {
        const model = targetModelName.trim();
        if (!model) return;
        setBusy(true);
        setError('');
        setLastFailedDownloadModel(null);
        setStatus(`Starting download for ${model}…`);
        setDownloadProgress({
            model,
            status: 'Connecting to Ollama…',
            completed: 0,
            total: 0,
            percent: 0,
        });

        try {
            const response = await apiFetch('/api/models/pull', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ model, stream: true }),
            });
            if (!response.ok) throw new Error(await readError(response));
            if (!response.body) throw new Error('Download progress is unavailable');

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
                        model,
                        status: update.status || 'Downloading…',
                        completed: completedBytes,
                        total: totalBytes,
                        percent: Math.min(100, Math.max(0, percent)),
                    });

                    if (update.status === 'success') {
                        setStatus(`✓ ${model} downloaded successfully`);
                    } else if (totalBytes > 0) {
                        setStatus(
                            `Downloading ${model}: ${formatBytes(completedBytes)} / ${formatBytes(totalBytes)} (${percent}%)`
                        );
                    } else {
                        setStatus(`${update.status || 'Downloading'} ${model}…`);
                    }
                } catch {
                    // Ignore malformed NDJSON lines
                }
            };

            while (true) {
                const { value, done } = await reader.read();
                pending += decoder.decode(value || new Uint8Array(), { stream: !done });
                const lines = pending.split('\n');
                pending = lines.pop() || '';
                for (const line of lines) {
                    consume(line);
                }
                if (done) break;
            }
            consume(pending);

            if (failure) throw new Error(failure);
            if (!complete) throw new Error('Download ended before completion. Retry the download.');

            if (activateOnComplete) {
                await apiFetch('/api/models/select', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ model }),
                }).catch(() => null);
            }

            await refresh(false);
            if (isCustomMode) {
                setCustomModelName('');
            }
            setLastFailedDownloadModel(null);
            setStatus(
                activateOnComplete
                    ? `✓ ${model} downloaded and set as active model`
                    : `✓ ${model} downloaded to disk (Active model remains ${state?.active_model || 'unchanged'})`
            );
            setTimeout(() => {
                setDownloadProgress(null);
            }, 3500);
        } catch (err) {
            setLastFailedDownloadModel(model);
            setError(err instanceof Error ? err.message : String(err));
            setDownloadProgress(null);
        } finally {
            setBusy(false);
        }
    };

    const pull = async () => {
        const model = isCustomMode ? customModelName.trim() : selectedDownloadModel.trim();
        await pullModelByName(model, isLite && !state?.readiness?.chat_model?.ready);
    };

    const hw = state?.hardware || state?.readiness?.hardware;
    const readiness = state?.readiness;
    const ollamaReady = Boolean(state?.ollama?.available);
    const chatModelReady = Boolean(
        readiness?.chat_model?.ready ?? (ollamaReady && Boolean(state?.ollama?.resolved_model))
    );
    const embeddingInfo = state?.embeddings || readiness?.embeddings;
    const embeddingReady = Boolean(embeddingInfo?.ready);

    const recommendedModel =
        hw?.primary_recommendation ||
        readiness?.chat_model?.recommended_model ||
        hw?.recommended_models?.[0] ||
        'phi4-mini';

    const installedModels = state?.models || [];
    const runningModels = state?.running_models || readiness?.chat_model?.running_models || [];
    const loadedNames =
        state?.loaded_models ||
        readiness?.chat_model?.loaded_models ||
        runningModels.map(rm => rm.name);

    const isRecommendedInstalled = matchesModelTag(recommendedModel, installedModels);
    const isActiveLoadedInMemory = matchesModelTag(state?.active_model || '', loadedNames);
    const isActiveDownloadedOnDisk = matchesModelTag(state?.active_model || '', installedModels);

    const targetDownloadModel = isCustomMode ? customModelName.trim() : selectedDownloadModel.trim();
    const isTargetAlreadyDownloaded = matchesModelTag(targetDownloadModel, installedModels);

    const featuresWithoutModel = readiness?.features_available_without_model || [
        'Dashboard KPIs, revenue trends, and deterministic sales forecasts',
        'Connecting and validating CSV, Excel, SQL, and Shopify data sources',
        'Exact record lookups, invoice searches, and deterministic tabular calculations',
        'Verified report KPI tables, anomaly detection, and static charts',
    ];
    const featuresRequiringSetup = readiness?.features_requiring_setup || [
        'Open-ended AI chat narration and multi-record conversational explanations',
        'AI-written executive report narratives (reports use deterministic verified summaries until a chat model is ready)',
    ];

    return (
        <div className="settings-section">
            <div className="settings-section-header">
                <span className="settings-section-title">
                    {isLite ? 'Guided Local AI Setup & Readiness' : 'Local AI Model & Runtime (Pro)'}
                </span>
                <div className="settings-header-actions">
                    <button
                        type="button"
                        className="settings-refresh-btn"
                        onClick={() => handleManualRefresh(true)}
                        disabled={busy || isRefreshing}
                        title="Re-check Ollama runtime, installed models, and embedding readiness"
                        aria-label="Refresh models"
                    >
                        <RotateCcw size={13} className={isRefreshing ? 'spin' : ''} />
                        <span>{isRefreshing ? 'Checking…' : 'Re-check Readiness'}</span>
                    </button>
                    <span className="settings-section-badge">Ollama • {user.domain === 'ecommerce' ? 'E-Commerce' : 'Pharmacy'}</span>
                </div>
            </div>

            {/* 1. Readiness Check Summary (Ollama Runtime + Chat Model + Local Embeddings) */}
            <div
                style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(auto-fit, minmax(175px, 1fr))',
                    gap: '0.6rem',
                    marginBottom: '0.85rem',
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
                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.78rem', fontWeight: 600 }}>
                        {ollamaReady ? <CheckCircle2 size={14} color="#10b981" /> : <AlertCircle size={14} color="#ef4444" />}
                        <span>1. Ollama Runtime</span>
                    </div>
                    <div style={{ fontSize: '0.74rem', opacity: 0.85, marginTop: '0.25rem' }}>
                        {ollamaReady ? 'Available & Connected' : 'Unavailable (Offline)'}
                    </div>
                </div>

                <div
                    style={{
                        padding: '0.65rem 0.75rem',
                        borderRadius: '8px',
                        border: `1px solid ${chatModelReady ? 'rgba(16, 185, 129, 0.35)' : 'rgba(245, 158, 11, 0.4)'}`,
                        background: chatModelReady ? 'rgba(16, 185, 129, 0.08)' : 'rgba(245, 158, 11, 0.08)',
                    }}
                >
                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.78rem', fontWeight: 600 }}>
                        {chatModelReady ? <CheckCircle2 size={14} color="#10b981" /> : <AlertCircle size={14} color="#f59e0b" />}
                        <span>2. Compatible Chat Model</span>
                    </div>
                    <div style={{ fontSize: '0.74rem', opacity: 0.85, marginTop: '0.25rem' }}>
                        {chatModelReady
                            ? `Ready (${state?.ollama?.resolved_model || state?.active_model})`
                            : 'No compatible model installed'}
                    </div>
                </div>

                <div
                    style={{
                        padding: '0.65rem 0.75rem',
                        borderRadius: '8px',
                        border: `1px solid ${embeddingReady ? 'rgba(16, 185, 129, 0.35)' : 'rgba(245, 158, 11, 0.4)'}`,
                        background: embeddingReady ? 'rgba(16, 185, 129, 0.08)' : 'rgba(245, 158, 11, 0.08)',
                    }}
                >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '0.4rem', fontSize: '0.78rem', fontWeight: 600 }}>
                        <span style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                            {embeddingReady ? <CheckCircle2 size={14} color="#10b981" /> : <AlertCircle size={14} color="#f59e0b" />}
                            <span>3. Local Embeddings</span>
                        </span>
                        {!embeddingReady && (
                            <button
                                type="button"
                                className="settings-model-link-btn"
                                onClick={warmEmbeddings}
                                disabled={busy}
                                style={{ fontSize: '0.7rem' }}
                            >
                                Retry
                            </button>
                        )}
                    </div>
                    <div style={{ fontSize: '0.74rem', opacity: 0.85, marginTop: '0.25rem' }}>
                        {embeddingReady
                            ? `Ready (${embeddingInfo?.model?.split('/').pop() || 'multilingual-e5-small'})`
                            : `Status: ${embeddingInfo?.status || 'missing'}`}
                    </div>
                </div>
            </div>

            {/* 2. Hardware Detection & Plain-Language Recommendation Card */}
            <div
                style={{
                    padding: '0.8rem 0.9rem',
                    borderRadius: '8px',
                    border: '1px solid rgba(148, 163, 184, 0.22)',
                    background: 'rgba(15, 23, 42, 0.35)',
                    marginBottom: '0.9rem',
                }}
            >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '0.5rem', marginBottom: '0.45rem' }}>
                    <span style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.8rem', fontWeight: 600 }}>
                        <Cpu size={14} /> Detected Hardware & Recommendation
                    </span>
                    <span className="settings-section-badge" style={{ fontSize: '0.7rem' }}>
                        Recommended: {recommendedModel}
                    </span>
                </div>

                <div
                    style={{
                        display: 'grid',
                        gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))',
                        gap: '0.5rem',
                        fontSize: '0.75rem',
                        marginBottom: '0.55rem',
                    }}
                >
                    <div>
                        <span style={{ opacity: 0.68 }}>CPU:</span>{' '}
                        <strong>{hw?.cpu_cores ? `${hw.cpu_cores} cores` : 'Detected'}</strong>
                    </div>
                    <div>
                        <span style={{ opacity: 0.68 }}>RAM:</span>{' '}
                        <strong>
                            {hw?.ram_mb
                                ? `${formatMbToGb(hw.ram_mb)}${hw.available_ram_mb ? ` (${formatMbToGb(hw.available_ram_mb)} free)` : ''}`
                                : 'System RAM'}
                        </strong>
                    </div>
                    <div>
                        <span style={{ opacity: 0.68 }}>GPU:</span>{' '}
                        <strong>{hw?.gpu_available ? hw.gpu_name || 'Detected GPU' : 'None (CPU mode)'}</strong>
                    </div>
                    <div>
                        <span style={{ opacity: 0.68 }}>VRAM:</span>{' '}
                        <strong>
                            {hw?.gpu_available && hw?.vram_mb
                                ? `${formatMbToGb(hw.vram_mb)}${hw.available_vram_mb ? ` (${formatMbToGb(hw.available_vram_mb)} free)` : ''}`
                                : 'Shared / CPU'}
                        </strong>
                    </div>
                </div>

                <p style={{ margin: 0, fontSize: '0.78rem', lineHeight: 1.45, opacity: 0.9 }}>
                    {hw?.recommendation_reason ||
                        `Based on your ${hw?.gpu_available ? 'GPU and VRAM' : 'CPU and system RAM'}, we recommend ${recommendedModel} for reliable local inference.`}
                </p>
            </div>

            {/* 3. LITE MODE: Guided One-Model Setup + Plain-Language Feature Availability */}
            {isLite && (
                <div
                    style={{
                        padding: '0.9rem',
                        borderRadius: '8px',
                        border: '1px solid rgba(59, 130, 246, 0.3)',
                        background: 'rgba(59, 130, 246, 0.06)',
                        marginBottom: '0.9rem',
                    }}
                >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '0.6rem' }}>
                        <div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: '0.86rem', fontWeight: 600 }}>
                                <Sparkles size={15} /> Recommended Model for Your Computer: <code>{recommendedModel}</code>
                            </div>
                            <div style={{ fontSize: '0.76rem', opacity: 0.85, marginTop: '0.2rem' }}>
                                {isRecommendedInstalled
                                    ? `Downloaded and ready on disk.${state?.active_model === recommendedModel ? ' Currently active.' : ''}`
                                    : 'One-click setup downloads and activates this model for chat and report narratives.'}
                            </div>
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                            {!isRecommendedInstalled ? (
                                <button
                                    type="button"
                                    className="settings-model-action settings-download-btn"
                                    disabled={busy || !ollamaReady}
                                    onClick={() => pullModelByName(recommendedModel, true)}
                                >
                                    <Download size={14} />
                                    <span>
                                        {lastFailedDownloadModel === recommendedModel
                                            ? `Retry ${recommendedModel}`
                                            : `Download ${recommendedModel}`}
                                    </span>
                                </button>
                            ) : !matchesModelTag(state?.active_model || '', [recommendedModel]) ? (
                                <button
                                    type="button"
                                    className="settings-model-action"
                                    disabled={busy}
                                    onClick={() =>
                                        action('select', { model: recommendedModel }, `${recommendedModel} selected as active model`)
                                    }
                                >
                                    Use Recommended Model
                                </button>
                            ) : (
                                <span className="settings-model-active-badge">
                                    <CheckCircle2 size={12} /> Active & Ready
                                </span>
                            )}
                        </div>
                    </div>

                    {downloadProgress && (
                        <div
                            className="settings-download-progress-container"
                            style={{ marginTop: '0.75rem' }}
                            role="progressbar"
                            aria-valuenow={downloadProgress.percent}
                            aria-valuemin={0}
                            aria-valuemax={100}
                        >
                            <div className="settings-download-progress-header">
                                <span className="settings-download-progress-status">
                                    <Loader2 size={13} className="spin" />
                                    <span>{downloadProgress.status}</span>
                                </span>
                                <span className="settings-download-progress-meta">
                                    {downloadProgress.total > 0
                                        ? `${formatBytes(downloadProgress.completed)} / ${formatBytes(downloadProgress.total)} (${downloadProgress.percent}%)`
                                        : downloadProgress.percent > 0
                                          ? `${downloadProgress.percent}%`
                                          : 'Connecting…'}
                                </span>
                            </div>
                            <div className="settings-progress-track">
                                <div
                                    className={`settings-progress-fill ${downloadProgress.total > 0 ? '' : 'indeterminate'}`}
                                    style={{ width: downloadProgress.total > 0 ? `${downloadProgress.percent}%` : undefined }}
                                />
                            </div>
                        </div>
                    )}

                    {lastFailedDownloadModel && !downloadProgress && (
                        <div style={{ marginTop: '0.6rem', display: 'flex', alignItems: 'center', gap: '0.6rem' }}>
                            <button
                                type="button"
                                className="settings-model-action"
                                disabled={busy}
                                onClick={() => pullModelByName(lastFailedDownloadModel, true)}
                            >
                                <RotateCcw size={13} /> Retry Download ({lastFailedDownloadModel})
                            </button>
                        </div>
                    )}

                    {/* Plain-language feature availability without a model vs requiring setup */}
                    <div
                        style={{
                            display: 'grid',
                            gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
                            gap: '0.65rem',
                            marginTop: '0.8rem',
                            paddingTop: '0.75rem',
                            borderTop: '1px solid rgba(148, 163, 184, 0.18)',
                            fontSize: '0.75rem',
                        }}
                    >
                        <div>
                            <div style={{ fontWeight: 600, color: '#10b981', marginBottom: '0.25rem', display: 'flex', alignItems: 'center', gap: '0.3rem' }}>
                                <ShieldCheck size={13} /> Works Anytime (Even Without a Model)
                            </div>
                            <ul style={{ margin: 0, paddingLeft: '1.1rem', lineHeight: 1.45, opacity: 0.9 }}>
                                {featuresWithoutModel.map(item => (
                                    <li key={item}>{item}</li>
                                ))}
                            </ul>
                        </div>
                        <div>
                            <div style={{ fontWeight: 600, color: chatModelReady ? '#10b981' : '#f59e0b', marginBottom: '0.25rem' }}>
                                {chatModelReady ? '✓ Enabled by Local AI Model' : 'Needs Local AI Model Setup'}
                            </div>
                            <ul style={{ margin: 0, paddingLeft: '1.1rem', lineHeight: 1.45, opacity: 0.9 }}>
                                {featuresRequiringSetup.map(item => (
                                    <li key={item}>{item}</li>
                                ))}
                            </ul>
                        </div>
                    </div>
                </div>
            )}

            {/* 4. Active Model Status: Downloaded on Disk vs Loaded in Memory */}
            <p className="settings-model-note">
                Selected model: <strong>{state?.active_model || 'Loading…'}</strong>{' '}
                {ollamaReady && (
                    <span>
                        ({isActiveDownloadedOnDisk ? 'Downloaded on disk' : 'Not on disk'} •{' '}
                        <strong>{isActiveLoadedInMemory ? 'Loaded in RAM/VRAM' : 'Unloaded from memory'}</strong>)
                    </span>
                )}
                .
                {state?.ollama?.resolved_model && state.ollama.resolved_model !== state.active_model
                    ? ` Resolved model for ${user.domain}: ${state.ollama.resolved_model}.`
                    : ''}{' '}
                Roman Urdu chat uses <code>llama3.2:3b</code> when available.
            </p>

            {/* 5. Active Model Selection & Load/Unload Controls */}
            <div className="settings-model-control-box">
                <div className="settings-model-row">
                    <select
                        className="settings-input"
                        aria-label="Installed model"
                        value={selected}
                        onChange={event => setSelected(event.target.value)}
                        disabled={busy || !state || installedModels.length === 0}
                    >
                        {installedModels.length === 0 ? (
                            <option value="">No models downloaded yet</option>
                        ) : (
                            installedModels.map(model => {
                                const isLoaded = matchesModelTag(model, loadedNames);
                                const isCurrentActive = model === state?.active_model;
                                return (
                                    <option key={model} value={model}>
                                        {model}
                                        {isCurrentActive ? ' (Selected)' : ''}
                                        {isLoaded ? ' [Loaded in Memory]' : ' [On Disk]'}
                                    </option>
                                );
                            })
                        )}
                    </select>
                    <button
                        className="settings-model-action"
                        type="button"
                        disabled={busy || !selected || selected === state?.active_model}
                        onClick={() => action('select', { model: selected }, `${selected} selected as active model`)}
                    >
                        Use model
                    </button>
                    {!isLite && (
                        <>
                            <button
                                className="settings-model-action"
                                type="button"
                                disabled={busy || !selected}
                                onClick={() => action('load', { model: selected }, `${selected} loaded into memory`)}
                                title="Pre-warm model in RAM/VRAM"
                            >
                                <Play size={12} /> Load
                            </button>
                            <button
                                className="settings-model-action"
                                type="button"
                                disabled={busy || !selected}
                                onClick={() => action('unload', { model: selected }, `${selected} unloaded from memory`)}
                                title="Evict model from RAM/VRAM"
                            >
                                <Square size={12} /> Unload
                            </button>
                        </>
                    )}
                </div>
            </div>

            {/* 6. Pro Mode (and fallback download controls): Custom Tags, Library Download, and Disk vs Memory List */}
            {!isLite && (
                <>
                    <div className="settings-model-download-section">
                        <div className="settings-model-download-header">
                            <label className="settings-label">Available Models to Download (Ollama)</label>
                            <button
                                type="button"
                                className="settings-model-link-btn"
                                onClick={() => setIsCustomMode(!isCustomMode)}
                            >
                                {isCustomMode ? 'Choose from list' : '+ Custom model name'}
                            </button>
                        </div>

                        <div className="settings-model-row">
                            {isCustomMode ? (
                                <input
                                    className="settings-input"
                                    aria-label="Custom model name to download"
                                    placeholder="e.g. llama3.2:3b or qwen2.5:7b-instruct-q4_K_M"
                                    value={customModelName}
                                    onChange={event => setCustomModelName(event.target.value)}
                                    disabled={busy}
                                />
                            ) : (
                                <select
                                    className="settings-input"
                                    aria-label="Available models to download"
                                    value={selectedDownloadModel}
                                    onChange={event => setSelectedDownloadModel(event.target.value)}
                                    disabled={busy}
                                >
                                    {hw?.recommended_models && hw.recommended_models.length > 0 && (
                                        <optgroup label="⭐ Recommended for your hardware">
                                            {hw.recommended_models.map(model => {
                                                const downloaded = matchesModelTag(model, installedModels);
                                                return (
                                                    <option key={`rec-${model}`} value={model}>
                                                        {model} {downloaded ? '✓ (Downloaded)' : ''}
                                                    </option>
                                                );
                                            })}
                                        </optgroup>
                                    )}
                                    {POPULAR_OLLAMA_MODELS.map(group => (
                                        <optgroup key={group.category} label={group.category}>
                                            {group.models.map(model => {
                                                const downloaded = matchesModelTag(model, installedModels);
                                                return (
                                                    <option key={model} value={model}>
                                                        {model} {downloaded ? '✓ (Downloaded)' : ''}
                                                    </option>
                                                );
                                            })}
                                        </optgroup>
                                    ))}
                                </select>
                            )}
                            <button
                                className="settings-model-action settings-download-btn"
                                type="button"
                                disabled={busy || !targetDownloadModel || isTargetAlreadyDownloaded}
                                onClick={pull}
                            >
                                <Download size={14} />
                                <span>{isTargetAlreadyDownloaded ? 'Downloaded' : 'Download'}</span>
                            </button>
                            {lastFailedDownloadModel && !downloadProgress && (
                                <button
                                    type="button"
                                    className="settings-model-action"
                                    disabled={busy}
                                    onClick={() => pullModelByName(lastFailedDownloadModel, false)}
                                    title={`Retry downloading ${lastFailedDownloadModel}`}
                                >
                                    <RotateCcw size={13} />
                                    <span>Retry</span>
                                </button>
                            )}
                        </div>

                        {downloadProgress && (
                            <div
                                className="settings-download-progress-container"
                                role="progressbar"
                                aria-valuenow={downloadProgress.percent}
                                aria-valuemin={0}
                                aria-valuemax={100}
                            >
                                <div className="settings-download-progress-header">
                                    <span className="settings-download-progress-status">
                                        <Loader2 size={13} className="spin" />
                                        <span>{downloadProgress.status}</span>
                                    </span>
                                    <span className="settings-download-progress-meta">
                                        {downloadProgress.total > 0
                                            ? `${formatBytes(downloadProgress.completed)} / ${formatBytes(downloadProgress.total)} (${downloadProgress.percent}%)`
                                            : downloadProgress.percent > 0
                                              ? `${downloadProgress.percent}%`
                                              : 'Connecting…'}
                                    </span>
                                </div>
                                <div className="settings-progress-track">
                                    <div
                                        className={`settings-progress-fill ${downloadProgress.total > 0 ? '' : 'indeterminate'}`}
                                        style={{ width: downloadProgress.total > 0 ? `${downloadProgress.percent}%` : undefined }}
                                    />
                                </div>
                            </div>
                        )}
                    </div>

                    {/* Downloaded Models on Disk vs Loaded into Memory */}
                    <div className="settings-installed-models-section">
                        <div className="settings-installed-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                            <span className="settings-label">
                                Downloaded Models on Disk ({installedModels.length})
                            </span>
                            <span style={{ fontSize: '0.73rem', opacity: 0.78 }}>
                                Loaded in Memory: <strong>{runningModels.length}</strong>
                            </span>
                        </div>

                        {installedModels.length === 0 ? (
                            <div className="settings-model-empty">
                                <AlertCircle size={15} />
                                <span>No models downloaded yet. Choose a model above to download.</span>
                            </div>
                        ) : (
                            <div className="settings-models-list">
                                {installedModels.map(model => {
                                    const isActive = model === state?.active_model;
                                    const isDeleting = deletingModel === model;
                                    const runningEntry = runningModels.find(rm => matchesModelTag(model, [rm.name]));
                                    const isLoadedInMemory = Boolean(runningEntry);

                                    return (
                                        <div
                                            key={model}
                                            className={`settings-model-item ${isActive ? 'active-model-item' : ''}`}
                                        >
                                            <div className="settings-model-item-info" style={{ flexWrap: 'wrap', gap: '0.4rem' }}>
                                                <span className="settings-model-item-name">{model}</span>
                                                <span
                                                    style={{
                                                        display: 'inline-flex',
                                                        alignItems: 'center',
                                                        gap: '0.25rem',
                                                        fontSize: '0.68rem',
                                                        padding: '0.12rem 0.45rem',
                                                        borderRadius: '999px',
                                                        background: 'rgba(148, 163, 184, 0.14)',
                                                        color: '#cbd5e1',
                                                    }}
                                                    title="Model weights are saved on local disk"
                                                >
                                                    <HardDrive size={11} /> Downloaded
                                                </span>
                                                {isActive && (
                                                    <span className="settings-model-active-badge">
                                                        <CheckCircle2 size={12} /> Selected (Active)
                                                    </span>
                                                )}
                                                {isLoadedInMemory ? (
                                                    <span
                                                        style={{
                                                            display: 'inline-flex',
                                                            alignItems: 'center',
                                                            gap: '0.25rem',
                                                            fontSize: '0.68rem',
                                                            padding: '0.12rem 0.45rem',
                                                            borderRadius: '999px',
                                                            background: 'rgba(16, 185, 129, 0.16)',
                                                            color: '#34d399',
                                                            border: '1px solid rgba(16, 185, 129, 0.35)',
                                                        }}
                                                        title="Model is currently loaded in RAM/VRAM"
                                                    >
                                                        <MemoryStick size={11} /> Loaded in Memory
                                                        {runningEntry?.size_vram_mb
                                                            ? ` (${runningEntry.size_vram_mb} MB VRAM)`
                                                            : runningEntry?.size_mb
                                                              ? ` (${runningEntry.size_mb} MB RAM)`
                                                              : ''}
                                                    </span>
                                                ) : (
                                                    <span
                                                        style={{
                                                            fontSize: '0.68rem',
                                                            padding: '0.12rem 0.45rem',
                                                            borderRadius: '999px',
                                                            background: 'rgba(100, 116, 139, 0.12)',
                                                            color: '#94a3b8',
                                                        }}
                                                    >
                                                        Not Loaded in Memory
                                                    </span>
                                                )}
                                            </div>

                                            <div className="settings-model-item-actions">
                                                {!isActive && (
                                                    <button
                                                        type="button"
                                                        className="settings-model-mini-btn"
                                                        disabled={busy}
                                                        onClick={() =>
                                                            action('select', { model }, `${model} selected as active model`)
                                                        }
                                                        title="Set as active model"
                                                    >
                                                        Use
                                                    </button>
                                                )}
                                                {isLoadedInMemory ? (
                                                    <button
                                                        type="button"
                                                        className="settings-model-mini-btn"
                                                        disabled={busy}
                                                        onClick={() =>
                                                            action('unload', { model }, `${model} unloaded from memory`)
                                                        }
                                                        title="Unload model from RAM/VRAM"
                                                    >
                                                        Unload
                                                    </button>
                                                ) : (
                                                    <button
                                                        type="button"
                                                        className="settings-model-mini-btn"
                                                        disabled={busy}
                                                        onClick={() =>
                                                            action('load', { model }, `${model} loaded into memory`)
                                                        }
                                                        title="Load model into RAM/VRAM"
                                                    >
                                                        Load
                                                    </button>
                                                )}
                                                <button
                                                    type="button"
                                                    className="settings-model-delete-btn"
                                                    disabled={busy || isDeleting}
                                                    onClick={() => deleteModel(model)}
                                                    title={`Delete ${model} from storage`}
                                                    aria-label={`Delete ${model}`}
                                                >
                                                    <Trash2 size={13} />
                                                    <span>{isDeleting ? 'Deleting…' : 'Delete'}</span>
                                                </button>
                                            </div>
                                        </div>
                                    );
                                })}
                            </div>
                        )}
                    </div>
                </>
            )}

            {hw?.recommended_profile && (
                <p className="settings-model-note">
                    Hardware profile: <strong>{hw.recommended_profile.replaceAll('_', ' ')}</strong>.
                    Suggested: {hw.recommended_models?.slice(0, 3).join(', ')}.
                </p>
            )}

            {status && (
                <p className="settings-model-status" role="status">
                    {status}
                </p>
            )}

            {error && (
                <p className="settings-model-error" role="alert">
                    {error}
                </p>
            )}
        </div>
    );
}

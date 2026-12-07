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
    Cloud,
    KeyRound,
    Zap,
    Lock,
} from 'lucide-react';
import { AdvancedSection } from './AdvancedSection';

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

type OnlineProviderOption = {
    id: string;
    label: string;
    base_url: string;
    default_model: string;
    selected_model?: string;
    custom_base_url?: string;
    models: string[];
    docs_url?: string;
    api_key_configured: boolean;
    api_key_source: 'vault' | 'env' | 'none';
    api_key_hint?: string | null;
};

type OnlineConfigState = {
    mode: 'offline' | 'online';
    provider: string;
    provider_label?: string;
    model: string;
    base_url: string;
    effective_base_url?: string;
    api_key_configured: boolean;
    api_key_source: 'vault' | 'env' | 'none';
    api_key_hint?: string | null;
    fallback_to_local: boolean;
    pii_redaction: boolean;
    privacy_acknowledged: boolean;
    ready: boolean;
    providers: OnlineProviderOption[];
};

type ModelState = {
    mode?: 'offline' | 'online';
    online?: OnlineConfigState;
    models: string[];
    active_model: string;
    local_active_model?: string;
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
        category: 'Fast & Lightweight (CPU / Low VRAM)',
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
        category: 'Standard & High Quality (GPU recommended)',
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

    // Hidden Online Cloud LLM Mode access gate (code: 1122)
    const [accessCodeInput, setAccessCodeInput] = useState('');
    const [isOnlineUnlocked, setIsOnlineUnlocked] = useState(false);
    const [accessCodeError, setAccessCodeError] = useState('');

    // Online Cloud LLM Mode state
    const [onlineProvider, setOnlineProvider] = useState('gemini');
    const [onlineModel, setOnlineModel] = useState('gemini-3.1-flash-lite');
    const [onlineCustomModel, setOnlineCustomModel] = useState(false);
    const [onlineBaseUrl, setOnlineBaseUrl] = useState('');
    const [onlineApiKeyInput, setOnlineApiKeyInput] = useState('');
    const [onlineFallbackToLocal, setOnlineFallbackToLocal] = useState(true);
    const [onlinePiiRedaction, setOnlinePiiRedaction] = useState(true);
    const [testingOnline, setTestingOnline] = useState(false);
    const [onlineTestResult, setOnlineTestResult] = useState<{
        ok: boolean;
        latency_ms?: number;
        provider_label?: string;
        model?: string;
        error?: string | null;
    } | null>(null);

    const syncOnlineForm = useCallback((cfg?: OnlineConfigState) => {
        if (!cfg) return;
        setOnlineProvider(cfg.provider || 'gemini');
        setOnlineModel(cfg.model || 'gemini-3.1-flash-lite');
        setOnlineBaseUrl(cfg.base_url || '');
        setOnlineFallbackToLocal(Boolean(cfg.fallback_to_local));
        setOnlinePiiRedaction(cfg.pii_redaction !== false);
        const providerSpec = (cfg.providers || []).find(p => p.id === cfg.provider);
        const presetModels = providerSpec?.models || [];
        setOnlineCustomModel(
            Boolean(cfg.model && presetModels.length > 0 && !presetModels.includes(cfg.model)) ||
            cfg.provider === 'custom'
        );
    }, []);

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
            syncOnlineForm(next.online);
            const localActive = next.local_active_model || next.active_model;
            setSelected(current => {
                if (current && (next.models || []).includes(current)) {
                    return current;
                }
                return localActive;
            });
            const primaryRec =
                next.hardware?.primary_recommendation ||
                next.hardware?.recommended_models?.[0] ||
                'phi4-mini';
            setSelectedDownloadModel(current =>
                current && current !== 'phi4-mini' ? current : primaryRec
            );
            window.dispatchEvent(new Event('models:updated'));
            if (next.mode !== 'online' && next.ollama?.available === false) {
                setError('Offline AI engine (Ollama) is not running. Click "Check Status" to start it.');
            } else {
                setError('');
            }
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        }
    }, [user.domain, syncOnlineForm]);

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
        setStatus('Checking local search engine…');
        try {
            const response = await apiFetch(
                `/api/models/embeddings/warmup?domain=${encodeURIComponent(user.domain)}`,
                { method: 'POST' }
            );
            if (!response.ok) throw new Error(await readError(response));
            const payload = await response.json();
            await refresh(false);
            if (payload.embeddings?.ready) {
                setStatus('Local embeddings verified and ready.');
            } else {
                setError(payload.embeddings?.error || 'Local embeddings could not be loaded.');
            }
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setBusy(false);
        }
    };

    const deleteModel = async (modelName: string) => {
        if (!window.confirm(`Delete "${modelName}" from local storage?`)) {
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
            setStatus(`Deleted ${modelName}.`);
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
        setStatus(`Downloading ${model}…`);
        setDownloadProgress({
            model,
            status: 'Connecting…',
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
                        setStatus(`${model} downloaded.`);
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
            if (!complete) throw new Error('Download ended before completion. Please retry.');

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
                    ? `${model} downloaded and activated.`
                    : `${model} downloaded.`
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

    const inferenceMode: 'offline' | 'online' = state?.mode === 'online' ? 'online' : 'offline';
    const onlineCfg = state?.online;
    const onlineProviders = onlineCfg?.providers || [];
    const activeOnlineProviderSpec = onlineProviders.find(p => p.id === onlineProvider);

    const switchInferenceMode = async (targetMode: 'offline' | 'online') => {
        if (targetMode === inferenceMode) return;
        setBusy(true);
        setError('');
        setStatus('');
        try {
            const resp = await apiFetch('/api/models/mode', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    mode: targetMode,
                    privacy_acknowledged: targetMode === 'online' ? true : undefined,
                }),
            });
            if (!resp.ok) throw new Error(await readError(resp));
            await refresh(false);
            setStatus(
                targetMode === 'online'
                    ? 'Switched to Online AI.'
                    : 'Switched to Offline AI.'
            );
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setBusy(false);
        }
    };

    const handleAccessCodeSubmit = () => {
        if (accessCodeInput.trim() === '1122') {
            setIsOnlineUnlocked(true);
            setAccessCodeInput('');
            setAccessCodeError('');
        } else {
            setAccessCodeError('Invalid code.');
        }
    };

    const handleOnlineProviderChange = (nextProvider: string) => {
        setOnlineProvider(nextProvider);
        setOnlineTestResult(null);
        const spec = onlineProviders.find(p => p.id === nextProvider);
        if (spec) {
            const nextModel = spec.selected_model || spec.default_model || '';
            const presetModels = spec.models || [];
            setOnlineModel(nextModel);
            setOnlineCustomModel(
                nextProvider === 'custom' ||
                presetModels.length === 0 ||
                Boolean(nextModel && !presetModels.includes(nextModel))
            );
            setOnlineBaseUrl(spec.custom_base_url || '');
        }
    };

    const saveOnlineConfig = async (clearKey = false) => {
        setBusy(true);
        setError('');
        setStatus('');
        try {
            const resp = await apiFetch('/api/models/online/config', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    provider: onlineProvider,
                    model: onlineModel.trim(),
                    base_url: onlineBaseUrl.trim(),
                    api_key: !clearKey && onlineApiKeyInput.trim() ? onlineApiKeyInput.trim() : undefined,
                    clear_api_key: clearKey,
                    fallback_to_local: onlineFallbackToLocal,
                    pii_redaction: onlinePiiRedaction,
                }),
            });
            if (!resp.ok) throw new Error(await readError(resp));
            setOnlineApiKeyInput('');
            await refresh(false);
            setStatus(clearKey ? 'Saved API key removed.' : 'Online AI settings saved.');
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setBusy(false);
        }
    };

    const testOnlineConnection = async () => {
        setTestingOnline(true);
        setOnlineTestResult(null);
        setError('');
        try {
            const resp = await apiFetch('/api/models/online/test', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    provider: onlineProvider,
                    model: onlineModel.trim() || undefined,
                    base_url: onlineBaseUrl.trim() || undefined,
                    api_key: onlineApiKeyInput.trim() || undefined,
                }),
            });
            const data = await resp.json();
            setOnlineTestResult(data);
            if (!data.ok && data.error) {
                setError(data.error);
            }
        } catch (err) {
            const msg = err instanceof Error ? err.message : String(err);
            setOnlineTestResult({ ok: false, error: msg });
            setError(msg);
        } finally {
            setTestingOnline(false);
        }
    };

    const hw = state?.hardware || state?.readiness?.hardware;
    const readiness = state?.readiness;
    const ollamaReady = Boolean(state?.ollama?.available);
    const localActiveModel = state?.local_active_model || (inferenceMode === 'offline' ? state?.active_model : '') || '';
    const installedModels = state?.models || [];
    const runningModels = state?.running_models || readiness?.chat_model?.running_models || [];
    const chatModelReady = Boolean(
        ollamaReady && (Boolean(state?.ollama?.resolved_model) || matchesModelTag(localActiveModel, installedModels))
    );
    const embeddingInfo = state?.embeddings || readiness?.embeddings;
    const embeddingReady = Boolean(embeddingInfo?.ready);

    const recommendedModel =
        hw?.primary_recommendation ||
        readiness?.chat_model?.recommended_model ||
        hw?.recommended_models?.[0] ||
        'phi4-mini';

    const isRecommendedInstalled = matchesModelTag(recommendedModel, installedModels);

    const targetDownloadModel = isCustomMode ? customModelName.trim() : selectedDownloadModel.trim();
    const isTargetAlreadyDownloaded = matchesModelTag(targetDownloadModel, installedModels);

    return (
        <div className="settings-section" style={{ gap: '1.1rem' }}>
            {/* Top Header with Simple Status Pill (Always reflects Offline Local AI) */}
            <div className="settings-section-header">
                <span className="settings-section-title">AI Mode</span>
                <div className="settings-header-actions">
                    <span
                        className={`settings-status-pill ${chatModelReady ? 'settings-status-pill--ok' : 'settings-status-pill--warn'}`}
                    >
                        {chatModelReady ? <CheckCircle2 size={12} /> : <AlertCircle size={12} />}
                        <span>{chatModelReady ? 'Ready' : 'Setup needed'}</span>
                    </span>
                    <button
                        type="button"
                        className="settings-refresh-btn"
                        onClick={() => handleManualRefresh(true)}
                        disabled={busy || isRefreshing}
                        title="Check AI status"
                    >
                        <RotateCcw size={12} className={isRefreshing ? 'spin' : ''} />
                        <span>{isRefreshing ? 'Checking…' : 'Check Status'}</span>
                    </button>
                </div>
            </div>

            {/* Offline Mode Card (Only Offline is shown in the main view) */}
            <div className="settings-domain-grid settings-domain-grid--single">
                <div className="settings-domain-card selected" style={{ cursor: 'default' }}>
                    <div className="settings-domain-top">
                        <span className="settings-domain-title">
                            <ShieldCheck size={15} color="#10b981" />
                            Offline (Private)
                        </span>
                        <CheckCircle2 size={15} color="#10b981" />
                    </div>
                    <p className="settings-domain-desc">
                        Works without internet. Data stays on this PC.
                    </p>
                </div>
            </div>

            {/* ESSENTIAL OFFLINE CONTROLS (Always shown with user's custom/selected offline model) */}
            <div className="settings-panel-card">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.6rem' }}>
                    <div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: 'var(--text-size-control)', fontWeight: 600 }}>
                            <Sparkles size={15} color="var(--brand-green)" />
                            <span>
                                {chatModelReady
                                    ? `Active Offline AI: ${localActiveModel || recommendedModel}`
                                    : `Recommended AI: ${recommendedModel}`}
                            </span>
                        </div>
                        <p className="settings-model-note" style={{ marginTop: '0.2rem' }}>
                            {isRecommendedInstalled || chatModelReady
                                ? 'Downloaded on this computer and ready to use offline.'
                                : 'Download once to enable offline AI chat and summaries.'}
                        </p>
                    </div>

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
                                    ? 'Retry Download'
                                    : `Download ${recommendedModel}`}
                            </span>
                        </button>
                    ) : !matchesModelTag(localActiveModel, [recommendedModel]) ? (
                        <button
                            type="button"
                            className="settings-model-action settings-download-btn"
                            disabled={busy}
                            onClick={() =>
                                action('select', { model: recommendedModel }, `${recommendedModel} is now active.`)
                            }
                        >
                            Use {recommendedModel}
                        </button>
                    ) : (
                        <span className="settings-model-active-badge">
                            <CheckCircle2 size={12} /> Active
                        </span>
                    )}
                </div>

                {installedModels.length > 1 && (
                    <div className="settings-form-group">
                        <label className="settings-label">Switch Downloaded AI Model</label>
                        <div className="settings-model-row">
                            <select
                                className="settings-input"
                                aria-label="Installed model"
                                value={selected}
                                onChange={event => setSelected(event.target.value)}
                                disabled={busy || !state}
                            >
                                {installedModels.map(model => (
                                    <option key={model} value={model}>
                                        {model}{model === localActiveModel ? ' (Active)' : ''}
                                    </option>
                                ))}
                            </select>
                            <button
                                className="settings-model-action"
                                type="button"
                                disabled={busy || !selected || selected === localActiveModel}
                                onClick={() => action('select', { model: selected }, `${selected} is now active.`)}
                            >
                                Use
                            </button>
                        </div>
                    </div>
                )}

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

            {/* ADVANCED OFFLINE CONTROLS */}
            <AdvancedSection label="Advanced offline settings" badge="Models, memory & hardware">
                {/* Readiness Breakdown */}
                <div className="settings-readiness-grid">
                    <div className={`settings-readiness-item ${ollamaReady ? 'settings-readiness-item--ok' : 'settings-readiness-item--err'}`}>
                        <div style={{ fontSize: 'var(--text-size-label)', fontWeight: 600 }}>Ollama Engine</div>
                        <div style={{ fontSize: 'var(--text-size-meta)', color: 'var(--text-secondary)', marginTop: 2 }}>
                            {ollamaReady ? 'Running' : 'Offline'}
                        </div>
                    </div>
                    <div className={`settings-readiness-item ${chatModelReady ? 'settings-readiness-item--ok' : 'settings-readiness-item--warn'}`}>
                        <div style={{ fontSize: 'var(--text-size-label)', fontWeight: 600 }}>Chat Model</div>
                        <div style={{ fontSize: 'var(--text-size-meta)', color: 'var(--text-secondary)', marginTop: 2 }}>
                            {chatModelReady ? state?.ollama?.resolved_model || localActiveModel : 'None installed'}
                        </div>
                    </div>
                    <div className={`settings-readiness-item ${embeddingReady ? 'settings-readiness-item--ok' : 'settings-readiness-item--warn'}`}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 'var(--text-size-label)', fontWeight: 600 }}>
                            <span>Local Embeddings</span>
                            {!embeddingReady && (
                                <button
                                    type="button"
                                    className="settings-model-link-btn"
                                    onClick={warmEmbeddings}
                                    disabled={busy}
                                >
                                    Retry
                                </button>
                            )}
                        </div>
                        <div style={{ fontSize: 'var(--text-size-meta)', color: 'var(--text-secondary)', marginTop: 2 }}>
                            {embeddingReady ? 'Ready' : embeddingInfo?.status || 'Missing'}
                        </div>
                    </div>
                </div>

                {/* Hardware Info */}
                <div className="settings-subcard">
                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', fontSize: 'var(--text-size-label)', fontWeight: 600, marginBottom: '0.4rem' }}>
                        <Cpu size={14} /> Detected Hardware
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))', gap: '0.45rem', fontSize: 'var(--text-size-meta)' }}>
                        <div>
                            <span style={{ color: 'var(--text-tertiary)' }}>CPU:</span>{' '}
                            <strong>{hw?.cpu_cores ? `${hw.cpu_cores} cores` : 'Detected'}</strong>
                        </div>
                        <div>
                            <span style={{ color: 'var(--text-tertiary)' }}>RAM:</span>{' '}
                            <strong>{hw?.ram_mb ? formatMbToGb(hw.ram_mb) : 'System RAM'}</strong>
                        </div>
                        <div>
                            <span style={{ color: 'var(--text-tertiary)' }}>GPU:</span>{' '}
                            <strong>{hw?.gpu_available ? hw.gpu_name || 'GPU' : 'CPU mode'}</strong>
                        </div>
                        <div>
                            <span style={{ color: 'var(--text-tertiary)' }}>VRAM:</span>{' '}
                            <strong>{hw?.gpu_available && hw?.vram_mb ? formatMbToGb(hw.vram_mb) : 'Shared'}</strong>
                        </div>
                    </div>
                </div>

                {/* Download Other Models */}
                <div className="settings-model-download-section">
                    <div className="settings-model-download-header">
                        <label className="settings-label">Download Another Model</label>
                        <button
                            type="button"
                            className="settings-model-link-btn"
                            onClick={() => setIsCustomMode(!isCustomMode)}
                        >
                            {isCustomMode ? 'Choose from list' : '+ Custom tag'}
                        </button>
                    </div>
                    <div className="settings-model-row">
                        {isCustomMode ? (
                            <input
                                className="settings-input"
                                placeholder="e.g. llama3.2:3b or qwen2.5:7b"
                                value={customModelName}
                                onChange={event => setCustomModelName(event.target.value)}
                                disabled={busy}
                            />
                        ) : (
                            <select
                                className="settings-input"
                                value={selectedDownloadModel}
                                onChange={event => setSelectedDownloadModel(event.target.value)}
                                disabled={busy}
                            >
                                {hw?.recommended_models && hw.recommended_models.length > 0 && (
                                    <optgroup label="Recommended for your PC">
                                        {hw.recommended_models.map(model => {
                                            const downloaded = matchesModelTag(model, installedModels);
                                            return (
                                                <option key={`rec-${model}`} value={model}>
                                                    {model} {downloaded ? '✓' : ''}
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
                                                    {model} {downloaded ? '✓' : ''}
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
                            <Download size={13} />
                            <span>{isTargetAlreadyDownloaded ? 'Downloaded' : 'Download'}</span>
                        </button>
                    </div>
                </div>

                {/* Installed Models List */}
                <div className="settings-installed-models-section">
                    <div className="settings-installed-header">
                        <span className="settings-label">Downloaded Models ({installedModels.length})</span>
                        <span style={{ fontSize: 'var(--text-size-meta)', color: 'var(--text-tertiary)' }}>
                            Loaded in RAM: <strong>{runningModels.length}</strong>
                        </span>
                    </div>

                    {installedModels.length === 0 ? (
                        <div className="settings-model-empty">
                            <AlertCircle size={14} />
                            <span>No local models downloaded yet.</span>
                        </div>
                    ) : (
                        <div className="settings-models-list">
                            {installedModels.map(model => {
                                const isActive = model === localActiveModel;
                                const isDeleting = deletingModel === model;
                                const runningEntry = runningModels.find(rm => matchesModelTag(model, [rm.name]));
                                const isLoadedInMemory = Boolean(runningEntry);

                                return (
                                    <div
                                        key={model}
                                        className={`settings-model-item ${isActive ? 'active-model-item' : ''}`}
                                    >
                                        <div className="settings-model-item-info">
                                            <span className="settings-model-item-name">{model}</span>
                                            {isActive && (
                                                <span className="settings-model-active-badge">Active</span>
                                            )}
                                            <span style={{ fontSize: 'var(--text-size-meta)', color: 'var(--text-tertiary)', display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                                                {isLoadedInMemory ? (
                                                    <>
                                                        <MemoryStick size={11} /> Loaded
                                                    </>
                                                ) : (
                                                    <>
                                                        <HardDrive size={11} /> On disk
                                                    </>
                                                )}
                                            </span>
                                        </div>

                                        <div className="settings-model-item-actions">
                                            {!isActive && (
                                                <button
                                                    type="button"
                                                    className="settings-model-mini-btn"
                                                    disabled={busy}
                                                    onClick={() => action('select', { model }, `${model} is now active.`)}
                                                >
                                                    Use
                                                </button>
                                            )}
                                            {isLoadedInMemory ? (
                                                <button
                                                    type="button"
                                                    className="settings-model-mini-btn"
                                                    disabled={busy}
                                                    onClick={() => action('unload', { model }, `${model} unloaded.`)}
                                                    title="Free RAM/VRAM"
                                                >
                                                    <Square size={10} /> Unload
                                                </button>
                                            ) : (
                                                <button
                                                    type="button"
                                                    className="settings-model-mini-btn"
                                                    disabled={busy}
                                                    onClick={() => action('load', { model }, `${model} loaded.`)}
                                                    title="Pre-load into RAM/VRAM"
                                                >
                                                    <Play size={10} /> Load
                                                </button>
                                            )}
                                            <button
                                                type="button"
                                                className="settings-model-delete-btn"
                                                disabled={busy || isDeleting}
                                                onClick={() => deleteModel(model)}
                                                aria-label={`Delete ${model}`}
                                            >
                                                <Trash2 size={12} />
                                            </button>
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                    )}
                </div>
            </AdvancedSection>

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

            {/* HIDDEN ONLINE MODE ACCESS GATE AT END OF AI ASSISTANT TAB */}
            {!isOnlineUnlocked ? (
                <div className="settings-code-gate">
                    <div className="settings-code-row">
                        <input
                            type="password"
                            className="settings-input settings-code-input"
                            value={accessCodeInput}
                            onChange={e => {
                                setAccessCodeInput(e.target.value);
                                if (accessCodeError) setAccessCodeError('');
                            }}
                            onKeyDown={e => {
                                if (e.key === 'Enter') {
                                    e.preventDefault();
                                    handleAccessCodeSubmit();
                                }
                            }}
                            placeholder="Enter code"
                            aria-label="Access code"
                            autoComplete="off"
                        />
                        <button
                            type="button"
                            className="settings-model-action"
                            onClick={handleAccessCodeSubmit}
                            disabled={!accessCodeInput.trim()}
                        >
                            Enter
                        </button>
                    </div>
                    {accessCodeError && (
                        <p className="settings-model-error" role="alert" style={{ marginTop: '0.35rem' }}>
                            {accessCodeError}
                        </p>
                    )}
                </div>
            ) : (
                <div className="settings-hidden-online-panel">
                    {/* Online Mode On/Off Toggle Header */}
                    <div className="settings-hidden-online-header">
                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                            <Cloud size={15} color="#3b82f6" />
                            <span style={{ fontSize: 'var(--text-size-control)', fontWeight: 600 }}>
                                Online AI Mode
                            </span>
                            <span
                                className={`settings-status-pill ${
                                    inferenceMode === 'online' ? 'settings-status-pill--ok' : 'settings-status-pill--warn'
                                }`}
                            >
                                {inferenceMode === 'online' ? 'ON' : 'OFF'}
                            </span>
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem' }}>
                            <button
                                type="button"
                                role="switch"
                                aria-checked={inferenceMode === 'online'}
                                aria-label="Toggle Online AI Mode"
                                disabled={busy}
                                className={`settings-toggle-switch ${inferenceMode === 'online' ? 'is-on' : ''}`}
                                onClick={() =>
                                    switchInferenceMode(inferenceMode === 'online' ? 'offline' : 'online')
                                }
                            >
                                <span className="settings-toggle-thumb" />
                                <span className="settings-toggle-label">
                                    {inferenceMode === 'online' ? 'ON' : 'OFF'}
                                </span>
                            </button>

                            <button
                                type="button"
                                className="settings-refresh-btn"
                                onClick={() => {
                                    setIsOnlineUnlocked(false);
                                    setAccessCodeInput('');
                                    setAccessCodeError('');
                                }}
                                title="Hide online options"
                            >
                                <Lock size={12} />
                                <span>Hide</span>
                            </button>
                        </div>
                    </div>

                    <p className="settings-model-note">
                        {inferenceMode === 'online'
                            ? 'Online mode is active in the background. RAG tries Groq → Gemini → your selected offline model automatically.'
                            : 'Offline mode is active. Toggle ON to automatically switch to Online mode (Groq → Gemini → Offline fallback).'}
                    </p>

                    {/* ESSENTIAL ONLINE CONTROLS */}
                    <div className="settings-panel-card">
                        <div className="settings-form-row">
                            <div className="settings-form-group">
                                <label className="settings-label">AI Service</label>
                                <select
                                    className="settings-input"
                                    value={onlineProvider}
                                    onChange={e => handleOnlineProviderChange(e.target.value)}
                                    disabled={busy}
                                >
                                    {onlineProviders.map(p => (
                                        <option key={p.id} value={p.id}>
                                            {p.label} {p.api_key_configured ? '✓' : ''}
                                        </option>
                                    ))}
                                </select>
                            </div>

                            <div className="settings-form-group">
                                <label className="settings-label">
                                    <KeyRound size={12} />
                                    API Key {activeOnlineProviderSpec?.api_key_configured ? '(Saved)' : ''}
                                </label>
                                <input
                                    type="password"
                                    className="settings-input"
                                    value={onlineApiKeyInput}
                                    onChange={e => setOnlineApiKeyInput(e.target.value)}
                                    placeholder={
                                        activeOnlineProviderSpec?.api_key_configured
                                            ? `Saved (${activeOnlineProviderSpec.api_key_hint || '••••'}) — leave blank to keep`
                                            : 'Paste your API key'
                                    }
                                    disabled={busy}
                                    autoComplete="off"
                                />
                            </div>
                        </div>

                        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '0.5rem' }}>
                            <button
                                type="button"
                                className="settings-model-action settings-download-btn"
                                disabled={busy || testingOnline}
                                onClick={() => saveOnlineConfig(false)}
                            >
                                Save
                            </button>
                            <button
                                type="button"
                                className="settings-model-action"
                                disabled={busy || testingOnline}
                                onClick={testOnlineConnection}
                            >
                                {testingOnline ? <Loader2 size={13} className="spin" /> : <Zap size={13} />}
                                <span>{testingOnline ? 'Testing…' : 'Test Connection'}</span>
                            </button>
                            {activeOnlineProviderSpec?.api_key_source === 'vault' && (
                                <button
                                    type="button"
                                    className="settings-model-delete-btn"
                                    disabled={busy || testingOnline}
                                    onClick={() => saveOnlineConfig(true)}
                                    title="Remove saved API key"
                                >
                                    <Trash2 size={13} /> Clear Key
                                </button>
                            )}
                        </div>

                        {onlineTestResult && (
                            <div
                                className={`settings-readiness-item ${
                                    onlineTestResult.ok ? 'settings-readiness-item--ok' : 'settings-readiness-item--err'
                                }`}
                                style={{ fontSize: 'var(--text-size-label)' }}
                            >
                                {onlineTestResult.ok
                                    ? `Connected (${onlineTestResult.latency_ms} ms)`
                                    : `Connection failed: ${onlineTestResult.error || 'Unknown error'}`}
                            </div>
                        )}
                    </div>

                    {/* ADVANCED ONLINE CONTROLS */}
                    <AdvancedSection label="Advanced AI settings" badge="Model, privacy & endpoints">
                        <div className="settings-form-row">
                            <div className="settings-form-group">
                                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                                    <label className="settings-label">Model</label>
                                    {(activeOnlineProviderSpec?.models?.length || 0) > 0 && (
                                        <button
                                            type="button"
                                            className="settings-model-link-btn"
                                            onClick={() => setOnlineCustomModel(prev => !prev)}
                                        >
                                            {onlineCustomModel ? 'Use preset' : '+ Custom ID'}
                                        </button>
                                    )}
                                </div>
                                {onlineCustomModel || !(activeOnlineProviderSpec?.models?.length) ? (
                                    <input
                                        type="text"
                                        className="settings-input"
                                        value={onlineModel}
                                        onChange={e => setOnlineModel(e.target.value)}
                                        placeholder="e.g. gemini-2.5-flash"
                                        disabled={busy}
                                    />
                                ) : (
                                    <select
                                        className="settings-input"
                                        value={onlineModel}
                                        onChange={e => setOnlineModel(e.target.value)}
                                        disabled={busy}
                                    >
                                        {activeOnlineProviderSpec.models.map(m => (
                                            <option key={m} value={m}>
                                                {m}
                                            </option>
                                        ))}
                                    </select>
                                )}
                            </div>

                            <div className="settings-form-group">
                                <label className="settings-label">
                                    Base URL {onlineProvider === 'custom' ? '(Required)' : '(Optional)'}
                                </label>
                                <input
                                    type="text"
                                    className="settings-input"
                                    value={onlineBaseUrl}
                                    onChange={e => setOnlineBaseUrl(e.target.value)}
                                    placeholder={activeOnlineProviderSpec?.base_url || 'https://api.example.com/v1'}
                                    disabled={busy}
                                />
                            </div>
                        </div>

                        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.45rem' }}>
                            <label className="settings-checkbox-label">
                                <input
                                    type="checkbox"
                                    checked={onlinePiiRedaction}
                                    onChange={e => setOnlinePiiRedaction(e.target.checked)}
                                    disabled={busy}
                                />
                                <span>Hide personal info (CNIC, phone, email) before sending online</span>
                            </label>
                            <label className="settings-checkbox-label">
                                <input
                                    type="checkbox"
                                    checked={onlineFallbackToLocal}
                                    onChange={e => setOnlineFallbackToLocal(e.target.checked)}
                                    disabled={busy}
                                />
                                <span>Use offline local AI if internet fails (always enabled in fallback chain)</span>
                            </label>
                        </div>

                        {/* System Readiness Details */}
                        <div className="settings-readiness-grid">
                            <div className={`settings-readiness-item ${activeOnlineProviderSpec?.api_key_configured ? 'settings-readiness-item--ok' : 'settings-readiness-item--warn'}`}>
                                <div style={{ fontSize: 'var(--text-size-label)', fontWeight: 600 }}>API Key</div>
                                <div style={{ fontSize: 'var(--text-size-meta)', color: 'var(--text-secondary)', marginTop: 2 }}>
                                    {activeOnlineProviderSpec?.api_key_configured
                                        ? `${activeOnlineProviderSpec.api_key_source === 'vault' ? 'Encrypted Vault' : '.env'} ${activeOnlineProviderSpec.api_key_hint || ''}`
                                        : 'Not configured'}
                                </div>
                            </div>

                            <div className={`settings-readiness-item ${onlineCfg?.ready ? 'settings-readiness-item--ok' : 'settings-readiness-item--warn'}`}>
                                <div style={{ fontSize: 'var(--text-size-label)', fontWeight: 600 }}>Fallback Chain</div>
                                <div style={{ fontSize: 'var(--text-size-meta)', color: 'var(--text-secondary)', marginTop: 2, wordBreak: 'break-word' }}>
                                    Groq → Gemini → {localActiveModel || 'Offline'}
                                </div>
                            </div>

                            <div className={`settings-readiness-item ${embeddingReady ? 'settings-readiness-item--ok' : 'settings-readiness-item--warn'}`}>
                                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 'var(--text-size-label)', fontWeight: 600 }}>
                                    <span>Local Search</span>
                                    {!embeddingReady && (
                                        <button
                                            type="button"
                                            className="settings-model-link-btn"
                                            onClick={warmEmbeddings}
                                            disabled={busy}
                                        >
                                            Retry
                                        </button>
                                    )}
                                </div>
                                <div style={{ fontSize: 'var(--text-size-meta)', color: 'var(--text-secondary)', marginTop: 2 }}>
                                    {embeddingReady ? 'Ready' : embeddingInfo?.status || 'Missing'}
                                </div>
                            </div>
                        </div>

                        <div>
                            <button
                                type="button"
                                className="settings-model-action settings-download-btn"
                                disabled={busy || testingOnline}
                                onClick={() => saveOnlineConfig(false)}
                            >
                                Save Advanced Settings
                            </button>
                        </div>
                    </AdvancedSection>
                </div>
            )}
        </div>
    );
}

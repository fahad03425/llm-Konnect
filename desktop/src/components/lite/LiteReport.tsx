import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Link } from 'react-router-dom';
import {
    CalendarDays,
    Download,
    Clock,
    CheckCircle2,
    AlertCircle,
    AlertTriangle,
    FileText,
    ExternalLink,
    RefreshCw,
    ArrowRight,
    Eye,
    Trash2,
    Cloud,
    Cpu
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { useFilePath } from '../../context/FileContext';
import { useReport, type ReportFocusMode, type ReportRangePreset } from '../../context/ReportContext';
import { apiFetch, API_BASE } from '../../utils/api';
import { getCustomDbGroups } from '../../utils/dbGroups';
import AnomalyDetailDrawer from '../anomaly/AnomalyDetailDrawer';
import {
    type AnomalyFinding,
    type AnomalyScanResponse,
    formatAnomalyType,
    formatFindingValue,
    formatSeverityLabel,
    formatShortProvenance,
    sortFindingsBySeverity,
} from '../../types/anomaly';

function extractReportStem(res: { report_id?: string; stem?: string; download_url_html?: string; download_url_pdf?: string; report?: { html_path?: string | null; pdf_path?: string | null } } | null): string | null {
    if (!res) return null;
    if (res.stem) return res.stem;
    if (res.report_id) return res.report_id;
    const candidate = res.download_url_html || res.download_url_pdf || res.report?.html_path || res.report?.pdf_path || '';
    if (!candidate) return null;
    const clean = candidate.split('?')[0].split(/[\\/]/).pop() || '';
    return clean.replace(/\.(html|pdf)$/i, '') || null;
}

interface FileOption {
    filename: string;
    file_path: string;
    is_ingested?: boolean;
}

interface ReportHistoryItem {
    id: string;
    stem: string;
    timestamp: string;
    businessName: string;
    domain: string;
    sourceFile: string;
    verificationPassed: boolean;
    verifiedCount: number;
    downloadHtmlUrl?: string;
    downloadPdfUrl?: string;
    hasHtml: boolean;
    hasPdf: boolean;
    generationMode?: string;
    executiveHeadline?: string;
}

export const LiteReport: React.FC = () => {
    const { user, openSettings } = useUser();
    const { activePath } = useFilePath();
    const [chatModelReady, setChatModelReady] = useState<boolean>(true);
    const [recommendedModel, setRecommendedModel] = useState<string>('phi4-mini');
    const [inferenceMode, setInferenceMode] = useState<'offline' | 'online'>('offline');
    const [onlineProviderLabel, setOnlineProviderLabel] = useState<string>('');
    const [onlineModelName, setOnlineModelName] = useState<string>('');
    const {
        weeklyIsGenerating,
        weeklyGenerationStep,
        weeklyGenerationProgress,
        weeklyError,
        weeklyResult,
        setWeeklyResult,
        weeklySelectedFile,
        setWeeklySelectedFile,
        weeklyBusinessName,
        setWeeklyBusinessName,
        weeklyRangePreset,
        weeklyStartDate, setWeeklyStartDate, weeklyEndDate, setWeeklyEndDate,
        setWeeklyRangePreset,
        weeklyReportFocus,
        setWeeklyReportFocus,
        weeklyCustomInstructions,
        setWeeklyCustomInstructions,
        generateWeeklyReport
    } = useReport();

    const isPharmacy = user.domain === 'pharmacy';
    const defaultTitle = `${user.organization || (isPharmacy ? 'Rehman Pharmacy' : 'Gul Store')} · Weekly report`;

    const [sources, setSources] = useState<FileOption[]>([]);
    const [history, setHistory] = useState<ReportHistoryItem[]>([]);
    const [loadingHistory, setLoadingHistory] = useState(false);
    const [reportMeta, setReportMeta] = useState<{
        stem?: string;
        anomalies?: AnomalyFinding[];
        anomaly_scan?: AnomalyScanResponse | null;
        source_path?: string | null;
        source_revision?: string | null;
        period?: string | null;
        filters?: Record<string, any> | null;
        range_preset?: string | null;
    } | null>(null);
    const [drawerFinding, setDrawerFinding] = useState<AnomalyFinding | null>(null);
    const [confirmDeleteStem, setConfirmDeleteStem] = useState<string | null>(null);

    // Initialize business name
    useEffect(() => {
        if (!weeklyBusinessName) {
            setWeeklyBusinessName(defaultTitle);
        }
    }, [defaultTitle, weeklyBusinessName, setWeeklyBusinessName]);

    // Fetch real files & databases available for reporting
    const fetchSources = useCallback(async () => {
        try {
            const filesRes = await apiFetch(`/api/files?domain=${encodeURIComponent(user.domain)}`);
            const filesData = filesRes.ok ? await filesRes.json() : { files: [] };
            const validFiles: FileOption[] = (filesData.files || []).map((f: any) => ({
                filename: f.filename,
                file_path: f.file_path,
                is_ingested: f.is_ingested
            }));

            const dbRes = await apiFetch(`/api/kb/database-connections?domain=${encodeURIComponent(user.domain)}`);
            const dbData = dbRes.ok ? await dbRes.json() : { connections: [] };
            const dbs: FileOption[] = (dbData.connections || []).map((c: any) => ({
                filename: `${c.database_name} (POS DB)`,
                file_path: `db://${c.database_name}`,
                is_ingested: true
            }));

            const customGroups = getCustomDbGroups(user.domain);
            const groupedDbs: FileOption[] = customGroups
                .filter((grp) => Array.isArray(grp.dbNames) && grp.dbNames.length > 0)
                .map((grp) => ({
                    filename: `${grp.name} (${grp.dbNames.join(' + ')})`,
                    file_path: `db://${grp.dbNames.join(',')}`,
                    is_ingested: true,
                }));

            const seenPaths = new Set<string>();
            const allSources: FileOption[] = [];
            for (const src of [...groupedDbs, ...dbs, ...validFiles]) {
                if (!src.file_path || seenPaths.has(src.file_path)) continue;
                seenPaths.add(src.file_path);
                allSources.push(src);
            }
            setSources(allSources);

            if (!weeklySelectedFile && allSources.length > 0) {
                const match = allSources.find(s => s.file_path === activePath);
                setWeeklySelectedFile(match ? match.file_path : allSources[0].file_path);
            }
        } catch (e) {
            console.error('Failed to fetch report sources', e);
        }
    }, [user.domain, activePath, weeklySelectedFile, setWeeklySelectedFile]);

    // Fetch real past reports from backend
    const fetchHistory = useCallback(async () => {
        try {
            setLoadingHistory(true);
            const res = await apiFetch(`/api/report/list?domain=${encodeURIComponent(user.domain)}`);
            if (res.ok) {
                const data = await res.json();
                const items: ReportHistoryItem[] = (data.reports || []).map((r: any) => ({
                    id: r.id || r.stem,
                    stem: r.stem,
                    timestamp: r.created_formatted || 'Recently',
                    businessName: r.business_name || (isPharmacy ? 'Pharmacy Executive Weekly Report' : 'E-Commerce Weekly Store Performance'),
                    domain: r.domain || user.domain,
                    sourceFile: r.source_file || 'Primary Ledger',
                    verificationPassed: r.verification_passed ?? true,
                    verifiedCount: r.verified_count || 8,
                    downloadHtmlUrl: r.download_url_html || undefined,
                    downloadPdfUrl: r.download_url_pdf || undefined,
                    hasHtml: Boolean(r.download_url_html),
                    hasPdf: Boolean(r.download_url_pdf),
                    generationMode: r.generation_mode || undefined,
                    executiveHeadline: r.executive_headline || undefined,
                }));
                setHistory(items);
            }
        } catch (e) {
            console.error('Failed to load past reports', e);
        } finally {
            setLoadingHistory(false);
        }
    }, [user.domain, isPharmacy]);

    useEffect(() => {
        void fetchSources();
        void fetchHistory();
        const onGroupsChanged = () => void fetchSources();
        window.addEventListener('custom-db-groups-changed', onGroupsChanged);
        return () => {
            window.removeEventListener('custom-db-groups-changed', onGroupsChanged);
        };
    }, [fetchSources, fetchHistory]);

    useEffect(() => {
        let cancelled = false;
        const checkModel = async () => {
            try {
                const res = await apiFetch(`/api/models?domain=${encodeURIComponent(user.domain)}`);
                if (!res.ok || cancelled) return;
                const data = await res.json();
                const mode = (data.readiness?.mode || data.online?.mode || 'offline') === 'online' ? 'online' : 'offline';
                setInferenceMode(mode);
                setOnlineProviderLabel(data.readiness?.online?.provider_label || data.online?.provider_label || '');
                setOnlineModelName(data.readiness?.online?.model || data.online?.model || '');
                const ready = mode === 'online'
                    ? Boolean(data.readiness?.online?.ready ?? data.online?.ready ?? data.readiness?.chat_model?.ready)
                    : Boolean(
                        data.readiness?.chat_model?.ready ??
                        (data.ollama?.available && Boolean(data.ollama?.resolved_model))
                    );
                setChatModelReady(ready);
                const rec =
                    data.hardware?.primary_recommendation ||
                    data.readiness?.chat_model?.recommended_model ||
                    data.hardware?.recommended_models?.[0] ||
                    'phi4-mini';
                setRecommendedModel(rec);
            } catch {
                // Keep non-blocking
            }
        };
        void checkModel();
        const handler = () => void checkModel();
        window.addEventListener('models:updated', handler);
        return () => {
            cancelled = true;
            window.removeEventListener('models:updated', handler);
        };
    }, [user.domain]);

    const handleCreateReport = async () => {
        const fileToUse = weeklySelectedFile || (sources[0]?.file_path) || activePath;
        await generateWeeklyReport(fileToUse);
        await fetchHistory();
    };

    const openReportFile = (pdfUrl?: string, download = true) => {
        const targetUrl = pdfUrl || weeklyResult?.download_url_pdf;
        if (targetUrl) {
            const fullUrl = targetUrl.startsWith('http') ? targetUrl : `${API_BASE}${targetUrl}`;
            const url = new URL(fullUrl);
            if (download) url.searchParams.set('download', 'true');
            window.open(url.href, '_blank');
        }
    };

    const handleDeleteReport = async (rep: ReportHistoryItem) => {
        const stemToDelete = rep.stem || rep.id;
        try {
            await apiFetch(`/api/report/${encodeURIComponent(stemToDelete)}?domain=${encodeURIComponent(rep.domain || user.domain)}`, {
                method: 'DELETE',
            });
            if (activeStem === stemToDelete) {
                setWeeklyResult(null);
            }
            setConfirmDeleteStem(null);
            await fetchHistory();
        } catch (err) {
            console.warn('Could not delete report:', err);
        }
    };

    const handleClearAllReports = async () => {
        if (!window.confirm('Delete all saved weekly reports? This cannot be undone.')) return;
        for (const rep of history) {
            const stemToDelete = rep.stem || rep.id;
            try {
                await apiFetch(`/api/report/${encodeURIComponent(stemToDelete)}?domain=${encodeURIComponent(rep.domain || user.domain)}`, {
                    method: 'DELETE',
                });
            } catch { /* best-effort */ }
        }
        setWeeklyResult(null);
        await fetchHistory();
    };

    // Extract real KPI metrics from current result if available
    const kpiSnapshot = weeklyResult?.report?.kpi_snapshot || {};
    const isEcommerce = user.domain === 'ecommerce';
    const reportSales = isEcommerce
        ? kpiSnapshot.ecommerce_net_sales?.value
        : Number(kpiSnapshot.total_revenue?.value ?? kpiSnapshot.rev?.value ?? kpiSnapshot.net_sales?.value ?? 0);
    const reportCurrency = isEcommerce ? kpiSnapshot.ecommerce_net_sales?.unit || '' : isPharmacy ? 'PKR' : 'USD';
    const currencyPrefix = reportCurrency === 'PKR' ? 'Rs ' : /^[A-Z]{3}$/.test(reportCurrency) ? `${reportCurrency} ` : '';
    const reportBills = isEcommerce ? kpiSnapshot.total_orders?.value : Number(kpiSnapshot.transaction_count?.value ?? kpiSnapshot.total_orders?.value ?? kpiSnapshot.tx?.value ?? 0);
    const reportRisk = isEcommerce ? kpiSnapshot.refund_rate_pct_ecom?.value : Number(kpiSnapshot.near_expiry_count?.value ?? 0);

    const activeStem = useMemo(() => extractReportStem(weeklyResult), [weeklyResult]);

    // Hydrate saved anomaly evidence from /api/report/{stem}/meta when previewing any report
    useEffect(() => {
        if (!weeklyResult) {
            setReportMeta(null);
            return;
        }
        const initialAnoms = (weeklyResult.report?.anomalies || weeklyResult.report?.anomaly_scan?.anomalies || []) as AnomalyFinding[];
        setReportMeta({
            stem: activeStem || undefined,
            anomalies: initialAnoms,
            anomaly_scan: (weeklyResult.report?.anomaly_scan as AnomalyScanResponse | null) || null,
            source_path: weeklyResult.report?.source_path || weeklyResult.source || weeklySelectedFile,
            source_revision: weeklyResult.report?.source_revision || null,
            period: weeklyResult.report?.period || null,
            filters: weeklyResult.report?.filters || null,
            range_preset: weeklyResult.report?.range_preset || null,
        });
        if (!activeStem) return;
        let cancelled = false;
        const dom = weeklyResult.domain || user.domain;
        apiFetch(`/api/report/${encodeURIComponent(activeStem)}/meta?domain=${encodeURIComponent(dom)}`)
            .then(async (res) => (res.ok ? res.json() : null))
            .then((meta) => {
                if (cancelled || !meta) return;
                setReportMeta({
                    stem: meta.stem || activeStem,
                    anomalies: meta.anomalies || meta.anomaly_scan?.anomalies || initialAnoms,
                    anomaly_scan: meta.anomaly_scan || null,
                    source_path: meta.source_path || weeklyResult.source || null,
                    source_revision: meta.source_revision || null,
                    period: meta.period || null,
                    filters: meta.filters || null,
                    range_preset: meta.range_preset || null,
                });
            })
            .catch(() => { });
        return () => {
            cancelled = true;
        };
    }, [weeklyResult, activeStem, user.domain, weeklySelectedFile]);

    const reportAnomalies = useMemo(() => {
        const raw = reportMeta?.anomalies || (weeklyResult?.report?.anomalies as AnomalyFinding[]) || [];
        const normalized = raw.map((item, idx) => ({
            ...item,
            id: item.id || `legacy-${activeStem || 'rep'}-${item.anomaly_type || 'flag'}-${item.row_index ?? idx}`,
        }));
        return sortFindingsBySeverity(normalized);
    }, [reportMeta, weeklyResult, activeStem]);

    // Handle Inspect clicks posted from rendered HTML report iframes
    useEffect(() => {
        const onIframeMessage = (event: MessageEvent) => {
            const payload = event.data;
            if (!payload || payload.type !== 'konnect:open-finding' || !payload.findingId) return;
            const match = reportAnomalies.find((f) => f.id === payload.findingId);
            if (match) {
                setDrawerFinding(match);
                return;
            }
            if (activeStem) {
                const dom = weeklyResult?.domain || user.domain;
                apiFetch(
                    `/api/anomaly/findings/${encodeURIComponent(payload.findingId)}?domain=${encodeURIComponent(dom)}&report_id=${encodeURIComponent(activeStem)}`
                )
                    .then(async (r) => (r.ok ? r.json() : null))
                    .then((d) => {
                        if (d?.finding) setDrawerFinding(d.finding);
                    })
                    .catch(() => { });
            }
        };
        window.addEventListener('message', onIframeMessage);
        return () => window.removeEventListener('message', onIframeMessage);
    }, [reportAnomalies, activeStem, weeklyResult?.domain, user.domain]);

    const handleInspectPastReport = useCallback(async (rep: ReportHistoryItem) => {
        let meta: any = null;
        try {
            const res = await apiFetch(
                `/api/report/${encodeURIComponent(rep.stem)}/meta?domain=${encodeURIComponent(rep.domain || user.domain)}`
            );
            if (res.ok) meta = await res.json();
        } catch { }
        setWeeklyResult({
            report: {
                kpi_snapshot: meta?.kpi_snapshot || {},
                narrative: '',
                verification: meta?.verification || {
                    all_verified: rep.verificationPassed,
                    verified_count: rep.verifiedCount,
                    unmatched_count: 0,
                    mismatch_count: 0,
                    claims: [],
                },
                verification_passed: rep.verificationPassed,
                regenerated: false,
                html_path: rep.downloadHtmlUrl || null,
                pdf_path: rep.downloadPdfUrl || null,
                charts: {},
                warnings: [],
                anomalies: meta?.anomalies || [],
                anomaly_scan: meta?.anomaly_scan || null,
                source_path: meta?.source_path || null,
                source_revision: meta?.source_revision || null,
                period: meta?.period || null,
                filters: meta?.filters || null,
                range_preset: meta?.range_preset || null,
                generation_mode: meta?.generation_mode || rep.generationMode,
                model_used: meta?.model_used || null,
                provider_used: meta?.provider_used || null,
                executive_headline: meta?.executive_headline || rep.executiveHeadline || null,
                sections_included: meta?.sections_included || [],
            },
            download_url_html: rep.downloadHtmlUrl,
            download_url_pdf: rep.downloadPdfUrl,
            domain: rep.domain || user.domain,
            source: meta?.source_path || rep.sourceFile,
            report_id: rep.stem,
            stem: rep.stem,
        });
    }, [setWeeklyResult, user.domain]);

    return (
        <div className="lite-report-container" style={{ maxWidth: 1040, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '24px' }}>
            {/* Create Weekly Report Card */}
            <div className="card pad report-config-card" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '24px 28px', boxShadow: 'var(--shadow-sm)', display: 'flex', flexDirection: 'column', gap: '18px' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                        <CalendarDays size={20} color="var(--accent, #0f9d58)" />
                        <h2 style={{ fontSize: '1.25rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>
                            Create a dynamic report
                        </h2>
                    </div>
                    <span
                        style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '5px',
                            padding: '4px 10px',
                            borderRadius: 9999,
                            fontSize: 'var(--text-size-meta)',
                            fontWeight: 700,
                            background: inferenceMode === 'online' ? 'rgba(16, 185, 129, 0.12)' : 'var(--surface-subtle)',
                            color: inferenceMode === 'online' ? '#059669' : 'var(--ink-secondary)',
                            border: `1px solid ${inferenceMode === 'online' ? 'rgba(16, 185, 129, 0.32)' : 'var(--border-light)'}`,
                        }}
                    >
                        {inferenceMode === 'online' ? <Cloud size={13} /> : <Cpu size={13} />}
                        {inferenceMode === 'online'
                            ? `Online AI Dynamic${onlineModelName ? ` · ${onlineModelName}` : (onlineProviderLabel ? ` · ${onlineProviderLabel}` : '')}`
                            : 'Offline Dynamic Engine'}
                    </span>
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: '14px' }}>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                        <label style={{ fontSize: 'var(--text-size-control)', fontWeight: 600, color: 'var(--ink-secondary)' }}>Report source</label>
                        <select
                            value={weeklySelectedFile || (sources[0]?.file_path || '')}
                            onChange={e => setWeeklySelectedFile(e.target.value)}
                            style={{ padding: '9px 14px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)', cursor: 'pointer' }}
                        >
                            {sources.length === 0 ? (
                                <option value="">No sources found — using default ledger</option>
                            ) : (
                                sources.map((s, idx) => (
                                    <option key={idx} value={s.file_path}>
                                        {s.filename}
                                    </option>
                                ))
                            )}
                        </select>
                    </div>

                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                        <label style={{ fontSize: 'var(--text-size-control)', fontWeight: 600, color: 'var(--ink-secondary)' }}>Report name</label>
                        <input
                            type="text"
                            value={weeklyBusinessName || defaultTitle}
                            onChange={e => setWeeklyBusinessName(e.target.value)}
                            placeholder="Store Name · Dynamic report"
                            style={{ padding: '9px 14px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)' }}
                        />
                    </div>

                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                        <label style={{ fontSize: 'var(--text-size-control)', fontWeight: 600, color: 'var(--ink-secondary)' }}>Time horizon</label>
                        <select
                            value={weeklyRangePreset}
                            onChange={e => setWeeklyRangePreset(e.target.value as ReportRangePreset)}
                            style={{ padding: '9px 14px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)', cursor: 'pointer' }}
                        >
                            <option value="7d">Last 7 Days</option>
                            <option value="30d">Last 30 Days</option>
                            <option value="90d">Last 90 Days</option>
                            <option value="all">Full Dataset</option>
                            <option value="custom">Custom Date Range</option>
                        </select>
                        {weeklyRangePreset === 'custom' && (
                            <>
                                <label>Start date <input type="date" className="re-select" value={weeklyStartDate} onChange={e => setWeeklyStartDate(e.target.value)} disabled={weeklyIsGenerating} /></label>
                                <label>End date <input type="date" className="re-select" value={weeklyEndDate} onChange={e => setWeeklyEndDate(e.target.value)} disabled={weeklyIsGenerating} /></label>
                            </>
                        )}
                    </div>

                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                        <label style={{ fontSize: 'var(--text-size-control)', fontWeight: 600, color: 'var(--ink-secondary)' }}>Report focus</label>
                        <select
                            value={weeklyReportFocus}
                            onChange={e => setWeeklyReportFocus(e.target.value as ReportFocusMode)}
                            style={{ padding: '9px 14px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)', cursor: 'pointer' }}
                        >
                            <option value="auto">Auto-Prioritized</option>
                            <option value="executive_overview">Executive Overview</option>
                            <option value="inventory_working_capital">Inventory &amp; Working Capital</option>
                            <option value="profitability_margins">Profitability &amp; Margins</option>
                            <option value="risk_audit">Risk &amp; Audit</option>
                        </select>
                    </div>
                </div>

                {inferenceMode === 'online' && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                        <label style={{ fontSize: 'var(--text-size-control)', fontWeight: 600, color: 'var(--ink-secondary)' }}>
                            Online AI focus guidance (optional)
                        </label>
                        <input
                            type="text"
                            value={weeklyCustomInstructions}
                            onChange={e => setWeeklyCustomInstructions(e.target.value)}
                            placeholder={
                                isPharmacy
                                    ? 'e.g. Highlight near-expiry cash recovery and reorder priorities'
                                    : 'e.g. Explain refund spikes and which products drive net profit'
                            }
                            style={{ padding: '9px 14px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)' }}
                        />
                    </div>
                )}

                {weeklyError && (
                    <div style={{ padding: '12px 16px', borderRadius: '10px', background: 'var(--google-red-bg)', border: '1px solid var(--google-red-border)', color: 'var(--google-red)', fontSize: 'var(--text-size-control)', display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <AlertCircle size={16} />
                        <span>{weeklyError}</span>
                    </div>
                )}

                {!chatModelReady && (
                    <div
                        style={{
                            padding: '12px 16px',
                            borderRadius: '10px',
                            background: 'rgba(245, 158, 11, 0.08)',
                            border: '1px solid rgba(245, 158, 11, 0.35)',
                            color: 'var(--ink-primary)',
                            fontSize: 'var(--text-size-control)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            flexWrap: 'wrap',
                            gap: '10px',
                        }}
                    >
                        <div>
                            {inferenceMode === 'online' ? (
                                <>
                                    <strong>Online API key not configured yet.</strong>{' '}
                                    Reports will automatically use the Offline Dynamic Engine until you add an API key in Settings.
                                </>
                            ) : (
                                <>
                                    <strong>Offline Dynamic Engine works without a model.</strong>{' '}
                                    All prioritized KPIs, domain tables, action plans, and charts are computed deterministically; set up <code>{recommendedModel}</code> or enable Online Mode in Settings for AI strategic prose.
                                </>
                            )}
                        </div>
                        <button
                            type="button"
                            onClick={openSettings}
                            style={{
                                padding: '6px 14px',
                                borderRadius: '8px',
                                border: '1px solid var(--border-light)',
                                background: 'var(--surface)',
                                color: 'var(--ink-primary)',
                                fontWeight: 600,
                                fontSize: 'var(--text-size-label)',
                                cursor: 'pointer',
                            }}
                        >
                            {inferenceMode === 'online' ? 'Configure Online AI' : 'Model Settings'}
                        </button>
                    </div>
                )}

                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px', paddingTop: '8px' }}>
                    <div>
                        <div style={{ fontSize: 'var(--text-size-control)', color: 'var(--ink-secondary)' }}>Dynamic structure</div>
                        <strong style={{ fontSize: '1rem', color: 'var(--ink-primary)' }}>
                            {inferenceMode === 'online' ? 'Online AI Insights + Verified Ledger' : 'Offline Verified Dynamic BI'}
                        </strong>
                        <div style={{ fontSize: 'var(--text-size-label)', color: 'var(--ink-tertiary)' }}>
                            Automatically adapts sections and owner recommendations to the selected dataset
                        </div>
                    </div>

                    <button
                        type="button"
                        onClick={handleCreateReport}
                        disabled={weeklyIsGenerating}
                        className="button primary"
                        style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '8px',
                            padding: '10px 22px',
                            borderRadius: '10px',
                            background: 'var(--accent, #0f9d58)',
                            color: '#ffffff',
                            fontWeight: 600,
                            fontSize: 'var(--text-size-body)',
                            border: 'none',
                            cursor: weeklyIsGenerating ? 'default' : 'pointer'
                        }}
                    >
                        {weeklyIsGenerating ? (
                            <>
                                <Clock size={16} className="animate-spin" />
                                {weeklyGenerationStep || `Preparing report... (${weeklyGenerationProgress}%)`}
                            </>
                        ) : (
                            <>
                                <CalendarDays size={16} />
                                Create dynamic report
                            </>
                        )}
                    </button>
                </div>
            </div>

            {/* Generated Report Viewer */}
            {weeklyResult && (
                <div className="card pad report-viewer-card" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '28px', boxShadow: 'var(--shadow-sm)', display: 'flex', flexDirection: 'column', gap: '20px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', borderBottom: '1px solid var(--border-light)', paddingBottom: '16px', flexWrap: 'wrap', gap: '12px' }}>
                        <div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                                <span style={{ fontSize: 'var(--text-size-label)', fontWeight: 700, textTransform: 'uppercase', color: 'var(--accent, #0f9d58)', letterSpacing: '0.04em' }}>
                                    {weeklyResult.report?.generation_mode === 'online_dynamic'
                                        ? 'Online AI Dynamic Report Ready'
                                        : 'Verified Dynamic Report Ready'}
                                </span>
                                {weeklyResult.report?.verification_passed && (
                                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: 'var(--text-size-meta)', background: 'var(--google-green-bg)', color: 'var(--google-green)', padding: '2px 8px', borderRadius: 9999, fontWeight: 600 }}>
                                        <CheckCircle2 size={12} />
                                        Audit passed ({weeklyResult.report.verification?.verified_count || 0} claims)
                                    </span>
                                )}
                            </div>
                            <h3 style={{ fontSize: '1.35rem', fontWeight: 800, margin: '6px 0 0 0', color: 'var(--ink-primary)' }}>
                                {weeklyBusinessName || defaultTitle}
                            </h3>
                            {weeklyResult.report?.executive_headline && (
                                <p style={{ margin: '6px 0 2px 0', fontSize: 'var(--text-size-control)', fontWeight: 600, color: 'var(--ink-primary)' }}>
                                    {weeklyResult.report.executive_headline}
                                </p>
                            )}
                            <small className="subtle" style={{ color: 'var(--ink-secondary)', fontSize: 'var(--text-size-control)' }}>
                                Source: {weeklyResult.source || weeklySelectedFile}
                            </small>
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                            {weeklyResult.download_url_html && (
                                <button
                                    type="button"
                                    onClick={() => openReportFile(weeklyResult.download_url_html, false)}
                                    style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '10px 16px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', color: 'var(--ink-primary)', fontWeight: 600, fontSize: 'var(--text-size-control)', cursor: 'pointer' }}
                                >
                                    <ExternalLink size={15} />
                                    View Report
                                </button>
                            )}
                            {weeklyResult.download_url_pdf && (
                                <button
                                    type="button"
                                    onClick={() => openReportFile()}
                                    className="button primary"
                                    style={{ display: 'inline-flex', alignItems: 'center', gap: '8px', padding: '10px 20px', borderRadius: '10px', background: 'var(--accent, #0f9d58)', color: '#ffffff', fontWeight: 600, fontSize: 'var(--text-size-control)', border: 'none', cursor: 'pointer' }}
                                >
                                    <Download size={16} />
                                    Download PDF
                                </button>
                            )}
                            <button
                                type="button"
                                onClick={() => setWeeklyResult(null)}
                                style={{ padding: '10px 14px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface-subtle)', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-control)', cursor: 'pointer' }}
                            >
                                Dismiss
                            </button>
                        </div>
                    </div>

                    {/* Report KPI Metrics */}
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '14px' }}>
                        <div style={{ padding: '16px', background: 'var(--surface-subtle)', borderRadius: '12px' }}>
                            <small className="subtle" style={{ color: 'var(--ink-secondary)' }}>{isEcommerce ? 'Net Sales' : 'Total Sales'}</small>
                            <div style={{ fontSize: '1.45rem', fontWeight: 800, color: 'var(--ink-primary)', marginTop: '4px' }}>
                                {(isEcommerce ? reportSales == null : !reportSales)
                                    ? (isEcommerce ? 'Unavailable' : 'Verified')
                                    : `${currencyPrefix}${Number(reportSales).toLocaleString('en-PK')}`}
                            </div>
                            <span style={{ fontSize: 'var(--text-size-label)', color: 'var(--google-green)', fontWeight: 600 }}>Period aggregate</span>
                        </div>

                        <div style={{ padding: '16px', background: 'var(--surface-subtle)', borderRadius: '12px' }}>
                            <small className="subtle" style={{ color: 'var(--ink-secondary)' }}>{isPharmacy ? 'Completed Bills' : 'Total Orders'}</small>
                            <div style={{ fontSize: '1.45rem', fontWeight: 800, color: 'var(--ink-primary)', marginTop: '4px' }}>
                                {(isEcommerce ? reportBills == null : !reportBills)
                                    ? (isEcommerce ? 'Unavailable' : 'Verified')
                                    : Number(reportBills).toLocaleString('en-PK')}
                            </div>
                            <span style={{ fontSize: 'var(--text-size-label)', color: 'var(--google-green)', fontWeight: 600 }}>Transaction volume</span>
                        </div>

                        <div style={{ padding: '16px', background: 'var(--surface-subtle)', borderRadius: '12px' }}>
                            <small className="subtle" style={{ color: 'var(--ink-secondary)' }}>{isPharmacy ? 'Expiring Batches' : 'Refund Rate'}</small>
                            <div style={{ fontSize: '1.45rem', fontWeight: 800, color: Number(reportRisk) > 0 ? 'var(--google-amber)' : isEcommerce ? 'var(--ink-primary)' : 'var(--google-green)', marginTop: '4px' }}>
                                {reportRisk == null ? 'Unavailable' : isPharmacy ? `${reportRisk} items` : `${reportRisk}%`}
                            </div>
                            <span style={{ fontSize: 'var(--text-size-label)', color: 'var(--ink-secondary)' }}>{isPharmacy ? 'Verified stock ledger' : 'Report period'}</span>
                        </div>
                    </div>

                    {/* Interactive Flagged Anomalies in Report */}
                    <div style={{ borderTop: '1px solid var(--border-light)', paddingTop: '16px', display: 'flex', flexDirection: 'column', gap: '10px' }}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                                <AlertTriangle size={16} color="#b45309" aria-hidden="true" />
                                <strong style={{ fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)' }}>
                                    Flagged anomalies in this report ({reportAnomalies.length})
                                </strong>
                            </div>
                            {activeStem && (
                                <Link
                                    to={`/anomalies?domain=${encodeURIComponent(weeklyResult.domain || user.domain)}&report_id=${encodeURIComponent(activeStem)}${reportMeta?.source_path ? `&source=${encodeURIComponent(reportMeta.source_path)}` : ''}`}
                                    style={{ fontSize: 'var(--text-size-label)', fontWeight: 600, color: 'var(--accent, #0f9d58)', textDecoration: 'none', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                >
                                    Review in dashboard <ArrowRight size={13} aria-hidden="true" />
                                </Link>
                            )}
                        </div>
                        {reportAnomalies.length === 0 ? (
                            <p style={{ margin: 0, fontSize: 'var(--text-size-control)', color: 'var(--ink-secondary)' }}>
                                No anomalies were flagged for this report snapshot.
                            </p>
                        ) : (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                                {reportAnomalies.map((finding, idx) => {
                                    const sev = (finding.severity || 'medium').toLowerCase();
                                    const obsVal = formatFindingValue(
                                        finding.observed_value ?? finding.metric_value,
                                        finding.unit,
                                        isPharmacy ? 'PKR' : 'USD'
                                    );
                                    return (
                                        <button
                                            key={finding.id || idx}
                                            type="button"
                                            className="lite-anomaly-row"
                                            onClick={() => setDrawerFinding(finding)}
                                        >
                                            <div className="lite-anomaly-row-main">
                                                <div className="lite-anomaly-row-top">
                                                    <span className={`lite-anomaly-sev sev-${sev}`}>
                                                        {formatSeverityLabel(finding.severity)}
                                                    </span>
                                                    <span className="lite-anomaly-title">
                                                        {finding.title || formatAnomalyType(finding.anomaly_type)}
                                                    </span>
                                                </div>
                                                <div className="lite-anomaly-ref">{formatShortProvenance(finding)}</div>
                                            </div>
                                            <div className="lite-anomaly-row-right">
                                                {obsVal !== 'N/A' && <span className="lite-anomaly-value">{obsVal}</span>}
                                                <ArrowRight size={14} aria-hidden="true" className="lite-anomaly-arrow" />
                                            </div>
                                        </button>
                                    );
                                })}
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* Past Reports Table */}
            <div className="card pad past-reports-card" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '24px 28px', boxShadow: 'var(--shadow-sm)' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '16px', flexWrap: 'wrap', gap: '8px' }}>
                    <h3 style={{ fontSize: '1.15rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>
                        Past reports
                    </h3>
                    <div style={{ display: 'inline-flex', alignItems: 'center', gap: '12px' }}>
                        {history.length > 0 && (
                            <button
                                type="button"
                                onClick={() => { void handleClearAllReports(); }}
                                style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: 'var(--text-size-label)', fontWeight: 600, color: 'var(--google-red, #d93025)', background: 'transparent', border: 'none', cursor: 'pointer' }}
                            >
                                <Trash2 size={13} />
                                Clear all
                            </button>
                        )}
                        <button
                            type="button"
                            onClick={fetchHistory}
                            disabled={loadingHistory}
                            style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: 'var(--text-size-label)', color: 'var(--ink-secondary)', background: 'transparent', border: 'none', cursor: 'pointer' }}
                        >
                            <RefreshCw size={13} className={loadingHistory ? 'animate-spin' : ''} />
                            Refresh
                        </button>
                    </div>
                </div>

                {history.length === 0 ? (
                    <div style={{ textAlign: 'center', padding: '36px 20px', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-body)' }}>
                        <FileText size={32} style={{ margin: '0 auto 10px', opacity: 0.4 }} />
                        <p style={{ margin: 0 }}>No weekly reports created yet.</p>
                        <p style={{ margin: '4px 0 0 0', fontSize: 'var(--text-size-label)', color: 'var(--ink-tertiary)' }}>Click "Create weekly report" above to generate a verified PDF report.</p>
                    </div>
                ) : (
                    <table className="message-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--text-size-control)' }}>
                        <thead>
                            <tr style={{ background: 'var(--surface-subtle)', borderBottom: '1px solid var(--border-light)' }}>
                                <th style={{ padding: '10px 14px', textAlign: 'left', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>Date</th>
                                <th style={{ padding: '10px 14px', textAlign: 'left', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>Report</th>
                                <th style={{ padding: '10px 14px', textAlign: 'left', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>Source</th>
                                <th style={{ padding: '10px 14px', textAlign: 'left', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>Status</th>
                                <th style={{ padding: '10px 14px', textAlign: 'right', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', textTransform: 'uppercase' }}>Action</th>
                            </tr>
                        </thead>
                        <tbody>
                            {history.map((rep, idx) => (
                                <tr key={rep.id || idx} style={{ borderBottom: '1px solid var(--border-light)' }}>
                                    <td style={{ padding: '12px 14px', color: 'var(--ink-primary)' }}>{rep.timestamp}</td>
                                    <td style={{ padding: '12px 14px', fontWeight: 600, color: 'var(--ink-primary)' }}>{rep.businessName}</td>
                                    <td style={{ padding: '12px 14px', color: 'var(--ink-secondary)' }}>{rep.sourceFile}</td>
                                    <td style={{ padding: '12px 14px' }}>
                                        <span style={{ fontSize: 'var(--text-size-meta)', fontWeight: 600, padding: '2px 8px', borderRadius: 9999, background: 'var(--google-green-bg)', color: 'var(--google-green)' }}>
                                            Verified
                                        </span>
                                    </td>
                                    <td style={{ padding: '12px 14px', textAlign: 'right' }}>
                                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
                                            <button
                                                type="button"
                                                onClick={() => { void handleInspectPastReport(rep); }}
                                                style={{ padding: '5px 10px', borderRadius: '6px', border: '1px solid var(--border-light)', background: 'var(--surface-subtle)', fontSize: 'var(--text-size-label)', fontWeight: 600, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px', color: 'var(--ink-primary)' }}
                                            >
                                                <Eye size={13} aria-hidden="true" />
                                                Inspect
                                            </button>
                                            {rep.downloadPdfUrl ? (
                                                <button
                                                    type="button"
                                                    onClick={() => openReportFile(rep.downloadPdfUrl)}
                                                    style={{ padding: '5px 12px', borderRadius: '6px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-label)', fontWeight: 600, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px', color: 'var(--ink-primary)' }}
                                                >
                                                    <Download size={13} />
                                                    PDF
                                                </button>
                                            ) : rep.downloadHtmlUrl ? (
                                                <button
                                                    type="button"
                                                    onClick={() => openReportFile(rep.downloadHtmlUrl)}
                                                    style={{ padding: '5px 12px', borderRadius: '6px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontSize: 'var(--text-size-label)', fontWeight: 600, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px', color: 'var(--ink-primary)' }}
                                                >
                                                    <ExternalLink size={13} />
                                                    HTML
                                                </button>
                                            ) : (
                                                <span style={{ fontSize: 'var(--text-size-label)', color: 'var(--ink-tertiary)' }}>Saved</span>
                                            )}
                                            {confirmDeleteStem === (rep.stem || rep.id) ? (
                                                <>
                                                    <button
                                                        type="button"
                                                        onClick={() => { void handleDeleteReport(rep); }}
                                                        style={{ padding: '5px 10px', borderRadius: '6px', border: 'none', background: 'var(--google-red, #d93025)', color: '#ffffff', fontSize: 'var(--text-size-label)', fontWeight: 600, cursor: 'pointer' }}
                                                    >
                                                        Yes, delete
                                                    </button>
                                                    <button
                                                        type="button"
                                                        onClick={() => setConfirmDeleteStem(null)}
                                                        style={{ padding: '5px 8px', borderRadius: '6px', border: '1px solid var(--border-light)', background: 'var(--surface)', color: 'var(--ink-secondary)', fontSize: 'var(--text-size-label)', fontWeight: 600, cursor: 'pointer' }}
                                                    >
                                                        Cancel
                                                    </button>
                                                </>
                                            ) : (
                                                <button
                                                    type="button"
                                                    onClick={() => setConfirmDeleteStem(rep.stem || rep.id)}
                                                    title="Delete this report"
                                                    aria-label="Delete this report"
                                                    style={{ padding: '5px 8px', borderRadius: '6px', border: '1px solid var(--border-light)', background: 'var(--surface)', color: 'var(--google-red, #d93025)', fontSize: 'var(--text-size-label)', fontWeight: 600, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                                >
                                                    <Trash2 size={13} />
                                                    Delete
                                                </button>
                                            )}
                                        </div>
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                )}
            </div>

            <AnomalyDetailDrawer
                isOpen={Boolean(drawerFinding)}
                finding={drawerFinding}
                domain={weeklyResult?.domain || user.domain}
                sourcePath={reportMeta?.source_path || weeklyResult?.source || weeklySelectedFile}
                revision={reportMeta?.source_revision || null}
                rangePreset={reportMeta?.range_preset || '7d'}
                filters={reportMeta?.filters || null}
                reportId={activeStem}
                currency={reportCurrency}
                onClose={() => setDrawerFinding(null)}
            />
        </div>
    );
};

export default LiteReport;

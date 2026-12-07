import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { Navigate, useSearchParams } from 'react-router-dom';
import {
    AlertTriangle,
    CheckCircle2,
    ChevronLeft,
    ChevronRight,
    Clock,
    Database,
    Filter,
    RefreshCw,
    Search,
    SlidersHorizontal,
} from 'lucide-react';
import { useUser } from '../context/UserContext';
import { apiFetch } from '../utils/api';
import { getCustomDbGroups, type CustomDbGroup } from '../utils/dbGroups';
import AnomalyDetailDrawer from '../components/anomaly/AnomalyDetailDrawer';
import {
    type AnomalyFinding,
    type AnomalyScanResponse,
    formatAnomalyType,
    formatFindingValue,
    formatSeverityLabel,
    formatShortProvenance,
    sortFindingsBySeverity,
} from '../types/anomaly';
import './Anomalies.css';

interface DatasetOption {
    name: string;
    path: string;
    kind: string;
    dbName?: string;
}

export default function Anomalies() {
    const { user, setDomain, activeDomainMeta, appMode } = useUser();
    const [searchParams, setSearchParams] = useSearchParams();

    const urlDomain = searchParams.get('domain');
    const urlSource = searchParams.get('source');
    const urlRange = searchParams.get('range');
    const urlReportId = searchParams.get('report_id');
    const urlFindingId = searchParams.get('finding_id');

    // Dataset catalog
    const [datasets, setDatasets] = useState<DatasetOption[]>([]);
    const [customGroupsVersion, setCustomGroupsVersion] = useState<number>(0);
    const [sourcePath, setSourcePath] = useState<string>(() => {
        if (urlSource) return urlSource;
        try {
            return sessionStorage.getItem(`llm_konnect_home_source_${user.domain}`) || '';
        } catch {
            return '';
        }
    });

    // Scan scope filters (change which underlying records are scanned)
    const [rangePreset, setRangePreset] = useState<'7d' | '28d' | '6m' | 'all' | 'custom'>(() => {
        if (urlRange === '7d' || urlRange === '28d' || urlRange === '6m' || urlRange === 'all') {
            return urlRange;
        }
        return '28d';
    });
    const [dateFrom, setDateFrom] = useState<string>('');
    const [dateTo, setDateTo] = useState<string>('');
    const [categoryFilter, setCategoryFilter] = useState<string>('');
    const [txnTypeFilter, setTxnTypeFilter] = useState<string>('');
    const [storeFilter, setStoreFilter] = useState<string>('');

    // Display filters (narrow shown findings without changing scanned records)
    const [severityFilter, setSeverityFilter] = useState<string>('all');
    const [typeFilter, setTypeFilter] = useState<string>('all');
    const [searchText, setSearchText] = useState<string>('');
    const [page, setPage] = useState<number>(1);
    const pageSize = 20;

    // Report scope restoration state
    const [activeReportId, setActiveReportId] = useState<string | null>(urlReportId);
    const [reportScanData, setReportScanData] = useState<AnomalyScanResponse | null>(null);
    const [reportPeriodLabel, setReportPeriodLabel] = useState<string | null>(null);
    const [reportFilters, setReportFilters] = useState<Record<string, any> | null>(null);

    // Scan response state
    const [scanResult, setScanResult] = useState<AnomalyScanResponse | null>(null);
    const [loading, setLoading] = useState<boolean>(false);
    const [error, setError] = useState<string | null>(null);

    // Shared Detail Drawer state (preserves list scroll & filters on close)
    const [drawerFinding, setDrawerFinding] = useState<AnomalyFinding | null>(null);

    const scanReqSeqRef = useRef<number>(0);
    const deepLinkHandledRef = useRef<string | null>(null);

    // Sync ?domain= URL parameter into UserContext cleanly
    useEffect(() => {
        if ((urlDomain === 'pharmacy' || urlDomain === 'ecommerce' || urlDomain === 'finance') && urlDomain !== user.domain) {
            setDomain(urlDomain);
        }
    }, [urlDomain, user.domain, setDomain]);

    // Sync ?report_id= restoration from saved report metadata
    useEffect(() => {
        if (appMode === 'lite') return;
        if (!urlReportId) {
            setActiveReportId(null);
            setReportScanData(null);
            setReportPeriodLabel(null);
            setReportFilters(null);
            return;
        }
        let cancelled = false;
        const targetDom = (urlDomain === 'pharmacy' || urlDomain === 'ecommerce' || urlDomain === 'finance') ? urlDomain : user.domain;
        setActiveReportId(urlReportId);
        setLoading(true);
        setError(null);

        apiFetch(`/api/report/${encodeURIComponent(urlReportId)}/meta?domain=${encodeURIComponent(targetDom)}`)
            .then(async (res) => {
                if (!res.ok) {
                    const txt = await res.text().catch(() => '');
                    throw new Error(txt || `Could not load report metadata (${res.status})`);
                }
                return res.json();
            })
            .then((meta) => {
                if (cancelled) return;
                if (meta.source_path) {
                    setSourcePath(meta.source_path);
                }
                if (meta.range_preset && ['7d', '28d', '6m', 'all'].includes(meta.range_preset)) {
                    setRangePreset(meta.range_preset);
                }
                if (meta.filters) {
                    setReportFilters(meta.filters);
                    if (meta.filters.date_from) setDateFrom(String(meta.filters.date_from));
                    if (meta.filters.date_to) setDateTo(String(meta.filters.date_to));
                }
                const rawPeriod = meta.period;
                const formattedPeriod =
                    typeof rawPeriod === 'string'
                        ? rawPeriod
                        : rawPeriod && typeof rawPeriod === 'object'
                            ? [rawPeriod.start || rawPeriod.date_from, rawPeriod.end || rawPeriod.date_to].filter(Boolean).join(' to ') || null
                            : null;
                setReportPeriodLabel(formattedPeriod);
                if (meta.anomaly_scan) {
                    setReportScanData(meta.anomaly_scan);
                    setScanResult(meta.anomaly_scan);
                } else {
                    const fallbackScan: AnomalyScanResponse = {
                        total_anomalies: (meta.anomalies || []).length,
                        by_type: {},
                        by_severity: {},
                        anomalies: meta.anomalies || [],
                        domain: targetDom,
                        scan_status: 'completed',
                        revision: meta.source_revision || meta.anomaly_scan?.revision,
                        scope: {
                            domain: targetDom,
                            source_path: meta.source_path || urlSource || undefined,
                            revision: meta.source_revision || undefined,
                            range_preset: meta.range_preset || undefined,
                            business_filters: meta.filters || undefined,
                        },
                    };
                    setReportScanData(fallbackScan);
                    setScanResult(fallbackScan);
                }
                setLoading(false);
            })
            .catch((err: any) => {
                if (cancelled) return;
                setError(err?.message || 'Failed to load report anomaly scope');
                setLoading(false);
            });

        return () => {
            cancelled = true;
        };
    }, [appMode, urlReportId, urlDomain, user.domain]);

    // Listen for custom database group additions/edits/removals
    useEffect(() => {
        const handleGroupsChanged = () => {
            setCustomGroupsVersion((v) => v + 1);
        };
        const handleStorage = (e: StorageEvent) => {
            if (!e.key || e.key.startsWith('llm_konnect_custom_db_groups')) {
                setCustomGroupsVersion((v) => v + 1);
            }
        };
        window.addEventListener('custom-db-groups-changed', handleGroupsChanged);
        window.addEventListener('storage', handleStorage);
        return () => {
            window.removeEventListener('custom-db-groups-changed', handleGroupsChanged);
            window.removeEventListener('storage', handleStorage);
        };
    }, []);

    // Load available sources for the active domain
    useEffect(() => {
        if (appMode === 'lite') return;
        let cancelled = false;
        const loadCatalog = async () => {
            let items: DatasetOption[] = [];
            try {
                const res = await apiFetch(`/api/home/catalog?domain=${encodeURIComponent(user.domain)}`);
                if (res.ok) {
                    const data = await res.json();
                    items = [...(data.db_datasets || []), ...(data.file_datasets || [])];
                }
            } catch {}

            if (items.length === 0) {
                try {
                    const fRes = await apiFetch(`/api/files?domain=${encodeURIComponent(user.domain)}`);
                    if (fRes.ok) {
                        const files = await fRes.json();
                        items = (Array.isArray(files) ? files : [])
                            .filter((f: any) => f.file_path)
                            .map((f: any) => ({
                                name: f.filename || f.file_path,
                                path: f.file_path,
                                kind: f.source_type || 'file',
                            }));
                    }
                } catch {}
            }

            const customGroups = getCustomDbGroups(user.domain);
            const customGroupEntries: DatasetOption[] = customGroups
                .filter((grp: CustomDbGroup) => Array.isArray(grp.dbNames) && grp.dbNames.length > 0)
                .map((grp: CustomDbGroup) => {
                    const memberDbs = grp.dbNames;
                    const dbKey = memberDbs.join(',');
                    return {
                        name: `${grp.name} (${memberDbs.join(' + ')})`,
                        path: `db://${dbKey}`,
                        kind: 'whole_db',
                        dbName: dbKey,
                    };
                });

            const seenPaths = new Set<string>();
            const mergedItems: DatasetOption[] = [];
            for (const entry of [...customGroupEntries, ...items]) {
                if (!entry.path || seenPaths.has(entry.path)) continue;
                seenPaths.add(entry.path);
                mergedItems.push(entry);
            }

            if (cancelled) return;
            setDatasets(mergedItems);

            if (!urlReportId) {
                setSourcePath((prev) => {
                    if (urlSource) return urlSource;
                    if (prev && mergedItems.some((d) => d.path === prev)) return prev;
                    try {
                        const saved = sessionStorage.getItem(`llm_konnect_home_source_${user.domain}`);
                        if (saved && mergedItems.some((d) => d.path === saved)) return saved;
                    } catch {}
                    return customGroupEntries[0]?.path || mergedItems[0]?.path || prev || '';
                });
            }
        };
        void loadCatalog();
        return () => {
            cancelled = true;
        };
    }, [appMode, user.domain, urlSource, urlReportId, customGroupsVersion]);

    const effectiveFilters = useMemo(() => {
        const f: Record<string, any> = { ...(reportFilters || {}) };
        if (rangePreset === 'custom') {
            if (dateFrom) f.date_from = dateFrom;
            if (dateTo) f.date_to = dateTo;
        } else {
            if (dateFrom) f.date_from = dateFrom;
            if (dateTo) f.date_to = dateTo;
        }
        if (categoryFilter.trim()) f.category = categoryFilter.trim();
        if (txnTypeFilter.trim()) f.txn_type = txnTypeFilter.trim();
        if (storeFilter.trim()) f.store_id = storeFilter.trim();
        return f;
    }, [reportFilters, rangePreset, dateFrom, dateTo, categoryFilter, txnTypeFilter, storeFilter]);

    const runLiveScan = useCallback(async (targetPage = page) => {
        if (activeReportId && reportScanData) {
            return;
        }
        if (!sourcePath) {
            setScanResult(null);
            setError(null);
            return;
        }

        const seq = ++scanReqSeqRef.current;
        setLoading(true);
        setError(null);

        try {
            const payload: Record<string, any> = {
                file_path: sourcePath,
                domain: user.domain,
                range_preset: rangePreset === 'custom' ? 'all' : rangePreset,
                filters: Object.keys(effectiveFilters).length > 0 ? effectiveFilters : null,
                severity: severityFilter !== 'all' ? severityFilter : null,
                anomaly_type: typeFilter !== 'all' ? typeFilter : null,
                search: searchText.trim() || null,
                page: targetPage,
                page_size: pageSize,
                max_records_per_finding: 10,
                include_explanations: true,
                use_llm_explanations: false,
            };

            const res = await apiFetch('/api/anomaly/scan', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });

            if (seq !== scanReqSeqRef.current) return;

            if (!res.ok) {
                let msg = `Anomaly scan failed (Status ${res.status})`;
                try {
                    const errJson = await res.json();
                    if (errJson?.detail) msg = errJson.detail;
                } catch {}
                throw new Error(msg);
            }

            const data: AnomalyScanResponse = await res.json();
            if (seq !== scanReqSeqRef.current) return;

            setScanResult(data);
            setError(data.scan_status === 'error' ? (data.error || 'Anomaly scan failed') : null);
        } catch (err: any) {
            if (seq !== scanReqSeqRef.current) return;
            setScanResult(null);
            setError(err?.message || 'Failed to run anomaly scan');
        } finally {
            if (seq === scanReqSeqRef.current) {
                setLoading(false);
            }
        }
    }, [
        activeReportId,
        reportScanData,
        sourcePath,
        user.domain,
        rangePreset,
        effectiveFilters,
        severityFilter,
        typeFilter,
        searchText,
        page,
    ]);

    // Trigger live scan automatically when scope or display query changes
    useEffect(() => {
        if (appMode === 'lite') return;
        if (!activeReportId) {
            void runLiveScan(page);
        }
    }, [appMode, activeReportId, runLiveScan, page]);

    // Auto-open Drawer if deep-linked via ?finding_id=...
    useEffect(() => {
        if (appMode === 'lite' || !urlFindingId || deepLinkHandledRef.current === `${urlReportId || ''}:${urlFindingId}`) {
            return;
        }
        const candidates = reportScanData?.anomalies || scanResult?.anomalies || [];
        const localMatch = candidates.find((f) => f.id === urlFindingId);
        if (localMatch) {
            deepLinkHandledRef.current = `${urlReportId || ''}:${urlFindingId}`;
            setDrawerFinding(localMatch);
            return;
        }
        if (!loading) {
            const targetDom = (urlDomain === 'pharmacy' || urlDomain === 'ecommerce' || urlDomain === 'finance') ? urlDomain : user.domain;
            const qs = new URLSearchParams();
            qs.set('domain', targetDom);
            if (sourcePath) qs.set('source_path', sourcePath);
            if (activeReportId) qs.set('report_id', activeReportId);
            if (rangePreset && rangePreset !== 'custom') qs.set('range_preset', rangePreset);
            apiFetch(`/api/anomaly/findings/${encodeURIComponent(urlFindingId)}?${qs.toString()}`)
                .then(async (res) => (res.ok ? res.json() : null))
                .then((data) => {
                    if (data?.finding) {
                        deepLinkHandledRef.current = `${urlReportId || ''}:${urlFindingId}`;
                        setDrawerFinding(data.finding);
                    }
                })
                .catch(() => {});
        }
    }, [appMode, urlFindingId, urlReportId, urlDomain, user.domain, sourcePath, activeReportId, rangePreset, reportScanData, scanResult, loading]);

    // In report snapshot mode, apply display filters & pagination cleanly over saved snapshot
    const displayState = useMemo(() => {
        const baseScan = activeReportId && reportScanData ? reportScanData : scanResult;
        if (!baseScan) {
            return {
                rows: [] as AnomalyFinding[],
                totalAnomalies: 0,
                filteredTotal: 0,
                totalPages: 1,
                currentPage: 1,
                availableTypes: [] as string[],
            };
        }

        if (activeReportId && reportScanData) {
            let items = sortFindingsBySeverity(reportScanData.anomalies || []);
            if (severityFilter !== 'all') {
                items = items.filter((a) => (a.severity || '').toLowerCase() === severityFilter);
            }
            if (typeFilter !== 'all') {
                items = items.filter((a) => (a.anomaly_type || '').toLowerCase() === typeFilter);
            }
            if (searchText.trim()) {
                const q = searchText.trim().toLowerCase();
                items = items.filter((a) =>
                    JSON.stringify({
                        title: a.title,
                        type: a.anomaly_type,
                        explanation: a.explanation,
                        source_summary: a.source_summary,
                        meta: a.metadata,
                        refs: a.affected_records,
                    })
                        .toLowerCase()
                        .includes(q)
                );
            }
            const total = items.length;
            const totalPages = Math.max(1, Math.ceil(total / pageSize));
            const cur = Math.min(page, totalPages);
            const paged = items.slice((cur - 1) * pageSize, cur * pageSize);
            const types = Array.from(new Set((reportScanData.anomalies || []).map((a) => a.anomaly_type).filter(Boolean)));
            return {
                rows: paged,
                totalAnomalies: reportScanData.total_anomalies ?? (reportScanData.anomalies || []).length,
                filteredTotal: total,
                totalPages,
                currentPage: cur,
                availableTypes: types,
            };
        }

        const rows = sortFindingsBySeverity(baseScan.anomalies || []);
        const types = baseScan.available_types && baseScan.available_types.length > 0
            ? baseScan.available_types
            : Object.keys(baseScan.by_type || {});
        return {
            rows,
            totalAnomalies: baseScan.total_anomalies ?? rows.length,
            filteredTotal: baseScan.filtered_total ?? baseScan.total_anomalies ?? rows.length,
            totalPages: Math.max(1, baseScan.total_pages ?? 1),
            currentPage: baseScan.page ?? page,
            availableTypes: types,
        };
    }, [activeReportId, reportScanData, scanResult, severityFilter, typeFilter, searchText, page]);

    const skippedChecks = useMemo(
        () => (scanResult?.coverage || []).filter((c) => c.status !== 'checked'),
        [scanResult]
    );

    const activeSourceLabel = useMemo(() => {
        const match = datasets.find((d) => d.path === sourcePath);
        if (match) return match.name;
        if (scanResult?.scope?.source_label) return scanResult.scope.source_label;
        if (!sourcePath) return 'No source selected';
        return sourcePath.replace(/^db:\/\//, '').split(/[\\/]/).pop() || sourcePath;
    }, [datasets, sourcePath, scanResult]);

    const fallbackCurrency = user.domain === 'ecommerce' ? 'USD' : 'PKR';

    const handleSourceChange = (nextPath: string) => {
        setActiveReportId(null);
        setReportScanData(null);
        setSourcePath(nextPath);
        setPage(1);
        try {
            sessionStorage.setItem(`llm_konnect_home_source_${user.domain}`, nextPath);
        } catch {}
    };

    const handleSwitchToLive = () => {
        const next = new URLSearchParams(searchParams);
        next.delete('report_id');
        next.delete('finding_id');
        setSearchParams(next, { replace: true });
        setActiveReportId(null);
        setReportScanData(null);
        setReportFilters(null);
        setReportPeriodLabel(null);
        setPage(1);
    };

    const handleCloseDrawer = () => {
        setDrawerFinding(null);
        if (searchParams.has('finding_id')) {
            const next = new URLSearchParams(searchParams);
            next.delete('finding_id');
            setSearchParams(next, { replace: true });
        }
    };

    const scanStatusLabel = useMemo(() => {
        if (loading) return 'Scanning…';
        if (error) return 'Scan failed';
        const st = scanResult?.scan_status;
        if (st === 'insufficient_data') return 'Insufficient data';
        if (st === 'partial_coverage') return 'Partial coverage';
        if (st === 'completed') return 'Scan completed';
        return sourcePath ? 'Ready' : 'No source';
    }, [loading, error, scanResult, sourcePath]);

    // Redirect Lite users directly into the Lite review flow preserving query params
    if (appMode === 'lite') {
        const qs = searchParams.toString();
        return <Navigate to={qs ? `/?${qs}` : '/'} replace />;
    }

    return (
        <div className="anomalies-page">
            {/* Top Scope Bar */}
            <header className="anomalies-topbar">
                <div className="anomalies-title-block">
                    <div className="anomalies-title-row">
                        <AlertTriangle size={22} aria-hidden="true" className="anomalies-title-icon" />
                        <h1>Anomaly Detection Review</h1>
                        <span className="anomalies-domain-pill">{activeDomainMeta.name}</span>
                        <span
                            className={`anomalies-status-pill status-${error ? 'error' : scanResult?.scan_status || 'ready'}`}
                        >
                            {scanStatusLabel}
                        </span>
                    </div>
                    <p className="anomalies-scope-line">
                        <strong>Source:</strong> {activeSourceLabel}
                        {scanResult?.scope?.revision && (
                            <span className="anomalies-rev-tag"> · Rev {scanResult.scope.revision.slice(0, 8)}</span>
                        )}
                        {' · '}
                        <strong>Range:</strong>{' '}
                        {scanResult?.scope?.date_from && scanResult?.scope?.date_to
                            ? `${scanResult.scope.date_from} to ${scanResult.scope.date_to}`
                            : rangePreset === 'all'
                                ? 'All available dates'
                                : `Preset (${rangePreset})`}
                        {typeof scanResult?.total_records_scanned === 'number' && (
                            <> · <strong>{scanResult.total_records_scanned.toLocaleString()}</strong> records scanned</>
                        )}
                    </p>
                </div>

                <div className="anomalies-topbar-actions">
                    <button
                        type="button"
                        className="anomalies-rescan-btn"
                        disabled={loading || !sourcePath}
                        onClick={() => {
                            if (activeReportId) {
                                handleSwitchToLive();
                            } else {
                                void runLiveScan(page);
                            }
                        }}
                    >
                        <RefreshCw size={15} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
                        {activeReportId ? 'Rescan live source' : loading ? 'Scanning…' : 'Rescan source'}
                    </button>
                </div>
            </header>

            {activeReportId && (
                <div className="anomalies-report-banner" role="region" aria-label="Archived report scope">
                    <div>
                        <strong>Archived Report Scope:</strong> Reviewing saved anomaly snapshot from{' '}
                        <code>{activeReportId}</code>
                        {reportPeriodLabel ? ` (${reportPeriodLabel})` : ''}. Filters below refine these saved findings.
                    </div>
                    <button type="button" className="anomalies-banner-btn" onClick={handleSwitchToLive}>
                        Switch to live scan
                    </button>
                </div>
            )}

            {/* Scan Scope Filters (affect which underlying records are scanned) */}
            <section className="anomalies-filter-panel scan-scope-panel" aria-label="Scan scope filters">
                <div className="anomalies-filter-panel-head">
                    <div className="anomalies-filter-heading">
                        <SlidersHorizontal size={15} aria-hidden="true" />
                        <h2>Scan scope filters</h2>
                    </div>
                    <span className="anomalies-filter-hint">
                        Changes which underlying records are included in the scan
                    </span>
                </div>

                <div className="anomalies-filter-grid">
                    <label className="anomalies-field">
                        <span>Data source</span>
                        <select
                            value={sourcePath}
                            onChange={(e) => handleSourceChange(e.target.value)}
                            aria-label="Data source"
                        >
                            {datasets.length === 0 && !sourcePath && (
                                <option value="">No source connected</option>
                            )}
                            {sourcePath && !datasets.some((d) => d.path === sourcePath) && (
                                <option value={sourcePath}>{activeSourceLabel}</option>
                            )}
                            {datasets.map((d) => (
                                <option key={d.path} value={d.path}>
                                    {d.name}
                                </option>
                            ))}
                        </select>
                    </label>

                    <label className="anomalies-field">
                        <span>Date range preset</span>
                        <select
                            value={rangePreset}
                            disabled={Boolean(activeReportId)}
                            onChange={(e) => {
                                const val = e.target.value as '7d' | '28d' | '6m' | 'all' | 'custom';
                                setRangePreset(val);
                                if (val !== 'custom') {
                                    setDateFrom('');
                                    setDateTo('');
                                }
                                setPage(1);
                            }}
                            aria-label="Date range preset"
                        >
                            <option value="7d">Last 7 days</option>
                            <option value="28d">Last 28 days</option>
                            <option value="6m">Last 6 months</option>
                            <option value="all">All dates</option>
                            <option value="custom">Custom date window</option>
                        </select>
                    </label>

                    {rangePreset === 'custom' && (
                        <>
                            <label className="anomalies-field">
                                <span>From date</span>
                                <input
                                    type="date"
                                    value={dateFrom}
                                    disabled={Boolean(activeReportId)}
                                    onChange={(e) => {
                                        setDateFrom(e.target.value);
                                        setPage(1);
                                    }}
                                />
                            </label>
                            <label className="anomalies-field">
                                <span>To date</span>
                                <input
                                    type="date"
                                    value={dateTo}
                                    disabled={Boolean(activeReportId)}
                                    onChange={(e) => {
                                        setDateTo(e.target.value);
                                        setPage(1);
                                    }}
                                />
                            </label>
                        </>
                    )}

                    <label className="anomalies-field">
                        <span>Category filter</span>
                        <input
                            type="text"
                            placeholder="Optional category"
                            value={categoryFilter}
                            disabled={Boolean(activeReportId)}
                            onChange={(e) => {
                                setCategoryFilter(e.target.value);
                                setPage(1);
                            }}
                        />
                    </label>

                    <label className="anomalies-field">
                        <span>{user.domain !== 'ecommerce' ? 'Transaction type' : 'Store filter'}</span>
                        <input
                            type="text"
                            placeholder={user.domain !== 'ecommerce' ? 'sale, expense, purchase, refund' : 'Filter by Store ID'}
                            value={user.domain !== 'ecommerce' ? txnTypeFilter : storeFilter}
                            disabled={Boolean(activeReportId)}
                            onChange={(e) => {
                                if (user.domain !== 'ecommerce') {
                                    setTxnTypeFilter(e.target.value);
                                } else {
                                    setStoreFilter(e.target.value);
                                }
                                setPage(1);
                            }}
                        />
                    </label>
                </div>
            </section>

            {/* Display Filters (narrow displayed findings only) */}
            <section className="anomalies-filter-panel display-filter-panel" aria-label="Display filters">
                <div className="anomalies-filter-panel-head">
                    <div className="anomalies-filter-heading">
                        <Filter size={15} aria-hidden="true" />
                        <h2>Display filters</h2>
                    </div>
                    <span className="anomalies-filter-hint">
                        Narrows shown findings without re-scoping the scanned records
                    </span>
                </div>

                <div className="anomalies-filter-grid">
                    <label className="anomalies-field">
                        <span>Severity</span>
                        <select
                            value={severityFilter}
                            onChange={(e) => {
                                setSeverityFilter(e.target.value);
                                setPage(1);
                            }}
                            aria-label="Filter by severity"
                        >
                            <option value="all">All severities</option>
                            <option value="critical">Critical</option>
                            <option value="high">High</option>
                            <option value="medium">Medium</option>
                            <option value="low">Low</option>
                        </select>
                    </label>

                    <label className="anomalies-field">
                        <span>Anomaly type</span>
                        <select
                            value={typeFilter}
                            onChange={(e) => {
                                setTypeFilter(e.target.value);
                                setPage(1);
                            }}
                            aria-label="Filter by anomaly type"
                        >
                            <option value="all">All anomaly types</option>
                            {displayState.availableTypes.map((t) => (
                                <option key={t} value={t}>
                                    {formatAnomalyType(t)}
                                </option>
                            ))}
                        </select>
                    </label>

                    <label className="anomalies-field anomalies-search-field">
                        <span>Search finding / record</span>
                        <div className="anomalies-search-wrap">
                            <Search size={14} aria-hidden="true" />
                            <input
                                type="search"
                                placeholder="Invoice, order ID, product, explanation…"
                                value={searchText}
                                onChange={(e) => {
                                    setSearchText(e.target.value);
                                    setPage(1);
                                }}
                            />
                        </div>
                    </label>

                    {(severityFilter !== 'all' || typeFilter !== 'all' || searchText.trim()) && (
                        <div className="anomalies-clear-wrap">
                            <button
                                type="button"
                                className="anomalies-clear-btn"
                                onClick={() => {
                                    setSeverityFilter('all');
                                    setTypeFilter('all');
                                    setSearchText('');
                                    setPage(1);
                                }}
                            >
                                Reset display filters
                            </button>
                        </div>
                    )}
                </div>
            </section>

            {/* Coverage Notice */}
            {skippedChecks.length > 0 && !error && (
                <div className="anomalies-coverage-banner" role="note">
                    <strong>Partial scan coverage — insufficient data for:</strong>{' '}
                    {skippedChecks
                        .map((c) => `${c.label}${c.reason ? ` (${c.reason})` : ''}`)
                        .join(' · ')}
                </div>
            )}

            {/* Results Summary */}
            {!error && (
                <div className="anomalies-summary-bar">
                    <span>
                        Showing <strong>{displayState.rows.length}</strong> of{' '}
                        <strong>{displayState.filteredTotal}</strong> matching findings
                        {displayState.filteredTotal !== displayState.totalAnomalies && (
                            <> (out of {displayState.totalAnomalies} total flagged)</>
                        )}
                    </span>
                    {displayState.totalPages > 1 && (
                        <span>
                            Page <strong>{displayState.currentPage}</strong> of <strong>{displayState.totalPages}</strong>
                        </span>
                    )}
                </div>
            )}

            {/* Content / Table Area */}
            {loading && displayState.rows.length === 0 ? (
                <div className="anomalies-state-card" role="status">
                    <RefreshCw size={18} className="animate-spin" aria-hidden="true" />
                    <span>Scanning source records for anomalies…</span>
                </div>
            ) : error ? (
                <div className="anomalies-state-card is-error" role="alert">
                    <div>
                        <strong>Scan failed:</strong> {error}
                    </div>
                    <button
                        type="button"
                        className="anomalies-banner-btn"
                        onClick={() => {
                            void runLiveScan(page);
                        }}
                    >
                        Retry scan
                    </button>
                </div>
            ) : !sourcePath && !activeReportId ? (
                <div className="anomalies-state-card" role="status">
                    <Database size={18} aria-hidden="true" />
                    <span>Connect or select a data source to review anomalies.</span>
                </div>
            ) : scanResult?.scan_status === 'insufficient_data' && displayState.rows.length === 0 ? (
                <div className="anomalies-state-card is-warn" role="status">
                    <Clock size={18} aria-hidden="true" />
                    <div>
                        <strong>Insufficient data to run anomaly checks</strong>
                        <p>
                            {scanResult.insufficient_data_reasons && scanResult.insufficient_data_reasons.length > 0
                                ? scanResult.insufficient_data_reasons.join(' · ')
                                : 'Widen the date range or include more records.'}
                        </p>
                    </div>
                </div>
            ) : displayState.rows.length === 0 ? (
                <div className="anomalies-state-card is-clean" role="status">
                    <CheckCircle2 size={18} aria-hidden="true" />
                    <div>
                        <strong>
                            {displayState.totalAnomalies === 0
                                ? 'No anomalies flagged in this scope'
                                : 'No findings match the active display filters'}
                        </strong>
                    </div>
                </div>
            ) : (
                <div className="anomalies-table-wrap">
                    <table className="anomalies-table">
                        <thead>
                            <tr>
                                <th scope="col">Severity</th>
                                <th scope="col">Anomaly Name</th>
                                <th scope="col">Domain</th>
                                <th scope="col">Affected Product / Order</th>
                                <th scope="col">Observed Value</th>
                                <th scope="col">Expected Value</th>
                                <th scope="col">Detection Reason</th>
                                <th scope="col">Detection Date</th>
                            </tr>
                        </thead>
                        <tbody>
                            {displayState.rows.map((finding, idx) => {
                                const sev = (finding.severity || 'medium').toLowerCase();
                                const affectedCount = finding.affected_count ?? finding.affected_records?.length ?? 1;
                                const isGrouped = Boolean(finding.is_grouped || affectedCount > 1);
                                const obsText = formatFindingValue(
                                    finding.observed_value ?? finding.metric_value,
                                    finding.unit,
                                    fallbackCurrency
                                );
                                const refText = finding.expected_range
                                    || (finding.reference_value !== undefined && finding.reference_value !== null
                                        ? formatFindingValue(finding.reference_value, finding.unit, fallbackCurrency)
                                        : finding.threshold !== undefined && finding.threshold !== null
                                            ? `Threshold ${formatFindingValue(finding.threshold, finding.unit, fallbackCurrency)}`
                                            : 'Rule check');
                                const srcDisplay = finding.scope?.source_label
                                    || (finding.source_file ? (finding.source_file.split(/[\\/]/).pop() || finding.source_file) : activeSourceLabel);
                                const rawDomain = (finding.domain || finding.scope?.domain || scanResult?.domain || user.domain || '').toLowerCase();
                                const domainLabel = rawDomain === 'ecommerce' ? 'E-commerce' : rawDomain === 'pharmacy' ? 'Pharmacy' : rawDomain === 'finance' ? 'Finance' : (rawDomain || 'General');
                                const reasonText = finding.rule_reason || finding.explanation || finding.description || 'Rule check';
                                const detectedDate =
                                    finding.detected_date
                                    || finding.affected_records?.find((r) => r?.date)?.date
                                    || (finding.metadata?.date ? String(finding.metadata.date) : null)
                                    || 'N/A';

                                return (
                                    <tr key={finding.id || `${finding.anomaly_type}-${idx}`} className="anomalies-table-row">
                                        <td>
                                            <span className={`anomalies-sev-badge sev-${sev}`}>
                                                {formatSeverityLabel(finding.severity)}
                                            </span>
                                        </td>
                                        <td>
                                            <button
                                                type="button"
                                                className="anomalies-row-trigger"
                                                onClick={() => setDrawerFinding(finding)}
                                            >
                                                <span className="anomalies-row-title">
                                                    {finding.title || formatAnomalyType(finding.anomaly_type)}
                                                </span>
                                                <span className="anomalies-row-type-sub">
                                                    {formatAnomalyType(finding.anomaly_type)}
                                                    {finding.triage_status && finding.triage_status !== 'open' && (
                                                        <> · <strong style={{ textTransform: 'capitalize' }}>{finding.triage_status}</strong></>
                                                    )}
                                                </span>
                                            </button>
                                        </td>
                                        <td>
                                            <span className="anomalies-domain-pill">{domainLabel}</span>
                                        </td>
                                        <td>
                                            <div className="anomalies-affected-cell">
                                                <span className="anomalies-affected-ref">
                                                    {formatShortProvenance(finding)}
                                                </span>
                                                {isGrouped && (
                                                    <span className="anomalies-grouped-badge">
                                                        Grouped · {affectedCount} records
                                                    </span>
                                                )}
                                            </div>
                                        </td>
                                        <td className="anomalies-num-cell">{obsText}</td>
                                        <td className="anomalies-ref-cell">{refText}</td>
                                        <td className="anomalies-ref-cell" title={reasonText}>
                                            {reasonText}
                                        </td>
                                        <td>
                                            <span className="anomalies-source-cell" title={srcDisplay}>
                                                <Clock size={13} aria-hidden="true" />
                                                {detectedDate}
                                            </span>
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            )}

            {/* Pagination Footer */}
            {displayState.totalPages > 1 && (
                <nav className="anomalies-pagination" aria-label="Anomaly findings pagination">
                    <button
                        type="button"
                        disabled={displayState.currentPage <= 1 || loading}
                        onClick={() => setPage((p) => Math.max(1, p - 1))}
                    >
                        <ChevronLeft size={15} aria-hidden="true" /> Previous
                    </button>
                    <span>
                        Page {displayState.currentPage} of {displayState.totalPages}
                    </span>
                    <button
                        type="button"
                        disabled={displayState.currentPage >= displayState.totalPages || loading}
                        onClick={() => setPage((p) => p + 1)}
                    >
                        Next <ChevronRight size={15} aria-hidden="true" />
                    </button>
                </nav>
            )}

            <AnomalyDetailDrawer
                isOpen={Boolean(drawerFinding)}
                finding={drawerFinding}
                domain={scanResult?.scope?.domain || user.domain}
                sourcePath={scanResult?.scope?.source_path ?? sourcePath}
                revision={scanResult?.revision ?? scanResult?.scope?.revision ?? null}
                rangePreset={scanResult?.scope?.range_preset ?? (rangePreset === 'custom' ? 'all' : rangePreset)}
                filters={{
                    ...(scanResult?.scope?.business_filters || {}),
                    ...effectiveFilters,
                    ...(scanResult?.scope?.date_from ? { date_from: scanResult.scope.date_from } : {}),
                    ...(scanResult?.scope?.date_to ? { date_to: scanResult.scope.date_to } : {}),
                }}
                reportId={activeReportId}
                currency={fallbackCurrency}
                onTriageUpdated={(fid, nextStatus) => {
                    const patchList = (prev: AnomalyScanResponse | null): AnomalyScanResponse | null =>
                        prev
                            ? {
                                  ...prev,
                                  anomalies: (prev.anomalies || []).map((a) =>
                                      a.id === fid ? { ...a, triage_status: nextStatus } : a
                                  ),
                              }
                            : prev;
                    setScanResult(patchList);
                    setReportScanData(patchList);
                    setDrawerFinding((prev) => (prev && prev.id === fid ? { ...prev, triage_status: nextStatus } : prev));
                }}
                onClose={handleCloseDrawer}
                onRescan={() => {
                    if (activeReportId) {
                        handleSwitchToLive();
                    } else {
                        void runLiveScan(page);
                    }
                }}
            />
        </div>
    );
}


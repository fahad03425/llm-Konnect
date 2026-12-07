import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useSearchParams, Link } from 'react-router-dom';
import {
    ShieldAlert,
    CheckCircle2,
    Clock,
    Database,
    RefreshCw,
    Search,
    ArrowRight,
    ChevronLeft,
    ChevronRight,
    Receipt,
    Package,
    TrendingUp,
    Plus,
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { apiFetch } from '../../utils/api';
import { getCustomDbGroups, type CustomDbGroup } from '../../utils/dbGroups';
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
import {
    type PharmacyAlertCategory,
    PHARMACY_ALERT_CATEGORIES,
    getPharmacyLitePresentation,
    isFindingReviewed,
} from '../../utils/pharmacyAlerts';

interface DatasetOption {
    name: string;
    path: string;
    kind: string;
    dbName?: string;
}

const RANGE_LABELS: Record<'7d' | '28d' | '6m' | 'all', string> = {
    '7d': 'Last 7 days',
    '28d': 'Last 28 days',
    '6m': 'Last 6 months',
    all: 'All dates',
};

export const LiteStoreAlerts: React.FC = () => {
    const { user } = useUser();
    const isPharmacy = user.domain === 'pharmacy';
    const [searchParams, setSearchParams] = useSearchParams();

    const urlSource = searchParams.get('source');
    const urlRange = searchParams.get('range');
    const urlFindingId = searchParams.get('finding_id');

    const [datasets, setDatasets] = useState<DatasetOption[]>([]);
    const [customGroupsVersion, setCustomGroupsVersion] = useState(0);
    const [sourcePath, setSourcePath] = useState<string>(() => {
        if (urlSource) return urlSource;
        try {
            return sessionStorage.getItem(`llm_konnect_home_source_${user.domain}`) || '';
        } catch {
            return '';
        }
    });
    const [rangePreset, setRangePreset] = useState<'7d' | '28d' | '6m' | 'all'>(() => {
        if (urlRange === '7d' || urlRange === '28d' || urlRange === '6m' || urlRange === 'all') {
            return urlRange;
        }
        return '28d';
    });

    const [scanResult, setScanResult] = useState<AnomalyScanResponse | null>(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const [categoryFilter, setCategoryFilter] = useState<'all' | PharmacyAlertCategory>('all');
    const [searchText, setSearchText] = useState('');
    const [showReviewed, setShowReviewed] = useState(false);
    const [page, setPage] = useState(1);
    const pageSize = 15;

    const [drawerFinding, setDrawerFinding] = useState<AnomalyFinding | null>(null);
    const scanReqSeqRef = useRef(0);
    const deepLinkHandledRef = useRef<string | null>(null);

    // Sync custom DB group updates
    useEffect(() => {
        const bump = () => setCustomGroupsVersion((v) => v + 1);
        const onStorage = (e: StorageEvent) => {
            if (!e.key || e.key.startsWith('llm_konnect_custom_db_groups')) bump();
        };
        window.addEventListener('custom-db-groups-changed', bump);
        window.addEventListener('storage', onStorage);
        return () => {
            window.removeEventListener('custom-db-groups-changed', bump);
            window.removeEventListener('storage', onStorage);
        };
    }, []);

    // Load available data sources for active domain
    useEffect(() => {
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
                    const dbKey = grp.dbNames.join(',');
                    return {
                        name: `${grp.name} (${grp.dbNames.join(' + ')})`,
                        path: `db://${dbKey}`,
                        kind: 'whole_db',
                        dbName: dbKey,
                    };
                });

            const seen = new Set<string>();
            const merged: DatasetOption[] = [];
            for (const entry of [...customGroupEntries, ...items]) {
                if (!entry.path || seen.has(entry.path)) continue;
                seen.add(entry.path);
                merged.push(entry);
            }

            if (cancelled) return;
            setDatasets(merged);
            setSourcePath((prev) => {
                if (urlSource) return urlSource;
                if (prev && merged.some((d) => d.path === prev)) return prev;
                try {
                    const saved = sessionStorage.getItem(`llm_konnect_home_source_${user.domain}`);
                    if (saved && merged.some((d) => d.path === saved)) return saved;
                } catch {}
                return customGroupEntries[0]?.path || merged[0]?.path || prev || '';
            });
        };
        void loadCatalog();
        return () => {
            cancelled = true;
        };
    }, [user.domain, urlSource, customGroupsVersion]);

    const runScan = useCallback(async () => {
        if (!sourcePath) {
            setScanResult(null);
            setError(null);
            return;
        }
        const seq = ++scanReqSeqRef.current;
        setLoading(true);
        setError(null);

        try {
            const res = await apiFetch('/api/anomaly/scan', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    file_path: sourcePath,
                    domain: user.domain,
                    range_preset: rangePreset,
                    page: 1,
                    page_size: 200,
                    max_records_per_finding: 10,
                    include_explanations: true,
                    use_llm_explanations: false,
                }),
            });
            if (seq !== scanReqSeqRef.current) return;
            if (!res.ok) {
                let msg = `Could not run store check (${res.status})`;
                try {
                    const errJson = await res.json();
                    if (errJson?.detail) msg = String(errJson.detail);
                } catch {}
                throw new Error(msg);
            }
            const data: AnomalyScanResponse = await res.json();
            if (seq !== scanReqSeqRef.current) return;
            setScanResult(data);
            setError(data.scan_status === 'error' ? (data.error || 'Store check failed') : null);
        } catch (err: any) {
            if (seq !== scanReqSeqRef.current) return;
            setScanResult(null);
            setError(err?.message || 'Could not run store check');
        } finally {
            if (seq === scanReqSeqRef.current) setLoading(false);
        }
    }, [sourcePath, user.domain, rangePreset]);

    useEffect(() => {
        void runScan();
    }, [runScan]);

    // Deep-link support (?finding_id=...)
    useEffect(() => {
        if (!urlFindingId || deepLinkHandledRef.current === urlFindingId) return;
        const list = scanResult?.anomalies || [];
        const match = list.find((f) => f.id === urlFindingId);
        if (match) {
            deepLinkHandledRef.current = urlFindingId;
            setDrawerFinding(match);
        }
    }, [urlFindingId, scanResult]);

    const sortedFindings = useMemo(
        () => sortFindingsBySeverity(scanResult?.anomalies || []),
        [scanResult]
    );

    const pharmacyEntries = useMemo(() => {
        if (!isPharmacy) return [];
        return sortedFindings.map((finding) => ({
            finding,
            view: getPharmacyLitePresentation(finding, 'PKR'),
        }));
    }, [isPharmacy, sortedFindings]);

    const openCount = useMemo(
        () => sortedFindings.filter((f) => !isFindingReviewed(f)).length,
        [sortedFindings]
    );
    const reviewedCount = sortedFindings.length - openCount;

    const categoryCounts = useMemo(() => {
        const counts: Record<PharmacyAlertCategory, number> = {
            cash_billing: 0,
            stock_rates: 0,
            sales_demand: 0,
        };
        const pool = showReviewed ? pharmacyEntries : pharmacyEntries.filter((e) => !e.view.isReviewed);
        for (const e of pool) counts[e.view.category] += 1;
        return counts;
    }, [pharmacyEntries, showReviewed]);

    const summaryStats = useMemo(() => {
        let urgent = 0;
        let totalRs = 0;
        for (const e of pharmacyEntries) {
            if (e.view.isReviewed) continue;
            const sev = (e.finding.severity || '').toLowerCase();
            if (sev === 'critical' || sev === 'high') urgent += 1;
            if (e.view.rupeeImpact && e.view.rupeeImpact > 0) totalRs += e.view.rupeeImpact;
        }
        return { urgent, totalRs: Math.round(totalRs) };
    }, [pharmacyEntries]);

    const filteredItems = useMemo(() => {
        const q = searchText.trim().toLowerCase();
        if (isPharmacy) {
            let list = showReviewed ? pharmacyEntries : pharmacyEntries.filter((e) => !e.view.isReviewed);
            if (categoryFilter !== 'all') {
                list = list.filter((e) => e.view.category === categoryFilter);
            }
            if (q) {
                list = list.filter(({ finding, view }) => {
                    const hay = `${view.headline} ${view.summary} ${view.referenceText} ${view.shortType} ${view.actionTip} ${finding.title || ''}`.toLowerCase();
                    return hay.includes(q);
                });
            }
            return list;
        }

        let list = showReviewed ? sortedFindings : sortedFindings.filter((f) => !isFindingReviewed(f));
        if (q) {
            list = list.filter((f) => {
                const hay = `${f.title || ''} ${f.anomaly_type || ''} ${f.description || ''} ${f.source_summary || ''}`.toLowerCase();
                return hay.includes(q);
            });
        }
        return list.map((finding) => ({ finding, view: null }));
    }, [isPharmacy, pharmacyEntries, sortedFindings, showReviewed, categoryFilter, searchText]);

    const totalPages = Math.max(1, Math.ceil(filteredItems.length / pageSize));
    const safePage = Math.min(page, totalPages);
    const pagedItems = filteredItems.slice((safePage - 1) * pageSize, safePage * pageSize);

    const skippedChecks = useMemo(
        () => (scanResult?.coverage || []).filter((c) => c.status !== 'checked'),
        [scanResult]
    );

    const activeSourceName = useMemo(() => {
        const found = datasets.find((d) => d.path === sourcePath);
        if (found) return found.name;
        if (scanResult?.scope?.source_label) return scanResult.scope.source_label;
        if (!sourcePath) return 'No data connected';
        return sourcePath.replace(/^db:\/\//, '').split(/[\\/]/).pop() || sourcePath;
    }, [datasets, sourcePath, scanResult]);

    const activeRangeLabel = RANGE_LABELS[rangePreset] || rangePreset;

    const handleSourceChange = (nextPath: string) => {
        setSourcePath(nextPath);
        setPage(1);
        try {
            sessionStorage.setItem(`llm_konnect_home_source_${user.domain}`, nextPath);
        } catch {}
    };

    const handleCloseDrawer = () => {
        setDrawerFinding(null);
        if (searchParams.has('finding_id')) {
            const next = new URLSearchParams(searchParams);
            next.delete('finding_id');
            setSearchParams(next, { replace: true });
        }
    };

    const handleTriageUpdated = (findingId: string, status: string) => {
        setScanResult((prev) =>
            prev
                ? {
                      ...prev,
                      anomalies: (prev.anomalies || []).map((item) =>
                          item.id === findingId ? { ...item, triage_status: status } : item
                      ),
                  }
                : prev
        );
        setDrawerFinding((prev) =>
            prev && prev.id === findingId ? { ...prev, triage_status: status } : prev
        );
    };

    return (
        <div className="lite-store-alerts-page">
            {/* Top Controls Banner */}
            <div className="card pad lite-alerts-controls-card">
                <div className="lite-alerts-controls-left">
                    <div className="lite-alerts-hero-icon">
                        <ShieldAlert size={20} aria-hidden="true" />
                    </div>
                    <div>
                        <div className="lite-anomalies-heading-row">
                            <h2 className="lite-alerts-page-title">Store Alerts</h2>
                            {openCount > 0 ? (
                                <span className="lite-anomalies-count has-flags">
                                    {openCount} to check
                                </span>
                            ) : (
                                !loading && !error && sourcePath && (
                                    <span className="lite-anomalies-count zero-flags">
                                        All clear
                                    </span>
                                )
                            )}
                        </div>
                        <p className="lite-anomalies-scope">
                            {isPharmacy
                                ? `Daily check on bills, discounts, stock & medicine sales · ${activeRangeLabel}`
                                : `Daily check on orders, returns & store activity · ${activeRangeLabel}`}
                        </p>
                    </div>
                </div>

                <div className="lite-alerts-controls-right">
                    <label className="lite-alerts-select-wrap">
                        <Database size={14} aria-hidden="true" />
                        <select
                            aria-label="Data source"
                            value={sourcePath}
                            onChange={(e) => handleSourceChange(e.target.value)}
                            className="lite-alerts-select"
                        >
                            {datasets.length === 0 && !sourcePath && (
                                <option value="">No source connected</option>
                            )}
                            {sourcePath && !datasets.some((d) => d.path === sourcePath) && (
                                <option value={sourcePath}>{activeSourceName}</option>
                            )}
                            {datasets.map((d) => (
                                <option key={d.path} value={d.path}>
                                    {d.name}
                                </option>
                            ))}
                        </select>
                    </label>

                    <select
                        aria-label="Date range"
                        value={rangePreset}
                        onChange={(e) => {
                            setRangePreset(e.target.value as '7d' | '28d' | '6m' | 'all');
                            setPage(1);
                        }}
                        className="lite-alerts-select"
                    >
                        <option value="7d">Last 7 Days</option>
                        <option value="28d">Last 28 Days</option>
                        <option value="6m">Last 6 Months</option>
                        <option value="all">All Available Records</option>
                    </select>

                    <button
                        type="button"
                        className="lite-anomalies-toggle"
                        disabled={loading || !sourcePath}
                        onClick={() => void runScan()}
                        style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                    >
                        <RefreshCw size={14} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
                        {loading ? 'Checking…' : 'Refresh'}
                    </button>
                </div>
            </div>

            {!sourcePath ? (
                <div className="card pad lite-alerts-empty-source">
                    <Database size={28} aria-hidden="true" color="var(--ink-secondary)" />
                    <h3>Connect your store data first</h3>
                    <p>Upload a sales file or connect your POS database to start seeing Store Alerts.</p>
                    <Link to="/connect" className="lite-alerts-connect-btn">
                        <Plus size={16} /> Add Data
                    </Link>
                </div>
            ) : (
                <section className="panel lite-anomalies-panel lite-store-alerts-panel" style={{ marginTop: 0 }}>
                    {/* Owner Summary Strip */}
                    {isPharmacy && openCount > 0 && !error && (
                        <div className="lite-alerts-summary-strip" role="status" style={{ marginTop: 0 }}>
                            <span>
                                {summaryStats.urgent > 0 ? (
                                    <>
                                        <strong>{summaryStats.urgent}</strong> urgent to check today
                                    </>
                                ) : (
                                    <>
                                        <strong>{openCount}</strong> {openCount === 1 ? 'item' : 'items'} worth checking
                                    </>
                                )}
                                {summaryStats.totalRs > 0 && (
                                    <>
                                        {' · '}
                                        <strong>Rs {summaryStats.totalRs.toLocaleString('en-PK')}</strong> across flagged bills &amp; discounts
                                    </>
                                )}
                            </span>
                        </div>
                    )}

                    {/* Search & Category Filter Bar */}
                    {sortedFindings.length > 0 && !error && (
                        <div className="lite-alerts-toolbar">
                            {isPharmacy && (
                                <div className="lite-alerts-tabs" role="tablist" aria-label="Filter store alerts by area" style={{ marginTop: 0 }}>
                                    <button
                                        type="button"
                                        role="tab"
                                        aria-selected={categoryFilter === 'all'}
                                        className={`lite-alerts-tab${categoryFilter === 'all' ? ' is-active' : ''}`}
                                        onClick={() => {
                                            setCategoryFilter('all');
                                            setPage(1);
                                        }}
                                    >
                                        All ({showReviewed ? sortedFindings.length : openCount})
                                    </button>
                                    {PHARMACY_ALERT_CATEGORIES.map((cat) => {
                                        const count = categoryCounts[cat.id];
                                        if (count === 0 && categoryFilter !== cat.id) return null;
                                        const CatIcon =
                                            cat.id === 'cash_billing'
                                                ? Receipt
                                                : cat.id === 'stock_rates'
                                                    ? Package
                                                    : TrendingUp;
                                        return (
                                            <button
                                                key={cat.id}
                                                type="button"
                                                role="tab"
                                                aria-selected={categoryFilter === cat.id}
                                                className={`lite-alerts-tab${categoryFilter === cat.id ? ' is-active' : ''}`}
                                                onClick={() => {
                                                    setCategoryFilter(cat.id);
                                                    setPage(1);
                                                }}
                                                title={cat.description}
                                            >
                                                <CatIcon size={13} aria-hidden="true" />
                                                <span>{cat.label}</span>
                                                <span className="lite-alerts-tab-count">{count}</span>
                                            </button>
                                        );
                                    })}
                                </div>
                            )}

                            <div className="lite-alerts-search-row">
                                <div className="lite-alerts-search-box">
                                    <Search size={14} aria-hidden="true" />
                                    <input
                                        type="search"
                                        placeholder={isPharmacy ? 'Search medicine, bill #, cashier…' : 'Search order, product…'}
                                        value={searchText}
                                        onChange={(e) => {
                                            setSearchText(e.target.value);
                                            setPage(1);
                                        }}
                                    />
                                </div>
                                {reviewedCount > 0 && (
                                    <button
                                        type="button"
                                        className={`lite-anomalies-toggle${showReviewed ? ' is-active' : ''}`}
                                        onClick={() => {
                                            setShowReviewed((prev) => !prev);
                                            setPage(1);
                                        }}
                                    >
                                        {showReviewed ? 'Hide checked' : `Show checked (${reviewedCount})`}
                                    </button>
                                )}
                            </div>
                        </div>
                    )}

                    {/* States & List */}
                    {loading && sortedFindings.length === 0 && !error ? (
                        <div className="lite-anomalies-state is-loading" role="status">
                            <RefreshCw size={15} className="animate-spin" aria-hidden="true" />
                            <span>Checking your bills, discounts, and stock for {activeRangeLabel.toLowerCase()}…</span>
                        </div>
                    ) : error ? (
                        <div className="lite-anomalies-state is-error" role="alert">
                            <div className="lite-anomalies-state-text">
                                <strong>Could not run store check</strong>
                                <span>{error}</span>
                            </div>
                            <button
                                type="button"
                                className="lite-anomalies-retry-btn"
                                onClick={() => void runScan()}
                            >
                                <RefreshCw size={13} aria-hidden="true" /> Try again
                            </button>
                        </div>
                    ) : scanResult?.scan_status === 'insufficient_data' && sortedFindings.length === 0 ? (
                        <div className="lite-anomalies-state is-insufficient" role="status">
                            <Clock size={15} aria-hidden="true" />
                            <div className="lite-anomalies-state-text">
                                <strong>Need a bit more sales history</strong>
                                <span>
                                    Add more days of sales or switch the date range above to run all store checks.
                                </span>
                            </div>
                        </div>
                    ) : filteredItems.length === 0 ? (
                        <div className="lite-anomalies-state is-clean" role="status">
                            <CheckCircle2 size={16} aria-hidden="true" />
                            <div className="lite-anomalies-state-text">
                                <strong>
                                    {searchText.trim()
                                        ? 'No matching alerts found'
                                        : reviewedCount > 0 && !showReviewed
                                            ? 'All alerts checked!'
                                            : 'All clear — no store alerts'}
                                </strong>
                                <span>
                                    {searchText.trim()
                                        ? 'Try clearing your search or switching the category filter.'
                                        : reviewedCount > 0 && !showReviewed
                                            ? `You have reviewed all ${reviewedCount} alerts for ${activeRangeLabel.toLowerCase()}.`
                                            : `Your bills, discounts, and stock look normal for ${activeRangeLabel.toLowerCase()}.`}
                                </span>
                            </div>
                        </div>
                    ) : (
                        <>
                            {loading && (
                                <div className="lite-anomalies-updating" role="status">
                                    <RefreshCw size={13} className="animate-spin" aria-hidden="true" />
                                    <span>Updating store checks…</span>
                                </div>
                            )}

                            <ul className="lite-anomalies-list lite-store-alerts-list">
                                {pagedItems.map(({ finding, view }, idx) => {
                                    const sev = (finding.severity || 'medium').toLowerCase();
                                    const reviewed = isFindingReviewed(finding);
                                    if (isPharmacy && view) {
                                        return (
                                            <li
                                                key={finding.id || `${finding.anomaly_type}-${idx}`}
                                                className="lite-anomaly-list-item"
                                            >
                                                <button
                                                    type="button"
                                                    className={`lite-anomaly-row lite-store-alert-card${reviewed ? ' is-reviewed' : ''}`}
                                                    onClick={() => setDrawerFinding(finding)}
                                                >
                                                    <div className="lite-anomaly-row-main">
                                                        <div className="lite-anomaly-row-top">
                                                            <span className={`lite-anomaly-sev sev-${sev}`}>
                                                                {view.severityLabel}
                                                            </span>
                                                            <span className="lite-alert-category-chip">
                                                                {view.categoryLabel}
                                                            </span>
                                                            {reviewed && (
                                                                <span className="lite-alert-reviewed-chip">
                                                                    {view.triageLabel}
                                                                </span>
                                                            )}
                                                            <span className="lite-anomaly-title">{view.headline}</span>
                                                        </div>
                                                        <div className="lite-store-alert-summary">{view.summary}</div>
                                                        <div className="lite-store-alert-meta">
                                                            <span className="lite-anomaly-ref">{view.referenceText}</span>
                                                            <span className="lite-store-alert-action">
                                                                <strong>Next step:</strong> {view.actionTip}
                                                            </span>
                                                        </div>
                                                    </div>
                                                    <div className="lite-anomaly-row-right">
                                                        {view.valueDisplay !== 'N/A' && (
                                                            <span className="lite-anomaly-value">{view.valueDisplay}</span>
                                                        )}
                                                        <ArrowRight size={15} aria-hidden="true" className="lite-anomaly-arrow" />
                                                    </div>
                                                </button>
                                            </li>
                                        );
                                    }

                                    const titleText = finding.title || formatAnomalyType(finding.anomaly_type);
                                    const provenance = formatShortProvenance(finding);
                                    const obsVal = formatFindingValue(
                                        finding.observed_value ?? finding.metric_value,
                                        finding.unit,
                                        'USD'
                                    );
                                    return (
                                        <li
                                            key={finding.id || `${finding.anomaly_type}-${idx}`}
                                            className="lite-anomaly-list-item"
                                        >
                                            <button
                                                type="button"
                                                className={`lite-anomaly-row${reviewed ? ' is-reviewed' : ''}`}
                                                onClick={() => setDrawerFinding(finding)}
                                            >
                                                <div className="lite-anomaly-row-main">
                                                    <div className="lite-anomaly-row-top">
                                                        <span className={`lite-anomaly-sev sev-${sev}`}>
                                                            {formatSeverityLabel(finding.severity)}
                                                        </span>
                                                        <span className="lite-anomaly-title">{titleText}</span>
                                                    </div>
                                                    <div className="lite-anomaly-ref">{provenance}</div>
                                                </div>
                                                <div className="lite-anomaly-row-right">
                                                    {obsVal !== 'N/A' && (
                                                        <span className="lite-anomaly-value">{obsVal}</span>
                                                    )}
                                                    <ArrowRight size={14} aria-hidden="true" className="lite-anomaly-arrow" />
                                                </div>
                                            </button>
                                        </li>
                                    );
                                })}
                            </ul>

                            {totalPages > 1 && (
                                <div className="lite-alerts-pagination">
                                    <button
                                        type="button"
                                        className="lite-anomalies-toggle"
                                        disabled={safePage <= 1}
                                        onClick={() => setPage((p) => Math.max(1, p - 1))}
                                        style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                    >
                                        <ChevronLeft size={14} /> Previous
                                    </button>
                                    <span className="lite-alerts-page-info">
                                        Page {safePage} of {totalPages} ({filteredItems.length} alerts)
                                    </span>
                                    <button
                                        type="button"
                                        className="lite-anomalies-toggle"
                                        disabled={safePage >= totalPages}
                                        onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                                        style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}
                                    >
                                        Next <ChevronRight size={14} />
                                    </button>
                                </div>
                            )}
                        </>
                    )}

                    {skippedChecks.length > 0 && !error && !(scanResult?.scan_status === 'insufficient_data' && sortedFindings.length === 0) && (
                        <div className="lite-anomalies-partial" role="note">
                            Some extra checks (such as stock or discount comparisons) were skipped because this file does not include those columns yet.
                        </div>
                    )}
                </section>
            )}

            <AnomalyDetailDrawer
                isOpen={Boolean(drawerFinding)}
                finding={drawerFinding}
                domain={user.domain}
                sourcePath={sourcePath}
                revision={scanResult?.revision ?? null}
                rangePreset={rangePreset}
                currency={isPharmacy ? 'PKR' : 'USD'}
                onClose={handleCloseDrawer}
                onRescan={() => void runScan()}
                onTriageUpdated={handleTriageUpdated}
            />
        </div>
    );
};

export default LiteStoreAlerts;

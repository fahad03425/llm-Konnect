import { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
    AlertTriangle, ArrowRight, Boxes, Check, CheckCircle2, ChevronDown, Database, FileSpreadsheet, RefreshCw, Table2
} from 'lucide-react';
import {
    type AnomalyFinding,
    type AnomalyScanResponse,
    formatFindingValue,
    formatSeverityLabel,
    formatShortProvenance,
    sortFindingsBySeverity,
} from '../types/anomaly';
import AnomalyDetailDrawer from '../components/anomaly/AnomalyDetailDrawer';
import {
    AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer
} from 'recharts';
import { useFilePath } from '../context/FileContext';
import { useUser } from '../context/UserContext';
import { getCustomDbGroups, type CustomDbGroup } from '../utils/dbGroups';
import { apiFetch } from '../utils/api';
import LiteDashboard from '../components/lite/LiteDashboard';
import { DrapSafetyCard } from '../components/regulatory/DrapSafetyCard';
import './Dashboard.css';

interface DatasetOption {
    name: string;
    path: string;
    kind: 'whole_db' | 'table' | 'file';
    dbName?: string;
    isCustomGroup?: boolean;
    customGroupName?: string;
}

interface KPIValue {
    name?: string;
    value?: number;
    unit?: string;
    status: 'ok' | 'unavailable';
    formula?: string;
    reason?: string;
}

interface TrendDataPoint {
    period: string;
    revenue: number;
    transaction_count: number;
    moving_average?: number;
}

interface KBStats {
    total_chunks: number;
    collection_name: string;
}

type AnomalyFlagItem = AnomalyFinding;

interface QualityStatus {
    verdict: string;
    is_usable: boolean;
    error_count: number;
    warning_count: number;
    valid_records?: number;
    data_quality_score?: number;
}

// Subtitle context mapping so duplicate units are never rendered
const KPI_DESCRIPTIONS: Record<string, string> = {
    rev: 'Gross sales in selected window',
    gp: 'Revenue minus recorded COGS',
    gm: 'Margin on costed sales',
    tx: 'Completed customer transactions',
    atv: 'Average order / ticket size',
    gmv: 'Total merchandise sales volume',
    ecom_rev: 'Net revenue after returns & discounts',
    refund_rate: 'Share of refunded order volume',
    repeat_rate: 'Customers with >1 completed order',
    skus: 'Distinct product units ordered',
    expenses: 'Recorded operational expenses',
    ebitda: 'Operating earnings balance',
};

// ----------------------------------------------------------------------
// Home Persistent Storage & Cache
// ----------------------------------------------------------------------

interface DashboardCacheEntry {
    kpis: Record<string, KPIValue> | null;
    expiry: Record<string, KPIValue> | null;
    trend: TrendDataPoint[] | null;
    rangeTotalRevenue?: number | null;
    trendRange?: '7d' | '28d' | '6m' | 'all';
    trendGranularity?: 'daily' | 'monthly';
    kbStats: KBStats | null;
    anomalies: AnomalyFlagItem[];
    anomalyScan?: AnomalyScanResponse | null;
    qualityStatus?: QualityStatus | null;
    revision: string;
    sourceDataTimestamp?: string | null;
    publishedAt?: string | null;
    timestamp: number;
    isStale?: boolean;
}

const DASHBOARD_CACHE_PREFIX = 'llm_konnect_home_cache_v4';

function getHomeCacheKey(domain: string, sourcePath: string, range: string, gran: string): string {
    return `${DASHBOARD_CACHE_PREFIX}:${domain}:${sourcePath}:${range}:${gran}`;
}

function getCachedHomeEntry(domain: string, sourcePath: string, range: string, gran: string): DashboardCacheEntry | null {
    try {
        const key = getHomeCacheKey(domain, sourcePath, range, gran);
        const raw = localStorage.getItem(key);
        if (raw) return JSON.parse(raw);
    } catch {}
    return null;
}

function saveCachedHomeEntry(domain: string, sourcePath: string, range: string, gran: string, entry: DashboardCacheEntry) {
    try {
        const key = getHomeCacheKey(domain, sourcePath, range, gran);
        localStorage.setItem(key, JSON.stringify(entry));
    } catch {}
}

const KPISkeleton = () => <div className="skeleton skeleton-kpi" />;
const ChartSkeleton = () => <div className="skeleton skeleton-chart" />;

const RUPEE_LABEL = 'Rs.';

function getCurrencyLabel(currency: string): string {
    const code = currency.trim();
    return code.toUpperCase() === 'PKR' ? RUPEE_LABEL : code;
}

function formatCurrency(value: number, currency = ''): string {
    const label = getCurrencyLabel(currency);
    const amount = value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return label ? `${label} ${amount}` : amount;
}

function formatValue(val: number | undefined | null, unit?: string): string {
    if (val === undefined || val === null || isNaN(val)) return '—';
    if (unit && getCurrencyLabel(unit) === RUPEE_LABEL) return formatCurrency(val, unit);
    if (unit === '%' || unit === 'percent') {
        return `${val >= 0 ? '' : '-'}${Math.abs(val).toFixed(1)}%`;
    }
    if (unit === 'count' || unit === 'units' || unit === 'rows') {
        return Math.round(val).toLocaleString();
    }
    if (unit === 'days') {
        return `${Math.round(val)} days`;
    }
    if (unit === 'stars') {
        return `${val.toFixed(2)} ★`;
    }
    return val.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 2 });
}

function renderCardValue(value: number | undefined, unit: string) {
    if (value !== undefined && value !== null && !isNaN(value) && getCurrencyLabel(unit) === RUPEE_LABEL) {
        return <><span className="metric-currency">{RUPEE_LABEL}</span>{' '}{formatCurrency(value)}</>;
    }
    return formatValue(value, unit);
}

export default function Dashboard() {
    const { activePath: sharedActivePath } = useFilePath();
    const { user, setDomain, activeDomainMeta, appMode } = useUser();
    const [searchParams, setSearchParams] = useSearchParams();

    // 1. Home-Isolated Source Selection
    const [homeSourcePath, setHomeSourcePath] = useState<string>(() => {
        try {
            const saved = sessionStorage.getItem(`llm_konnect_home_source_${user.domain}`);
            if (saved) return saved;
        } catch {}
        return sharedActivePath || '';
    });

    const [trendRange, setTrendRange] = useState<'7d' | '28d' | '6m' | 'all'>('28d');
    const [trendGranularity, setTrendGranularity] = useState<'daily' | 'monthly'>('daily');
    const [showAllAnomalies, setShowAllAnomalies] = useState<boolean>(false);

    // Display state
    const [kpis, setKpis] = useState<Record<string, KPIValue> | null>(() => {
        const c = getCachedHomeEntry(user.domain, homeSourcePath, '28d', 'daily');
        return c?.kpis ?? null;
    });
    const [expiry, setExpiry] = useState<Record<string, KPIValue> | null>(() => {
        const c = getCachedHomeEntry(user.domain, homeSourcePath, '28d', 'daily');
        return c?.expiry ?? null;
    });
    const [trend, setTrend] = useState<TrendDataPoint[] | null>(() => {
        const c = getCachedHomeEntry(user.domain, homeSourcePath, '28d', 'daily');
        return c?.trend ?? null;
    });
    const [rangeTotalRevenue, setRangeTotalRevenue] = useState<number | null>(() => {
        const c = getCachedHomeEntry(user.domain, homeSourcePath, '28d', 'daily');
        return c?.rangeTotalRevenue ?? null;
    });
    const [anomalies, setAnomalies] = useState<AnomalyFlagItem[]>(() => {
        const c = getCachedHomeEntry(user.domain, homeSourcePath, '28d', 'daily');
        return c?.anomalies ?? [];
    });
    const [anomalyScan, setAnomalyScan] = useState<AnomalyScanResponse | null>(() => {
        const c = getCachedHomeEntry(user.domain, homeSourcePath, '28d', 'daily');
        return c?.anomalyScan ?? null;
    });
    const [qualityStatus, setQualityStatus] = useState<QualityStatus | null>(() => {
        const c = getCachedHomeEntry(user.domain, homeSourcePath, '28d', 'daily');
        return c?.qualityStatus ?? null;
    });
    const [currency, setCurrency] = useState<string>(user.domain === 'ecommerce' ? '' : 'PKR');
    const [kbStats, setKbStats] = useState<KBStats | null>(null);

    // Verification & Provenance Metadata
    const [activeRevision, setActiveRevision] = useState<string>('');
    const [lastVerifiedTime, setLastVerifiedTime] = useState<string | null>(null);
    const [isStaleData, setIsStaleData] = useState<boolean>(false);

    // Independent Section Loading States
    const [loadingKpis, setLoadingKpis] = useState(false);
    const [loadingTrend, setLoadingTrend] = useState(false);
    const [loadingExpiry, setLoadingExpiry] = useState(false);
    const [loadingAnomalies, setLoadingAnomalies] = useState(false);
    const [isRefreshing, setIsRefreshing] = useState(false);

    // Independent Section Error States
    const [errorKpis, setErrorKpis] = useState<string | null>(null);
    const [errorTrend, setErrorTrend] = useState<string | null>(null);
    const [errorExpiry, setErrorExpiry] = useState<string | null>(null);
    const [errorAnomalies, setErrorAnomalies] = useState<string | null>(null);

    // Shared Anomaly Detail Drawer State
    const [drawerFinding, setDrawerFinding] = useState<AnomalyFinding | null>(null);
    const [drawerReportId, setDrawerReportId] = useState<string | null>(null);
    const [drawerScopeOverride, setDrawerScopeOverride] = useState<{
        domain?: string;
        sourcePath?: string | null;
        revision?: string | null;
        rangePreset?: string | null;
        filters?: Record<string, any> | null;
    } | null>(null);

    // Source catalog datasets
    const [dbDatasets, setDbDatasets] = useState<DatasetOption[]>([]);
    const [fileDatasets, setFileDatasets] = useState<DatasetOption[]>([]);
    const [isDropdownOpen, setIsDropdownOpen] = useState(false);
    const [customGroupsVersion, setCustomGroupsVersion] = useState(0);
    const dropdownRef = useRef<HTMLDivElement>(null);

    const requestSeqRef = useRef<number>(0);
    const pollTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const abortControllerRef = useRef<AbortController | null>(null);
    const dashboardMountedRef = useRef<boolean>(true);

    useEffect(() => {
        dashboardMountedRef.current = true;
        return () => {
            dashboardMountedRef.current = false;
            if (pollTimeoutRef.current) clearTimeout(pollTimeoutRef.current);
            if (abortControllerRef.current) abortControllerRef.current.abort();
        };
    }, []);

    // Listen for custom group changes
    useEffect(() => {
        const handleGroupsChanged = () => {
            setCustomGroupsVersion(v => v + 1);
        };
        window.addEventListener('custom-db-groups-changed', handleGroupsChanged);
        return () => {
            window.removeEventListener('custom-db-groups-changed', handleGroupsChanged);
        };
    }, []);

    // Dropdown close listeners
    useEffect(() => {
        const handleClickOutside = (event: MouseEvent) => {
            if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
                setIsDropdownOpen(false);
            }
        };
        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key === 'Escape') setIsDropdownOpen(false);
        };
        document.addEventListener('mousedown', handleClickOutside);
        document.addEventListener('keydown', handleKeyDown);
        return () => {
            document.removeEventListener('mousedown', handleClickOutside);
            document.removeEventListener('keydown', handleKeyDown);
        };
    }, []);

    // Subscribe to real-time source updates & periodic sync checks
    useEffect(() => {
        const handleSourcesUpdated = () => {
            if (dashboardMountedRef.current && homeSourcePath) {
                void fetchHomeOverview(homeSourcePath, trendRange, trendGranularity, false, true);
            }
        };
        window.addEventListener('kb:sources-updated', handleSourcesUpdated);

        // Background heartbeat (every 30 seconds) to pick up external database sync changes automatically
        const autoSyncInterval = setInterval(() => {
            if (dashboardMountedRef.current && homeSourcePath && !isRefreshing && !loadingKpis) {
                void fetchHomeOverview(homeSourcePath, trendRange, trendGranularity, false, true);
            }
        }, 30000);

        return () => {
            window.removeEventListener('kb:sources-updated', handleSourcesUpdated);
            clearInterval(autoSyncInterval);
        };
    }, [homeSourcePath, trendRange, trendGranularity, isRefreshing, loadingKpis]);

    // 2. Fetch Home catalog (with seamless fallback)
    useEffect(() => {
        let isMounted = true;

        const loadCatalog = async () => {
            let data: { db_datasets?: DatasetOption[]; file_datasets?: DatasetOption[] } = {};

            try {
                const r = await apiFetch(`/api/home/catalog?domain=${encodeURIComponent(user.domain)}`);
                if (r.ok) {
                    data = await r.json();
                } else {
                    throw new Error(`Home catalog status ${r.status}`);
                }
            } catch {
                try {
                    const filesRes = await apiFetch(`/api/files?domain=${encodeURIComponent(user.domain)}`);
                    if (filesRes.ok) {
                        const filesJson = await filesRes.json();
                        const domainFiles = (filesJson?.files || []).filter((f: any) => {
                            const fDom = (f.domain || '').toLowerCase().trim();
                            return !fDom || fDom === user.domain.toLowerCase().trim();
                        });

                        const rawDbFiles = domainFiles.filter((f: any) =>
                            f.source_type === 'database' || (f.file_path && f.file_path.startsWith('sql://'))
                        );
                        const uniqueDbNames = Array.from(new Set(rawDbFiles.map((f: any) => f.group_name || f.database_name).filter(Boolean))) as string[];

                        const wholeDbEntries: DatasetOption[] = uniqueDbNames.map((dbName: string) => ({
                            name: `${dbName} (Whole Database)`,
                            path: `db://${dbName}`,
                            kind: 'whole_db',
                            dbName
                        }));

                        if (uniqueDbNames.length > 1) {
                            wholeDbEntries.unshift({
                                name: `All Connected Databases (${uniqueDbNames.length} DBs Consolidated)`,
                                path: 'db://all',
                                kind: 'whole_db',
                                dbName: 'all'
                            });
                        }

                        const fileList: DatasetOption[] = domainFiles
                            .filter((f: any) => f.source_type !== 'database' && f.file_path && !f.file_path.startsWith('sql://') && f.file_size_bytes > 0)
                            .map((f: any) => ({
                                name: f.filename,
                                path: f.file_path,
                                kind: 'file'
                            }));

                        data = { db_datasets: wholeDbEntries, file_datasets: fileList };
                    }
                } catch {
                    data = { db_datasets: [], file_datasets: [] };
                }
            }

            if (!isMounted) return;

            const customGroups = getCustomDbGroups(user.domain);
            const customGroupEntries: DatasetOption[] = customGroups.map((grp: CustomDbGroup) => {
                const memberDbs = grp.dbNames;
                const dbKey = memberDbs.join(',');
                return {
                    name: `${grp.name} (${memberDbs.join(' + ')})`,
                    path: `db://${dbKey}`,
                    kind: 'whole_db',
                    dbName: dbKey,
                    isCustomGroup: true,
                    customGroupName: grp.name
                };
            });

            const rawDbs: DatasetOption[] = data?.db_datasets || [];
            const groupedDbNamesSet = new Set(
                customGroups.flatMap((grp: CustomDbGroup) => grp.dbNames.map(d => d.toLowerCase().trim()))
            );

            const ungroupedDbs = rawDbs.filter(
                (d) => d.dbName !== 'all' && !groupedDbNamesSet.has((d.dbName || '').toLowerCase().trim())
            );

            const allDbEntry = (rawDbs.some(d => d.dbName === 'all') && customGroupEntries.length === 0)
                ? rawDbs.filter(d => d.dbName === 'all')
                : [];

            const combinedDbList = [...customGroupEntries, ...allDbEntry, ...ungroupedDbs];
            const fileList: DatasetOption[] = data?.file_datasets || [];

            setDbDatasets(combinedDbList);
            setFileDatasets(fileList);

            const allList = [...combinedDbList, ...fileList];

            let manualChoice: string | null = null;
            try {
                manualChoice = sessionStorage.getItem(`llm_konnect_home_source_${user.domain}`);
            } catch {}

            if (manualChoice && allList.some(d => d.path === manualChoice)) {
                if (homeSourcePath !== manualChoice) {
                    setHomeSourcePath(manualChoice);
                }
            } else if (homeSourcePath && allList.some(d => d.path === homeSourcePath)) {
                // Keep current selection
            } else if (allList.length > 0) {
                const fallbackPath = customGroupEntries[0]?.path || combinedDbList[0]?.path || fileList[0]?.path;
                setHomeSourcePath(fallbackPath);
                try {
                    sessionStorage.setItem(`llm_konnect_home_source_${user.domain}`, fallbackPath);
                } catch {}
            } else {
                setHomeSourcePath('');
                setKpis(null);
                setTrend(null);
                setExpiry(null);
                setAnomalies([]);
                setLoadingKpis(false);
                setLoadingTrend(false);
            }
        };

        void loadCatalog();
        return () => { isMounted = false; };
    }, [user.domain, customGroupsVersion]);

    // 3. Fallback Overview Loader
    const fetchLegacyOverview = useCallback(async (
        targetSource: string,
        range: string,
        gran: string,
        seq: number
    ) => {
        try {
            const [kpiRes, trendRes, expiryRes, anomRes] = await Promise.allSettled([
                apiFetch('/api/analytics/kpis', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ file_path: targetSource, domain: user.domain, range_preset: range })
                }),
                apiFetch('/api/analytics/trend', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ file_path: targetSource, domain: user.domain, range_preset: range, granularity: gran, filters: {} })
                }),
                apiFetch('/api/analytics/expiry-report', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ file_path: targetSource, domain: user.domain })
                }),
                apiFetch('/api/anomaly/scan', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ file_path: targetSource, domain: user.domain, range_preset: range })
                })
            ]);

            if (seq !== requestSeqRef.current || !dashboardMountedRef.current) return;

            let legKpis: Record<string, KPIValue> | null = null;
            let legTrend: TrendDataPoint[] | null = null;
            let legTotalRev: number | null = null;
            let legExpiry: Record<string, KPIValue> | null = null;

            if (kpiRes.status === 'fulfilled' && kpiRes.value.ok) {
                const kJson = await kpiRes.value.json();
                legKpis = kJson?.kpis || kJson || null;
            }
            if (trendRes.status === 'fulfilled' && trendRes.value.ok) {
                const tJson = await trendRes.value.json();
                const rawSeries = tJson?.trend?.series || tJson?.monthly || tJson?.series || [];
                legTrend = rawSeries.map((p: any) => ({
                    period: p.period || p.label || p.date || 'Unknown',
                    revenue: Number(p.revenue ?? p.value ?? 0),
                    transaction_count: Number(p.transaction_count ?? p.row_count ?? 0),
                    moving_average: p.moving_average !== undefined ? Number(p.moving_average) : undefined
                }));
                legTotalRev = tJson?.total_revenue ?? (legTrend ? legTrend.reduce((acc: number, c: any) => acc + (c.revenue || 0), 0) : 0);
            }
            if (expiryRes.status === 'fulfilled' && expiryRes.value.ok) {
                const eJson = await expiryRes.value.json();
                legExpiry = eJson?.risk_kpis || eJson || null;
            }
            if (anomRes.status === 'fulfilled' && anomRes.value.ok) {
                const aJson: AnomalyScanResponse = await anomRes.value.json();
                setAnomalyScan(aJson);
                setAnomalies(aJson?.anomalies || []);
                setErrorAnomalies(aJson?.scan_status === 'error' ? (aJson.error || 'Anomaly scan failed') : null);
                if (aJson?.revision) setActiveRevision(aJson.revision);
            } else {
                const statusMsg = anomRes.status === 'fulfilled'
                    ? `Anomaly scan failed (Status ${anomRes.value.status})`
                    : 'Anomaly scan failed';
                setErrorAnomalies(statusMsg);
            }

            if (legKpis) setKpis(legKpis);
            if (legTrend) setTrend(legTrend);
            if (legTotalRev !== null) setRangeTotalRevenue(legTotalRev);
            if (legExpiry) setExpiry(legExpiry);

            setLoadingKpis(false);
            setLoadingTrend(false);
            setLoadingExpiry(false);
            setLoadingAnomalies(false);
            setIsRefreshing(false);
            setErrorKpis(null);
            setErrorTrend(null);
            setErrorExpiry(null);
        } catch (legacyErr: any) {
            if (seq !== requestSeqRef.current || !dashboardMountedRef.current) return;
            setErrorKpis(legacyErr.message || 'Error updating dashboard figures');
            setErrorAnomalies(legacyErr.message || 'Anomaly scan failed');
            setLoadingKpis(false);
            setLoadingTrend(false);
            setLoadingExpiry(false);
            setLoadingAnomalies(false);
            setIsRefreshing(false);
        }
    }, [user.domain]);

    // 4. Main Overview Fetcher
    const fetchHomeOverview = useCallback(async (
        targetSource = homeSourcePath,
        range = trendRange,
        gran = trendGranularity,
        isManual = false,
        isSilent = false
    ) => {
        if (!targetSource || targetSource.trim() === '') {
            setLoadingKpis(false);
            setLoadingTrend(false);
            setKpis(null);
            setTrend(null);
            setExpiry(null);
            setAnomalies([]);
            return;
        }

        const seq = ++requestSeqRef.current;
        if (pollTimeoutRef.current) clearTimeout(pollTimeoutRef.current);
        if (abortControllerRef.current) abortControllerRef.current.abort();

        const controller = new AbortController();
        abortControllerRef.current = controller;

        if (isManual) {
            setIsRefreshing(true);
        }

        const cached = getCachedHomeEntry(user.domain, targetSource, range, gran);
        if (cached) {
            setKpis(cached.kpis);
            setTrend(cached.trend);
            setRangeTotalRevenue(cached.rangeTotalRevenue ?? null);
            setExpiry(cached.expiry);
            setAnomalies(cached.anomalies || []);
            setAnomalyScan(cached.anomalyScan ?? null);
            setErrorAnomalies(null);
            setQualityStatus(cached.qualityStatus ?? null);
            setActiveRevision(cached.revision || '');
            if (cached.publishedAt) setLastVerifiedTime(cached.publishedAt);
            setIsStaleData(Boolean(cached.isStale));
        }

        if (!isSilent && !cached) {
            setLoadingKpis(true);
            setLoadingTrend(true);
            setLoadingExpiry(true);
            setLoadingAnomalies(true);
            setErrorKpis(null);
            setErrorTrend(null);
            setErrorExpiry(null);
            setErrorAnomalies(null);
        }

        const expectedRevision = cached?.revision ? `${cached.revision}_${range}_${gran}` : '';
        try {
            const url = `/api/home/overview?source_path=${encodeURIComponent(targetSource)}&domain=${encodeURIComponent(user.domain)}&range_preset=${range}&granularity=${gran}${expectedRevision ? `&revision=${encodeURIComponent(expectedRevision)}` : ''}`;
            const res = await apiFetch(url, {
                signal: controller.signal,
                headers: expectedRevision ? { 'If-None-Match': `"${expectedRevision}"` } : {}
            });

            if (seq !== requestSeqRef.current || !dashboardMountedRef.current) return;

            if (res.status === 304) {
                setLoadingKpis(false);
                setLoadingTrend(false);
                setIsStaleData(false);
                return;
            }

            if (!res.ok && res.status !== 202) {
                if (res.status === 404 || res.status === 400) {
                    await fetchLegacyOverview(targetSource, range, gran, seq);
                    return;
                }
                const errText = await res.text().catch(() => '');
                let detail = `Failed to load dashboard data (Status ${res.status})`;
                try {
                    const parsed = JSON.parse(errText);
                    if (parsed?.detail) detail = parsed.detail;
                } catch {}
                throw new Error(detail);
            }

            const data = await res.json();
            if (seq !== requestSeqRef.current || !dashboardMountedRef.current) return;

            const status = data?.status;
            const figures = data?.figures;
            const rev = data?.revision || '';

            if (status === 'published' && figures) {
                const fetchedKpis = figures.kpis || null;
                const fetchedTrend = figures.trend || null;
                const fetchedExpiry = figures.expiry || null;
                const fetchedAnomScan: AnomalyScanResponse | null = figures.anomaly_scan || null;
                const fetchedAnoms = figures.anomalies || fetchedAnomScan?.anomalies || [];
                const fetchedQuality = figures.quality_status || null;
                const fetchedCurr = figures.currency || (user.domain === 'ecommerce' ? '' : 'PKR');

                setKpis(fetchedKpis);
                setTrend(fetchedTrend);
                setRangeTotalRevenue(figures.range_total_revenue ?? null);
                setExpiry(fetchedExpiry);
                setAnomalies(fetchedAnoms);
                setAnomalyScan(fetchedAnomScan);
                setErrorAnomalies(fetchedAnomScan?.scan_status === 'error' ? (fetchedAnomScan.error || 'Anomaly scan failed') : null);
                setQualityStatus(fetchedQuality);
                setCurrency(fetchedCurr);
                setActiveRevision(rev);
                setIsStaleData(false);
                setLastVerifiedTime(data.published_at || new Date().toISOString());
                setLoadingKpis(false);
                setLoadingTrend(false);
                setLoadingExpiry(false);
                setLoadingAnomalies(false);
                setIsRefreshing(false);
                setErrorKpis(null);
                setErrorTrend(null);
                setErrorExpiry(null);

                saveCachedHomeEntry(user.domain, targetSource, range, gran, {
                    kpis: fetchedKpis,
                    expiry: fetchedExpiry,
                    trend: fetchedTrend,
                    rangeTotalRevenue: figures.range_total_revenue ?? null,
                    trendRange: range,
                    trendGranularity: gran,
                    kbStats,
                    anomalies: fetchedAnoms,
                    anomalyScan: fetchedAnomScan,
                    qualityStatus: fetchedQuality,
                    revision: rev,
                    sourceDataTimestamp: data.source_data_timestamp,
                    publishedAt: data.published_at,
                    timestamp: Date.now(),
                    isStale: false
                });

            } else if (status === 'preparing') {
                if (figures && (figures.trend_range === range || figures.range_preset === range)) {
                    setKpis(figures.kpis || kpis);
                    setTrend(figures.trend || trend);
                    setRangeTotalRevenue(figures.range_total_revenue ?? rangeTotalRevenue);
                    setExpiry(figures.expiry || expiry);
                    setAnomalies(figures.anomalies || figures.anomaly_scan?.anomalies || anomalies);
                    if (figures.anomaly_scan) setAnomalyScan(figures.anomaly_scan);
                    setIsStaleData(true);
                    if (data.published_at) setLastVerifiedTime(data.published_at);
                } else if (!cached) {
                    setLoadingKpis(true);
                    setLoadingTrend(true);
                }

                const retryAfterHeader = res.headers?.get('Retry-After');
                const delayMs = Math.max(1500, (Number(retryAfterHeader) || 2) * 1000);

                pollTimeoutRef.current = setTimeout(() => {
                    if (dashboardMountedRef.current && seq === requestSeqRef.current) {
                        void fetchHomeOverview(targetSource, range, gran, false, true);
                    }
                }, delayMs);

            } else if (status === 'no_source') {
                setKpis(null);
                setTrend(null);
                setExpiry(null);
                setAnomalies([]);
                setAnomalyScan(null);
                setErrorAnomalies(null);
                setLoadingKpis(false);
                setLoadingTrend(false);
                setLoadingAnomalies(false);
            }

        } catch (err: any) {
            if (seq !== requestSeqRef.current || !dashboardMountedRef.current) return;
            if (err.name === 'AbortError') return;

            try {
                await fetchLegacyOverview(targetSource, range, gran, seq);
                return;
            } catch {}

            setErrorKpis(err.message || 'Error updating dashboard figures');
            setErrorTrend(err.message || 'Error updating trend figures');
            setErrorExpiry(err.message || 'Error updating expiry figures');
            setErrorAnomalies(err.message || 'Anomaly scan failed');
            setLoadingKpis(false);
            setLoadingTrend(false);
            setLoadingExpiry(false);
            setLoadingAnomalies(false);
            setIsRefreshing(false);
            setIsStaleData(true);
        }
    }, [user.domain, homeSourcePath, trendRange, trendGranularity, kbStats, fetchLegacyOverview, kpis, trend, rangeTotalRevenue, expiry, anomalies]);

    // Trigger overview fetch on source, domain, or range change
    useEffect(() => {
        document.title = `${activeDomainMeta.name} Dashboard — LLM-KONNECT`;
        void fetchHomeOverview(homeSourcePath, trendRange, trendGranularity);
    }, [homeSourcePath, user.domain, trendRange, trendGranularity]);

    // Fetch KB info independently
    useEffect(() => {
        let isMounted = true;
        apiFetch(`/api/kb/stats?domain=${encodeURIComponent(user.domain)}`)
            .then(r => r.ok ? r.json() : null)
            .then(kbData => {
                if (isMounted && kbData) {
                    setKbStats(kbData);
                }
            })
            .catch(() => {});
        return () => { isMounted = false; };
    }, [user.domain]);

    // Manual Refresh Handler
    const handleManualRefresh = async () => {
        if (!homeSourcePath || isRefreshing) return;
        setIsRefreshing(true);
        try {
            await apiFetch('/api/home/refresh', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    source_path: homeSourcePath,
                    domain: user.domain,
                    range_preset: trendRange,
                    granularity: trendGranularity
                })
            });
        } catch {}
        void fetchHomeOverview(homeSourcePath, trendRange, trendGranularity, true, false);
    };

    const handleRangeChange = (preset: '7d' | '28d' | '6m' | 'all') => {
        setTrendRange(preset);
        const cached = getCachedHomeEntry(user.domain, homeSourcePath, preset, trendGranularity);
        if (cached) {
            setKpis(cached.kpis);
            setTrend(cached.trend);
            setRangeTotalRevenue(cached.rangeTotalRevenue ?? null);
            setExpiry(cached.expiry);
            setAnomalies(cached.anomalies || []);
            setAnomalyScan(cached.anomalyScan ?? null);
            setErrorAnomalies(null);
            setQualityStatus(cached.qualityStatus ?? null);
            setActiveRevision(cached.revision || '');
            setIsStaleData(Boolean(cached.isStale));
        } else {
            setKpis(null);
            setTrend(null);
            setAnomalies([]);
            setAnomalyScan(null);
            setErrorAnomalies(null);
            setLoadingKpis(true);
            setLoadingTrend(true);
            setLoadingAnomalies(true);
        }
        void fetchHomeOverview(homeSourcePath, preset, trendGranularity);
    };

    const handleGranularityChange = (gran: 'daily' | 'monthly') => {
        setTrendGranularity(gran);
        void fetchHomeOverview(homeSourcePath, trendRange, gran);
    };

    // KPI Card Renderer
    const renderKPICard = (
        id: string,
        title: string,
        fallbackUnit: string,
        sourceObj?: KPIValue,
        customDescription?: string
    ) => {
        const isUnavailable = !sourceObj || sourceObj.status === 'unavailable' || sourceObj.value === undefined || sourceObj.value === null;
        const val = sourceObj?.value;
        const isNeg = val !== undefined && val !== null && val < 0;
        const description = customDescription || KPI_DESCRIPTIONS[id] || (isUnavailable ? (sourceObj?.reason || 'Data not connected') : 'Verified metric');

        return (
            <div key={id} className={`kpi-card ${isUnavailable ? 'unavailable' : ''}`}>
                <div className="kpi-name">{title}</div>

                <div className="kpi-value-wrap">
                    {loadingKpis ? (
                        <KPISkeleton />
                    ) : (
                        <div className={`kpi-value ${isNeg ? 'negative' : ''}`}>
                            {renderCardValue(val, sourceObj?.unit || fallbackUnit)}
                        </div>
                    )}
                </div>

                <div className="kpi-footer">
                    {isUnavailable ? (
                        <span className="kpi-unavailable-text">{sourceObj?.reason || 'Data not connected'}</span>
                    ) : (
                        <span>{description}</span>
                    )}
                </div>
            </div>
        );
    };

    const allDatasets = [...dbDatasets, ...fileDatasets];
    const activeItem = allDatasets.find((d) => d.path === homeSourcePath);
    const activeDisplayLabel = activeItem
        ? (activeItem.customGroupName || activeItem.name)
        : (homeSourcePath ? homeSourcePath.split('/').pop()?.replace(/^sql:\/\//, '') : 'Select Dataset');

    const sortedAnomalies = useMemo(() => sortFindingsBySeverity(anomalies || []), [anomalies]);
    const skippedChecks = useMemo(
        () => (anomalyScan?.coverage || []).filter((c) => c.status !== 'checked'),
        [anomalyScan]
    );

    // Handle deep-linked anomaly findings or report scope restoration (e.g., Lite users sent from reports)
    useEffect(() => {
        const urlDomain = searchParams.get('domain');
        if ((urlDomain === 'pharmacy' || urlDomain === 'ecommerce') && urlDomain !== user.domain) {
            setDomain(urlDomain);
        }
        const urlSource = searchParams.get('source');
        if (urlSource && urlSource !== homeSourcePath) {
            setHomeSourcePath(urlSource);
            try {
                const domKey = (urlDomain === 'pharmacy' || urlDomain === 'ecommerce') ? urlDomain : user.domain;
                sessionStorage.setItem(`llm_konnect_home_source_${domKey}`, urlSource);
            } catch {}
        }
        const urlRange = searchParams.get('range');
        if (urlRange === '7d' || urlRange === '28d' || urlRange === '6m' || urlRange === 'all') {
            setTrendRange(urlRange);
        }
        const urlFindingId = searchParams.get('finding_id');
        const urlReportId = searchParams.get('report_id');
        if (urlFindingId) {
            const domKey = (urlDomain === 'pharmacy' || urlDomain === 'ecommerce') ? urlDomain : user.domain;
            const effSource = urlSource || homeSourcePath;
            setDrawerReportId(urlReportId || null);
            const params = new URLSearchParams();
            if (domKey) params.set('domain', domKey);
            if (effSource) params.set('source_path', effSource);
            if (urlReportId) params.set('report_id', urlReportId);
            if (urlRange || trendRange) params.set('range_preset', urlRange || trendRange);

            apiFetch(`/api/anomaly/findings/${encodeURIComponent(urlFindingId)}?${params.toString()}`)
                .then(async (res) => (res.ok ? res.json() : null))
                .then((data) => {
                    if (data?.finding && dashboardMountedRef.current) {
                        setDrawerScopeOverride({
                            domain: data.scope?.domain || domKey,
                            sourcePath: data.scope?.source_path || effSource || null,
                            revision: data.scope?.revision || null,
                            rangePreset: data.scope?.range_preset || urlRange || trendRange,
                            filters: data.scope?.business_filters || null,
                        });
                        setDrawerFinding(data.finding);
                    }
                })
                .catch(() => {});
        }
    }, [searchParams]);

    const handleCloseDrawer = useCallback(() => {
        setDrawerFinding(null);
        setDrawerReportId(null);
        setDrawerScopeOverride(null);
        if (searchParams.has('finding_id') || searchParams.has('report_id')) {
            const next = new URLSearchParams(searchParams);
            next.delete('finding_id');
            next.delete('report_id');
            setSearchParams(next, { replace: true });
        }
    }, [searchParams, setSearchParams]);

    return (
        <>
            {appMode === 'lite' ? (
                <LiteDashboard
                    homeSourcePath={homeSourcePath}
                    setHomeSourcePath={setHomeSourcePath}
                    allDatasets={allDatasets}
                    kpis={kpis}
                    expiry={expiry}
                    trend={trend}
                    currency={currency}
                    isRefreshing={isRefreshing}
                    onRefresh={handleManualRefresh}
                    trendRange={trendRange}
                    setTrendRange={handleRangeChange}
                    trendGranularity={trendGranularity}
                    setTrendGranularity={handleGranularityChange}
                    loadingKpis={loadingKpis}
                    lastVerifiedTime={lastVerifiedTime}
                    anomalies={sortedAnomalies}
                    anomalyScan={anomalyScan}
                    loadingAnomalies={loadingAnomalies}
                    errorAnomalies={errorAnomalies}
                    onOpenFinding={(finding) => {
                        setDrawerReportId(null);
                        setDrawerScopeOverride(null);
                        setDrawerFinding(finding);
                    }}
                />
            ) : (
                <div className="dashboard-container">
            {/* Header */}
            <div className="dashboard-header">
                <div className="dashboard-title">
                    <div className="dashboard-title-row">
                        <h1>Executive Overview</h1>
                        {activeRevision && (
                            <span
                                className={`status-pill-badge ${isStaleData ? 'refreshing' : 'verified'}`}
                                title={`Committed revision: ${activeRevision}${isStaleData ? ' (Updating in background)' : ' (Verified & published)'}`}
                            >
                                {isStaleData && <RefreshCw size={11} className="spin-icon" aria-hidden="true" />}
                                {isStaleData ? 'Refreshing' : 'Verified'}
                            </span>
                        )}
                        {qualityStatus && (
                            <span
                                className={`status-pill-badge ${qualityStatus.is_usable ? 'quality-usable' : 'quality-notice'}`}
                                title={`Data Quality Score: ${qualityStatus.data_quality_score ?? 100}% | Errors: ${qualityStatus.error_count} | Warnings: ${qualityStatus.warning_count}`}
                            >
                                {qualityStatus.is_usable ? 'Quality: 100% Usable' : 'Quality: Operational'}
                            </span>
                        )}
                    </div>
                    <p>
                        <span>{user.organization ? `${user.organization} · ` : ''}Real-time business performance analytics</span>
                        {lastVerifiedTime && (
                            <span className="dashboard-updated-time">
                                Updated {new Date(lastVerifiedTime).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                            </span>
                        )}
                    </p>
                </div>
                <div className="dashboard-meta">
                    {(dbDatasets.length > 0 || fileDatasets.length > 0) && (
                        <div className="google-dataset-select-wrap" ref={dropdownRef}>
                            <button
                                type="button"
                                className={`google-dataset-trigger ${isDropdownOpen ? 'open' : ''}`}
                                onClick={() => setIsDropdownOpen(!isDropdownOpen)}
                                aria-haspopup="listbox"
                                aria-expanded={isDropdownOpen}
                            >
                                <span className="google-dataset-label">{activeDisplayLabel}</span>
                                <ChevronDown size={14} className={`google-dataset-chevron ${isDropdownOpen ? 'rotated' : ''}`} />
                            </button>

                            {isDropdownOpen && (
                                <div className="google-dataset-menu" role="listbox">
                                    {dbDatasets.length > 0 && (
                                        <>
                                            <div className="google-dataset-section-header">
                                                <Database size={12} />
                                                <span>Connected Databases (SQL)</span>
                                            </div>
                                            {dbDatasets.map((ds) => {
                                                const isSelected = homeSourcePath === ds.path;
                                                const isTable = ds.kind === 'table';
                                                const isCustom = ds.isCustomGroup;
                                                return (
                                                    <button
                                                        key={ds.path}
                                                        type="button"
                                                        role="option"
                                                        aria-selected={isSelected}
                                                        className={`google-dataset-item ${isTable ? 'is-table' : ''} ${isSelected ? 'active' : ''}`}
                                                        onClick={() => {
                                                            setHomeSourcePath(ds.path);
                                                            try {
                                                                sessionStorage.setItem(`llm_konnect_home_source_${user.domain}`, ds.path);
                                                            } catch {}
                                                            setIsDropdownOpen(false);
                                                        }}
                                                    >
                                                        {isCustom ? (
                                                            <Boxes size={14} style={{ opacity: 0.75, flexShrink: 0 }} />
                                                        ) : isTable ? (
                                                            <Table2 size={14} style={{ opacity: 0.75, flexShrink: 0 }} />
                                                        ) : (
                                                            <Database size={14} style={{ opacity: 0.75, flexShrink: 0 }} />
                                                        )}
                                                        <span className="google-dataset-item-text">{ds.name}</span>
                                                        {isSelected && <Check size={14} className="google-dataset-item-check" />}
                                                    </button>
                                                );
                                            })}
                                        </>
                                    )}

                                    {fileDatasets.length > 0 && (
                                        <>
                                            <div className="google-dataset-section-header">
                                                <FileSpreadsheet size={12} />
                                                <span>Uploaded Files & Spreadsheets</span>
                                            </div>
                                            {fileDatasets.map((ds) => {
                                                const isSelected = homeSourcePath === ds.path;
                                                return (
                                                    <button
                                                        key={ds.path}
                                                        type="button"
                                                        role="option"
                                                        aria-selected={isSelected}
                                                        className={`google-dataset-item ${isSelected ? 'active' : ''}`}
                                                        onClick={() => {
                                                            setHomeSourcePath(ds.path);
                                                            try {
                                                                sessionStorage.setItem(`llm_konnect_home_source_${user.domain}`, ds.path);
                                                            } catch {}
                                                            setIsDropdownOpen(false);
                                                        }}
                                                    >
                                                        <FileSpreadsheet size={14} style={{ opacity: 0.75, flexShrink: 0 }} />
                                                        <span className="google-dataset-item-text">{ds.name}</span>
                                                        {isSelected && <Check size={14} className="google-dataset-item-check" />}
                                                    </button>
                                                );
                                            })}
                                        </>
                                    )}
                                </div>
                            )}
                        </div>
                    )}
                    <button
                        type="button"
                        className="google-refresh-btn"
                        onClick={handleManualRefresh}
                        disabled={isRefreshing || loadingKpis}
                        title="Refresh metrics manually"
                    >
                        <RefreshCw size={13} className={isRefreshing ? 'spin-icon' : ''} />
                        <span>{isRefreshing ? 'Refreshing...' : 'Refresh'}</span>
                    </button>
                </div>
            </div>

            {/* Banner only when no dataset is configured */}
            {(!homeSourcePath || (errorKpis && !kpis)) && (
                <div
                    style={{
                        background: 'rgba(16, 185, 129, 0.08)',
                        border: '1px solid rgba(16, 185, 129, 0.25)',
                        borderRadius: '14px',
                        padding: '1.25rem 1.5rem',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        flexWrap: 'wrap',
                        gap: '1rem'
                    }}
                >
                    <div>
                        <div style={{ fontWeight: 700, color: 'var(--text-primary)', fontSize: 'var(--text-size-body)' }}>
                            {errorKpis ? 'Notice loading dashboard figures' : `Connect your ${activeDomainMeta.name} data`}
                        </div>
                        <div style={{ color: 'var(--text-secondary)', fontSize: 'var(--text-size-control)', marginTop: '0.2rem' }}>
                            {errorKpis ? errorKpis : `Upload a CSV/Excel file or connect a database to populate live analytics and KPIs for ${activeDomainMeta.name}.`}
                        </div>
                    </div>
                    <Link
                        to="/connect"
                        style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '0.5rem',
                            background: 'var(--brand-green)',
                            color: '#ffffff',
                            fontWeight: 700,
                            padding: '0.6rem 1.15rem',
                            borderRadius: '8px',
                            textDecoration: 'none',
                            fontSize: 'var(--text-size-control)',
                            boxShadow: '0 4px 12px rgba(16, 185, 129, 0.25)'
                        }}
                    >
                        Connect Data Source <ArrowRight size={15} />
                    </Link>
                </div>
            )}

            {/* Timeframe Filter Bar */}
            <div className="kpi-filter-bar">
                <span className="kpi-filter-label">Timeframe</span>
                <div className="range-preset-group">
                    <button
                        type="button"
                        className={`range-pill ${trendRange === '7d' ? 'active' : ''}`}
                        onClick={() => handleRangeChange('7d')}
                    >
                        Last 7 Days
                    </button>
                    <button
                        type="button"
                        className={`range-pill ${trendRange === '28d' ? 'active' : ''}`}
                        onClick={() => handleRangeChange('28d')}
                    >
                        Last 28 Days
                    </button>
                    <button
                        type="button"
                        className={`range-pill ${trendRange === '6m' ? 'active' : ''}`}
                        onClick={() => handleRangeChange('6m')}
                    >
                        Last 6 Months
                    </button>
                    <button
                        type="button"
                        className={`range-pill ${trendRange === 'all' ? 'active' : ''}`}
                        onClick={() => handleRangeChange('all')}
                    >
                        All Time
                    </button>
                </div>
            </div>

            {/* Primary KPI Cards Grid */}
            {user.domain === 'ecommerce' ? (
                <div className="kpi-grid">
                    {renderKPICard("gmv", "Gross Merchandise Value", "", kpis?.['gmv'])}
                    {renderKPICard("ecom_rev", "Net Sales", "", kpis?.['ecommerce_net_sales'])}
                    {renderKPICard("gp", "Gross Profit", "", kpis?.['ecom_gross_profit'])}
                    {renderKPICard("gm", "Gross Margin", "%", kpis?.['ecom_gross_margin_pct'])}
                    {renderKPICard("tx", "Total Orders", "count", kpis?.['total_orders'])}
                    {renderKPICard("atv", "Average Order Value", "", kpis?.['average_order_value_ecom'])}
                    {renderKPICard("refund_rate", "Refund Rate", "%", kpis?.['refund_rate_pct_ecom'])}
                    {renderKPICard("repeat_rate", "Repeat Customer Rate", "%", kpis?.['repeat_customer_rate_pct'])}
                    {renderKPICard("skus", "Units Sold by SKU", "count", kpis?.['units_sold_by_sku'])}
                </div>
            ) : (user.domain as string) === 'home_finance' ? (
                <div className="kpi-grid">
                    {renderKPICard("rev", "Total Inflow / Income", "PKR", kpis?.['total_income'] || kpis?.['total_revenue'])}
                    {renderKPICard("gp", "Net Savings", "PKR", kpis?.['net_savings'] || kpis?.['gross_profit'])}
                    {renderKPICard("gm", "Savings Rate", "%", kpis?.['savings_rate'] || kpis?.['gross_margin_pct'])}
                    {renderKPICard("tx", "Transactions", "count", kpis?.['transaction_count'])}
                    {renderKPICard("expenses", "Monthly Expenses", "PKR", kpis?.['total_expenses'])}
                </div>
            ) : (user.domain as string) === 'finance' ? (
                <div className="kpi-grid">
                    {renderKPICard("rev", "Total Revenue", "PKR", kpis?.['total_revenue'])}
                    {renderKPICard("gp", "Gross Profit", "PKR", kpis?.['gross_profit'])}
                    {renderKPICard("gm", "Gross Margin", "%", kpis?.['gross_margin_pct'] || kpis?.['gross_margin'])}
                    {renderKPICard("tx", "Total Invoices", "count", kpis?.['transaction_count'])}
                    {renderKPICard("ebitda", "Operating Balance", "PKR", kpis?.['operating_balance'] || kpis?.['ebitda'])}
                </div>
            ) : (
                <div className="kpi-grid">
                    {renderKPICard("rev", "Total Revenue", "PKR", kpis?.['total_revenue'])}
                    {renderKPICard("gp", "Gross Profit", "PKR", kpis?.['gross_profit'])}
                    {renderKPICard("gm", "Gross Margin", "%", kpis?.['gross_margin_pct'] || kpis?.['gross_margin'])}
                    {renderKPICard("tx", "Total Transactions", "count", kpis?.['transaction_count'])}
                    {renderKPICard("atv", "Average Ticket Value", "PKR", kpis?.['average_transaction_value'] || kpis?.['avg_transaction_value'])}
                </div>
            )}

            {/* Pharmacy Specific Section: Expiry Risk Analytics */}
            {user.domain === 'pharmacy' && (
                <div className="pharmacy-risk-section">
                    <div className="pharmacy-risk-header">
                        <h3>Pharmacy Expiry Risk Analytics</h3>
                        <p className="section-subtitle">Batch-level financial exposure &amp; write-off inventory risk</p>
                    </div>

                    <div className="risk-cards-grid">
                        <div className="risk-card expired">
                            <div className="risk-card-top">
                                <span className="risk-card-label">Expired Value (Write-Off)</span>
                                <span className="risk-badge red">Immediate Loss</span>
                            </div>
                            <div className="risk-card-value">
                                {loadingExpiry ? (
                                    <KPISkeleton />
                                ) : (
                                    renderCardValue(
                                        expiry?.['already_expired_value']?.value ??
                                        expiry?.['expired_stock_value']?.value,
                                        'PKR'
                                    )
                                )}
                            </div>
                            <span className="risk-card-sub">Immediate inventory loss requiring write-off</span>
                            {errorExpiry && <span style={{ fontSize: 'var(--text-size-meta)', color: '#ef4444' }}>{errorExpiry}</span>}
                        </div>

                        <div className="risk-card critical">
                            <div className="risk-card-top">
                                <span className="risk-card-label">Near Expiry (0-90 Days)</span>
                                <span className="risk-badge amber">High Risk</span>
                            </div>
                            <div className="risk-card-value">
                                {loadingExpiry ? (
                                    <KPISkeleton />
                                ) : (
                                    renderCardValue(
                                        expiry?.['near_expiry_value']?.value ??
                                        expiry?.['near_expiry_total']?.value,
                                        'PKR'
                                    )
                                )}
                            </div>
                            <span className="risk-card-sub">Stock expiring within next 90 days</span>
                        </div>

                        <div className="risk-card info">
                            <div className="risk-card-top">
                                <span className="risk-card-label">Expired Batches / Items</span>
                                <span className="risk-badge blue">Disposal</span>
                            </div>
                            <div className="risk-card-value">
                                {loadingExpiry ? (
                                    <KPISkeleton />
                                ) : (
                                    formatValue(
                                        expiry?.['expired_item_count']?.value ??
                                        expiry?.['expired_stock_count']?.value,
                                        'count'
                                    )
                                )}
                            </div>
                            <span className="risk-card-sub">Batches ready for physical disposal</span>
                        </div>

                        <div className="risk-card warning">
                            <div className="risk-card-top">
                                <span className="risk-card-label">Near Expiry Batches</span>
                                <span className="risk-badge orange">Liquidation</span>
                            </div>
                            <div className="risk-card-value">
                                {loadingExpiry ? (
                                    <KPISkeleton />
                                ) : (
                                    formatValue(
                                        expiry?.['near_expiry_item_count']?.value ??
                                        expiry?.['near_expiry_count']?.value,
                                        'count'
                                    )
                                )}
                            </div>
                            <span className="risk-card-sub">Batches requiring expedited liquidation</span>
                        </div>
                    </div>
                    <div style={{ marginTop: '16px' }}>
                        <DrapSafetyCard />
                    </div>
                </div>
            )}

            {/* Revenue Trend Performance Section */}
            <div className="chart-section">
                <div className="chart-header">
                    <div className="chart-header-left">
                        <div className="chart-title-group">
                            <h3>Revenue &amp; Inflow Performance Trend</h3>
                            {rangeTotalRevenue !== null && rangeTotalRevenue !== undefined && (
                                <span className="chart-range-badge">
                                    Window Total: <strong>{formatCurrency(rangeTotalRevenue, currency)}</strong>
                                </span>
                            )}
                        </div>
                        <p className="chart-subtitle">
                            {trendRange === '7d' ? 'Daily view of the last 7 calendar days' :
                             trendRange === '28d' ? 'Daily view of the last 28 days' :
                             trendRange === '6m' ? 'Monthly breakdown across the last 6 months' :
                             'Full historical performance'}
                            {' · Grounded to confirmed transactions'}
                        </p>
                    </div>

                    <div className="granularity-toggle-group">
                        <button
                            type="button"
                            className={`gran-toggle-btn ${trendGranularity === 'daily' ? 'active' : ''}`}
                            onClick={() => handleGranularityChange('daily')}
                        >
                            Daily
                        </button>
                        <button
                            type="button"
                            className={`gran-toggle-btn ${trendGranularity === 'monthly' ? 'active' : ''}`}
                            onClick={() => handleGranularityChange('monthly')}
                        >
                            Monthly
                        </button>
                    </div>
                </div>

                <div className="chart-content">
                    {loadingTrend ? (
                        <ChartSkeleton />
                    ) : trend && trend.length > 0 ? (
                        <ResponsiveContainer width="100%" height={280}>
                            <AreaChart data={trend} margin={{ top: 10, right: 30, left: 10, bottom: 0 }}>
                                <defs>
                                    <linearGradient id="revenueGradient" x1="0" y1="0" x2="0" y2="1">
                                        <stop offset="5%" stopColor="#10b981" stopOpacity={0.35} />
                                        <stop offset="95%" stopColor="#10b981" stopOpacity={0.0} />
                                    </linearGradient>
                                </defs>
                                <CartesianGrid strokeDasharray="3 3" stroke="#cbd5e1" opacity={0.35} />
                                <XAxis
                                    dataKey="period"
                                    stroke="#94a3b8"
                                    tick={{ fill: '#94a3b8', fontSize: 'var(--text-size-meta)' }}
                                    tickLine={{ stroke: '#e2e8f0' }}
                                />
                                <YAxis
                                    stroke="#94a3b8"
                                    tick={{ fill: '#94a3b8', fontSize: 'var(--text-size-meta)' }}
                                    tickLine={{ stroke: '#e2e8f0' }}
                                    tickFormatter={(val) => {
                                        if (val >= 1000000) return `${(val / 1000000).toFixed(1)}M`;
                                        if (val >= 1000) return `${(val / 1000).toFixed(0)}k`;
                                        return val;
                                    }}
                                />
                                <Tooltip
                                    contentStyle={{
                                        background: '#0f172a',
                                        borderColor: '#334155',
                                        borderRadius: '10px',
                                        color: '#f8fafc',
                                        fontSize: '12px',
                                        boxShadow: '0 8px 16px rgba(0,0,0,0.2)'
                                    }}
                                    formatter={(value: any) => [
                                        formatCurrency(Number(value), currency),
                                        'Revenue'
                                    ]}
                                    labelStyle={{ color: '#94a3b8', marginBottom: '4px' }}
                                />
                                <Area
                                    type="monotone"
                                    dataKey="revenue"
                                    stroke="#10b981"
                                    strokeWidth={2.5}
                                    fillOpacity={1}
                                    fill="url(#revenueGradient)"
                                    isAnimationActive={false}
                                />
                            </AreaChart>
                        </ResponsiveContainer>
                    ) : (
                        <div className="chart-empty">
                            <p>{errorTrend ? errorTrend : 'No revenue data found for this timeframe or dataset'}</p>
                        </div>
                    )}
                </div>
            </div>

            {/* Statistical & Operational Anomalies Section */}
            {(loadingAnomalies || errorAnomalies || homeSourcePath || sortedAnomalies.length > 0) && (
                <div className="anomalies-section">
                    <div className="anomalies-header">
                        <div className="chart-title-group">
                            <h3>Detected Financial &amp; Operational Anomalies</h3>
                            {sortedAnomalies.length > 0 ? (
                                <span className="anomaly-count-pill">
                                    {anomalyScan?.total_anomalies ?? sortedAnomalies.length} Flagged
                                </span>
                            ) : !loadingAnomalies && !errorAnomalies ? (
                                <span className="anomaly-count-pill" style={{ background: 'rgba(15, 157, 88, 0.12)', color: 'var(--brand-green)' }}>
                                    0 Flagged
                                </span>
                            ) : null}
                        </div>
                        <div className="anomaly-header-actions">
                            <Link
                                className="anomaly-view-all-link"
                                to={`/anomalies?domain=${encodeURIComponent(user.domain)}${homeSourcePath ? `&source=${encodeURIComponent(homeSourcePath)}` : ''}&range=${encodeURIComponent(trendRange)}`}
                            >
                                View anomalies <ArrowRight size={14} aria-hidden="true" />
                            </Link>
                            {sortedAnomalies.length > 4 && (
                                <button
                                    type="button"
                                    className="anomaly-toggle-btn"
                                    onClick={() => setShowAllAnomalies(!showAllAnomalies)}
                                >
                                    {showAllAnomalies ? 'Show Top 4' : `View All (${anomalyScan?.total_anomalies ?? sortedAnomalies.length})`}
                                </button>
                            )}
                        </div>
                    </div>
                    <p className="chart-subtitle">
                        Deterministic rule &amp; statistical outlier flags grounded to source records
                    </p>

                    {loadingAnomalies && sortedAnomalies.length === 0 && !errorAnomalies ? (
                        <KPISkeleton />
                    ) : errorAnomalies ? (
                        <div className="anomaly-state-box is-error" role="alert">
                            <span><strong>Anomaly scan failed:</strong> {errorAnomalies}</span>
                            <button
                                type="button"
                                className="anomaly-retry-btn"
                                onClick={() => { void fetchHomeOverview(homeSourcePath, trendRange, trendGranularity, true, false); }}
                            >
                                <RefreshCw size={13} aria-hidden="true" /> Retry
                            </button>
                        </div>
                    ) : anomalyScan?.scan_status === 'insufficient_data' && sortedAnomalies.length === 0 ? (
                        <div className="anomaly-state-box is-insufficient" role="status">
                            <span>
                                <AlertTriangle size={14} aria-hidden="true" style={{ verticalAlign: 'text-bottom', marginRight: 6 }} />
                                <strong>Insufficient data:</strong>{' '}
                                {anomalyScan.insufficient_data_reasons && anomalyScan.insufficient_data_reasons.length > 0
                                    ? anomalyScan.insufficient_data_reasons.join(' · ')
                                    : 'Add more records or open Anomalies review to adjust filters.'}
                            </span>
                        </div>
                    ) : sortedAnomalies.length === 0 ? (
                        <div className="anomaly-state-box is-clean" role="status">
                            <CheckCircle2 size={15} aria-hidden="true" />
                            <span>No anomalies flagged in this source and date range.</span>
                        </div>
                    ) : (
                        <div className="anomalies-list">
                            {(showAllAnomalies ? sortedAnomalies : sortedAnomalies.slice(0, 4)).map((anom, idx) => {
                                const sev = (anom.severity || 'medium').toLowerCase();
                                const provLabel = formatShortProvenance(anom);
                                const obsFormatted = formatFindingValue(
                                    anom.observed_value ?? anom.metric_value,
                                    anom.unit,
                                    currency || (user.domain === 'pharmacy' ? 'PKR' : user.domain === 'ecommerce' ? '' : 'USD')
                                );

                                return (
                                    <button
                                        type="button"
                                        key={anom.id || `${anom.anomaly_type}-${idx}`}
                                        className={`anomaly-card anomaly-card-btn ${sev}`}
                                        onClick={() => {
                                            setDrawerReportId(null);
                                            setDrawerScopeOverride(null);
                                            setDrawerFinding(anom);
                                        }}
                                    >
                                        <div style={{ flex: 1 }}>
                                            <div className="anomaly-card-top">
                                                <span className={`anomaly-sev-tag ${sev}`}>
                                                    {formatSeverityLabel(anom.severity)}
                                                </span>
                                                <span className="anomaly-type-title">
                                                    {anom.title || anom.anomaly_type.replace(/_/g, ' ').toUpperCase()}
                                                </span>
                                                {provLabel && (
                                                    <span className="anomaly-provenance-tag">
                                                        {provLabel}
                                                    </span>
                                                )}
                                            </div>
                                            <div className="anomaly-explanation">
                                                {anom.explanation || anom.description}
                                                {obsFormatted !== 'N/A' && (
                                                    <strong style={{ marginLeft: '0.5rem', color: 'var(--text-primary)' }}>
                                                        (Observed: {obsFormatted})
                                                    </strong>
                                                )}
                                            </div>
                                        </div>
                                    </button>
                                );
                            })}
                        </div>
                    )}

                    {skippedChecks.length > 0 && !errorAnomalies && (
                        <div className="anomalies-partial-note" role="note">
                            <strong>Partial coverage — insufficient data for:</strong>{' '}
                            {skippedChecks.map((c) => `${c.label}${c.reason ? ` (${c.reason})` : ''}`).join(' · ')}
                        </div>
                    )}
                </div>
            )}

            {/* Knowledge Base Status Bar */}
            {kbStats && (
                <div className="bottom-status-bar">
                    <span>
                        Knowledge Base indexed: <strong>{kbStats.total_chunks.toLocaleString()} chunks</strong> ({kbStats.collection_name}) · Fast Local Cache Active
                    </span>
                </div>
            )}
        </div>
            )}

            <AnomalyDetailDrawer
                isOpen={Boolean(drawerFinding)}
                finding={drawerFinding}
                domain={drawerScopeOverride?.domain || user.domain}
                sourcePath={drawerScopeOverride?.sourcePath ?? homeSourcePath}
                revision={drawerScopeOverride?.revision ?? (anomalyScan?.revision || activeRevision)}
                rangePreset={drawerScopeOverride?.rangePreset ?? trendRange}
                filters={drawerScopeOverride?.filters ?? null}
                reportId={drawerReportId}
                currency={currency || (user.domain === 'pharmacy' ? 'PKR' : user.domain === 'ecommerce' ? '' : 'USD')}
                onClose={handleCloseDrawer}
                onRescan={() => {
                    void fetchHomeOverview(homeSourcePath, trendRange, trendGranularity, true, false);
                }}
                onTriageUpdated={(findingId, status) => {
                    setAnomalies((prev) =>
                        prev.map((item) =>
                            item.id === findingId ? { ...item, triage_status: status } : item
                        )
                    );
                    setAnomalyScan((prev) =>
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
                }}
            />
        </>
    );
}
